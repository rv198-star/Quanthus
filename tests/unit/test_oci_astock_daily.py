import argparse
import hashlib
import json
from types import SimpleNamespace
from pathlib import Path

from quanthus import oci_astock_daily_receive as receiver


def make_package(root, day, release_id, *, nonce="first"):
    stage = root / ".incoming" / day / (release_id + "." + nonce + ".tmp")
    (stage / "batches").mkdir(parents=True)
    payload = b"fixture"
    (stage / "batches" / "sample").write_bytes(payload)
    summary = b'{"status":"SUCCESS"}'
    (stage / "collection-summary.json").write_bytes(summary)
    manifest = {
        "schema": "astock-daily-package-v1", "market_date": day,
        "collection_summary": "collection-summary.json",
        "collection_summary_sha256": hashlib.sha256(summary).hexdigest(),
        "members": {"batches/sample": {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}},
    }
    raw = json.dumps(manifest).encode()
    digest = hashlib.sha256(raw).hexdigest()
    (stage / "manifest.json").write_bytes(raw)
    (stage / "READY").write_text(digest)
    return argparse.Namespace(market_date=day, release_id=release_id, staged_path=stage, manifest_sha256=digest)


def setup(tmp_path, monkeypatch, send):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    monkeypatch.setattr(receiver, "ROOT", root)
    monkeypatch.setattr(receiver, "STATE", tmp_path / "receipts")
    monkeypatch.setattr(receiver.subprocess, "run", send)
    return root


def test_admit_then_notify_and_preserve_newer_current(tmp_path, monkeypatch):
    targets = []

    def send(cmd, **kwargs):
        assert "resend" in cmd and any(x.endswith("/vendor_credentials.py") for x in cmd)
        event = json.loads(open_event(cmd))
        target = root / "releases" / event["release_id"]
        assert (target / "package" / "READY").read_text().strip() == event["manifest_sha256"]
        assert (target / "SYNC-RECEIPT.json").is_file()
        assert json.loads((root / "current" / "CURRENT.json").read_bytes())["market_date"] == "2026-12-07"
        targets.append(target)
        return SimpleNamespace(returncode=0)

    root = setup(tmp_path, monkeypatch, send)
    assert receiver.admit(make_package(root, "2026-12-07", "r7")) == 0
    assert receiver.admit(make_package(root, "2026-12-07", "r7", nonce="retry")) == 0
    assert receiver.admit(make_package(root, "2026-12-04", "r4")) == 0
    assert [p.name for p in targets] == ["r7", "r4"]


def open_event(cmd):
    return Path(cmd[cmd.index("--event") + 1]).read_bytes()


def test_failed_transport_retries_and_bad_summary_stays_out(tmp_path, monkeypatch):
    results = iter([2, 0, 0])
    calls = []

    def send(cmd, **kwargs):
        calls.append(json.loads(open_event(cmd))["status"])
        return SimpleNamespace(returncode=next(results))

    root = setup(tmp_path, monkeypatch, send)
    assert receiver.admit(make_package(root, "2026-12-07", "r7")) == 2
    assert (root / "releases" / "r7" / "package" / "READY").is_file()
    assert receiver.admit(make_package(root, "2026-12-07", "r7", nonce="retry")) == 0
    bad = make_package(root, "2026-12-08", "r8")
    (bad.staged_path / "collection-summary.json").write_bytes(b"wrong")
    assert receiver.admit(bad) == 1
    assert not (root / "releases" / "r8").exists()
    assert calls == ["SUCCESS", "SUCCESS", "FAILED"]
