import json
from pathlib import Path

import pytest

from quanthus import cn01_astock_daily as daily


def batch_fixture(root: Path) -> tuple[Path, list[dict], dict]:
    directory = root / "batch-000"
    evidence = directory / "evidence"
    evidence.mkdir(parents=True)
    receipt = evidence / "receipt.json"
    receipt.write_bytes(b'{"fixture":true}\n')
    requested = [{"code": "sz.000001", "date": "2026-12-04", "frequency": "1d"}]
    payload = {
        "schema": "baostock-batch-output.v1",
        "results": [{
            "request": requested[0], "status": "SUCCESS", "records": [{"close": "12.34"}],
            "receipt": f"/job/{receipt.relative_to(root)}",
            "receipt_sha256": daily.sha(receipt),
        }],
    }
    output = directory / "stdout.json"
    daily.write_json(output, payload)
    return output, requested, payload


def completed_summary(date: str) -> dict:
    return {
        "market_date": date, "total_requests": 1, "success": 1, "empty": 0,
        "image": "sha256:" + "a" * 64, "source_revision": "b" * 40,
        "roster_sha256": "c" * 64, "finished_at": "2026-12-05T00:00:00+00:00",
    }


def test_rejects_missing_duplicated_or_unbound_rows(tmp_path):
    output, requests, payload = batch_fixture(tmp_path)
    assert daily.verify_batch(output, requests, tmp_path)["SUCCESS"] == 1
    row = payload["results"][0]
    for invalid in ([], [row, row], [dict(row, receipt_sha256="0" * 64)]):
        output.write_text(json.dumps(dict(payload, results=invalid)))
        with pytest.raises(ValueError):
            daily.verify_batch(output, requests, tmp_path)


def test_release_paths_pointer_and_incomplete_run_are_separate(tmp_path):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    pointer = root / "current" / "CURRENT.json"
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)
    summary = completed_summary("2026-12-04")
    with pytest.raises(ValueError, match="DAILY_NOT_COMPLETE"):
        daily.publish(work, root, dict(summary, total_requests=2))
    assert not pointer.exists() and not list((root / "releases").iterdir())
    release = daily.publish(work, root, summary)
    marker = json.loads(pointer.read_bytes())
    manifest = release / "package" / "manifest.json"
    assert root / marker["release"] == release
    assert marker["manifest_sha256"] == daily.sha(manifest)
    assert manifest.with_name("READY").read_text().strip() == daily.sha(manifest)
    member = json.loads(manifest.read_bytes())["members"]["batch-000/stdout.json"]
    assert member["sha256"] == daily.sha(release / "batch-000" / "stdout.json")
    assert not work.exists()

    older = tmp_path / "work" / "astock-daily-20261203-test"
    batch_fixture(older)
    daily.publish(older, root, completed_summary("2026-12-03"))
    assert json.loads(pointer.read_bytes()) == marker
