#!/usr/bin/env python3
"""Verify and atomically admit a CN01 Daily package on OCI-US."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path


ROOT = Path("/srv/quanthus/data/daily")
STATE = Path("/srv/quanthus/receipts/oci-us-daily-sync")
LOCK = Path("/srv/quanthus/run/astock-daily/receive.lock")
CODE = Path(__file__).resolve().parent
MAIL_ENV = "/srv/quanthus/config/node/oci-us/astock-daily/mail.env"
COMPONENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe(value: str) -> bool:
    return bool(COMPONENT_RE.fullmatch(value)) and value not in {".", ".."}


def verify(stage: Path, market_date: str, release_id: str, expected_manifest_sha: str) -> dict:
    if not DATE_RE.fullmatch(market_date) or not safe(release_id):
        raise ValueError("IDENTIFIER_INVALID")
    incoming = (ROOT / ".incoming").resolve()
    resolved = stage.resolve()
    if incoming not in resolved.parents or resolved == incoming:
        raise ValueError("STAGE_OUTSIDE_INCOMING")
    manifest_path = stage / "manifest.json"
    ready_path = stage / "READY"
    if not manifest_path.is_file() or not ready_path.is_file():
        raise ValueError("READY_OR_MANIFEST_MISSING")
    actual_manifest_sha = sha256(manifest_path)
    ready = ready_path.read_text(encoding="utf-8").strip()
    if ready != actual_manifest_sha or actual_manifest_sha != expected_manifest_sha:
        raise ValueError("MANIFEST_SHA_MISMATCH")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "astock-daily-package-v1" or manifest.get("market_date") != market_date:
        raise ValueError("MANIFEST_IDENTITY_MISMATCH")
    members = manifest.get("members")
    if not isinstance(members, dict) or not members:
        raise ValueError("MANIFEST_MEMBERS_INVALID")
    collection_summary = manifest.get("collection_summary")
    if not isinstance(collection_summary, str) or not collection_summary:
        raise ValueError("COLLECTION_SUMMARY_MISSING")
    if not safe(collection_summary) or collection_summary in {"READY", "manifest.json"}:
        raise ValueError("COLLECTION_SUMMARY_PATH_INVALID")
    expected = {"READY", "manifest.json", collection_summary, *members.keys()}
    actual = set()
    for path in stage.rglob("*"):
        if path.is_symlink() or (path.is_file() and path.relative_to(stage).as_posix() not in expected):
            raise ValueError("UNEXPECTED_MEMBER")
        if path.is_file():
            actual.add(path.relative_to(stage).as_posix())
    if actual != expected:
        raise ValueError("MEMBER_SET_MISMATCH")
    if (
        "collection_summary_sha256" in manifest
        and sha256(stage / collection_summary) != manifest["collection_summary_sha256"]
    ):
        raise ValueError("COLLECTION_SUMMARY_SHA_MISMATCH")
    total_bytes = 0
    for relative, meta in members.items():
        if (
            not isinstance(relative, str) or relative.startswith("/")
            or ".." in Path(relative).parts or relative in {"READY", "manifest.json", collection_summary}
            or Path(relative).parts[0] in {"package", "SYNC-RECEIPT.json"}
        ):
            raise ValueError("MEMBER_PATH_INVALID")
        path = stage / relative
        if not path.is_file():
            raise ValueError("MEMBER_MISSING:" + relative)
        if path.stat().st_size != int(meta["bytes"]):
            raise ValueError("MEMBER_SIZE_MISMATCH:" + relative)
        if sha256(path) != meta["sha256"]:
            raise ValueError("MEMBER_SHA_MISMATCH:" + relative)
        total_bytes += path.stat().st_size
    return {
        "manifest_sha256": actual_manifest_sha, "member_count": len(members), "bytes": total_bytes,
        "run_id": manifest.get("run_id", ""), "collection_summary": collection_summary,
    }


def write_json(path: Path, value: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def advance_pointer(market_date: str, release_id: str, manifest_sha: str) -> None:
    pointer = ROOT / "current" / "CURRENT.json"
    schema = "quanthus.astock-daily-current.v1"
    if pointer.exists():
        old = json.loads(pointer.read_bytes())
        if old.get("schema") != schema:
            raise ValueError("CURRENT_NOT_OWNED_BY_ASTOCK")
        if old["market_date"] > market_date:
            return
    write_json(pointer, {
        "schema": schema, "market_date": market_date,
        "release": f"releases/{release_id}", "manifest_sha256": manifest_sha,
    })


def event_path(market_date: str, release_id: str) -> Path:
    return STATE / "events" / market_date / (release_id + ".json")


def notify(event: dict) -> tuple[bool, str]:
    path = event_path(event["market_date"], event["release_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
    same = all(previous.get(key) == event.get(key) for key in ("status", "reason", "manifest_sha256"))
    if same and previous.get("mail_status") == "sent":
        return True, "already_sent"
    write_json(path, event)
    try:
        result = subprocess.run(
            ["/usr/bin/python3", "-I", str(CODE / "vendor_credentials.py"), "--provider", "resend", "--",
             "/usr/bin/python3", "-I", str(CODE / "oci_astock_daily_mail.py"), "--event", str(path),
             "--env", MAIL_ENV, "--state", str(STATE / "mail")],
            capture_output=True, timeout=60, check=False,
        )
        sent = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        sent = False
    event["mail_status"] = "sent" if sent else "failed"
    write_json(path, event)
    return sent, event["mail_status"]


def admit(args: argparse.Namespace) -> int:
    target = ROOT / "releases" / args.release_id
    historical = ROOT / args.market_date / args.release_id
    try:
        details = verify(args.staged_path, args.market_date, args.release_id, args.manifest_sha256)
        if not target.exists() and (historical / "SYNC-RECEIPT.json").is_file():
            if sha256(historical / "manifest.json") != details["manifest_sha256"]:
                raise ValueError("HISTORICAL_TARGET_CONFLICT")
            shutil.rmtree(args.staged_path)
            print(json.dumps({"status": "SUCCESS", "outcome": "historical_already_present"}))
            return 0
        if target.exists():
            existing = target / "package" / "manifest.json"
            if not existing.is_file() or sha256(existing) != details["manifest_sha256"]:
                raise ValueError("TARGET_CONFLICT")
            shutil.rmtree(args.staged_path)
            outcome = "already_present"
        else:
            package = args.staged_path / "package"
            package.mkdir()
            for name in ("READY", "manifest.json", details["collection_summary"]):
                (args.staged_path / name).rename(package / name)
            receipt = {
                "schema": "quanthus-daily-sync-receipt-v1", "status": "SUCCESS",
                "source": "CN01", "target": str(target), "market_date": args.market_date,
                "release_id": args.release_id, "received_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                **details,
            }
            write_json(args.staged_path / "SYNC-RECEIPT.json", receipt)
            os.rename(args.staged_path, target)
            outcome = "installed"
        advance_pointer(args.market_date, args.release_id, details["manifest_sha256"])
        event = {"status": "SUCCESS", "market_date": args.market_date, "release_id": args.release_id,
                 "manifest_sha256": details["manifest_sha256"], "member_count": details["member_count"],
                 "bytes": details["bytes"], "outcome": outcome, "target": str(target), "reason": ""}
    except Exception as exc:
        event = {"status": "FAILED", "market_date": args.market_date, "release_id": args.release_id,
                 "manifest_sha256": args.manifest_sha256, "member_count": 0, "bytes": 0,
                 "outcome": "rejected", "reason": str(exc)}
        sent, mail_status = notify(event)
        print(json.dumps({**event, "mail_status": mail_status}, ensure_ascii=False))
        return 1 if sent else 2
    sent, mail_status = notify(event)
    print(json.dumps({**event, "mail_status": mail_status}, ensure_ascii=False))
    return 0 if sent else 2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market-date", required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--staged-path", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    if not DATE_RE.fullmatch(args.market_date) or not safe(args.release_id):
        parser.error("IDENTIFIER_INVALID")
    try:
        date.fromisoformat(args.market_date)
    except ValueError:
        parser.error("MARKET_DATE_INVALID")
    if not re.fullmatch(r"[0-9a-f]{64}", args.manifest_sha256):
        parser.error("MANIFEST_SHA_INVALID")
    # The existing relay invokes this path via sudo; the actual reader must own vendor-keys.json.
    if os.geteuid() == 0:
        os.execv("/usr/sbin/runuser", [
            "runuser", "-u", "agentdock", "--", "/usr/bin/python3", "-I",
            str(Path(__file__).resolve()), *sys.argv[1:],
        ])
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return admit(args)


if __name__ == "__main__":
    raise SystemExit(main())
