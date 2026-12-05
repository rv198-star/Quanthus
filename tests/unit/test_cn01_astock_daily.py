import json
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import pytest

from quanthus import cn01_astock_daily as daily


def calendar_fixture(path, rows):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    pq.write_table(pa.Table.from_pylist([
        {"exchange": exchange, "trade_date": day, "is_open": flag}
        for exchange, day, flag in rows
    ]), path)


def run_args(tmp_path, market_date):
    return [
        "--market-date", market_date, "--calendar", str(tmp_path / "calendar.parquet"),
        "--roster", str(tmp_path / "roster.json"), "--roster-sha256", "c" * 64,
        "--image", "sha256:" + "a" * 64, "--source-revision", "b" * 40,
    ]


def freeze_utc(monkeypatch, instant):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(instant).astimezone(tz)

    monkeypatch.setattr(daily, "datetime", Clock)


@pytest.mark.parametrize(("arg_date", "rows", "rc", "reason"), [
    ("scheduled", [("SSE", "2026-12-05", 0)], 0, "SKIPPED_NON_TRADING_DAY market_date=2026-12-05"),
    ("2026-10-01", [("SSE", "2026-10-01", 0)], 0, "SKIPPED_NON_TRADING_DAY market_date=2026-10-01"),
    ("scheduled", None, 1, "TRADING_CALENDAR_UNAVAILABLE"),
    ("scheduled", [("SSE", "2026-12-04", 1)], 1, "TRADING_CALENDAR_DATE_MISSING 2026-12-05"),
    ("scheduled", [("SSE", "2026-12-05", 2)], 1, "TRADING_CALENDAR_INVALID 2026-12-05"),
    ("scheduled", [("SSE", "2026-12-05", 0)] * 2, 1, "TRADING_CALENDAR_INVALID"),
    ("scheduled", [("SSE", "2026-12-05", 0), ("SZSE", "2026-12-05", 1)], 1,
     "TRADING_CALENDAR_DISAGREES"),
])
def test_closed_or_unknown_date_stops_before_market_work(
    tmp_path, monkeypatch, capsys, arg_date, rows, rc, reason,
):
    freeze_utc(monkeypatch, "2026-12-04T16:30:00+00:00")
    monkeypatch.setattr(daily, "LOCK", tmp_path / "run" / "collect.lock")
    monkeypatch.setattr(daily, "WORK", tmp_path / "work")
    monkeypatch.setattr(daily, "read_codes", lambda *_: pytest.fail("market work started"))
    if rows is not None:
        calendar_fixture(tmp_path / "calendar.parquet", rows)
    assert daily.main(run_args(tmp_path, arg_date)) == rc
    captured = capsys.readouterr()
    assert reason in (captured.err if rc else captured.out)
    assert not (tmp_path / "run").exists()
    assert not (tmp_path / "work").exists()


@pytest.mark.parametrize(("arg_date", "instant", "expected"), [
    ("scheduled", "2026-12-03T16:30:00+00:00", "2026-12-04"),
    ("scheduled", "2026-12-06T16:30:00+00:00", "2026-12-07"),
    ("2026-12-04", "2026-12-04T16:30:00+00:00", "2026-12-04"),
])
def test_open_date_reaches_market_work_with_resolved_date(
    tmp_path, monkeypatch, arg_date, instant, expected,
):
    freeze_utc(monkeypatch, instant)
    calendar_fixture(tmp_path / "calendar.parquet", [
        ("SSE", date(2026, 12, 4), 1), ("SSE", date(2026, 12, 5), 0),
        ("SSE", date(2026, 12, 7), 1), ("SZSE", date(2026, 12, 7), 1),
    ])
    monkeypatch.setattr(daily, "LOCK", tmp_path / "run" / "collect.lock")
    monkeypatch.setattr(daily, "WORK", tmp_path)
    monkeypatch.setattr(daily.os, "umask", lambda _: 0)
    collected, published = [], []
    monkeypatch.setattr(daily, "read_codes", lambda *_: ("sz.000001",))

    def collect(work, image, market_date, codes):
        collected.append(market_date)
        return Counter(SUCCESS=2)

    def publish(work, output, summary):
        published.append(summary["market_date"])
        return work

    monkeypatch.setattr(daily, "collect", collect)
    monkeypatch.setattr(daily, "publish", publish)
    assert daily.main(run_args(tmp_path, arg_date)) == 0
    assert collected == published == [expected]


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
