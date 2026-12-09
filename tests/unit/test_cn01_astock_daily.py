import argparse
import json
import hashlib
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from quanthus import cn01_astock_daily as daily
from quanthus import p10_operational_mail as mail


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
    monkeypatch.setattr(daily, "notify_failure", lambda _: pytest.fail("unexpected mail"))
    if rows is not None:
        calendar_fixture(tmp_path / "calendar.parquet", rows)
    assert daily.main(run_args(tmp_path, arg_date)) == rc
    captured = capsys.readouterr()
    assert reason in (captured.err if rc else captured.out)
    assert not (tmp_path / "run").exists()
    assert not (tmp_path / "work").exists()


@pytest.mark.parametrize(("arg_date", "instant", "expected"), [
    ("scheduled", "2026-12-04T09:35:00+00:00", "2026-12-04"),
    ("scheduled", "2026-12-07T09:35:00+00:00", "2026-12-07"),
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
    monkeypatch.setattr(daily, "DAILY", tmp_path / "data")
    monkeypatch.setattr(daily.os, "umask", lambda _: 0)
    collected, published = [], []
    monkeypatch.setattr(daily, "read_codes", lambda *_: ("sz.000001",))

    def collect_pending(work, image, market_date, codes, evidence, **options):
        assert bool(options.get("cutoff")) == (arg_date == "scheduled")
        collected.append(market_date)
        return Counter(SUCCESS=2)

    def publish(work, output, summary, **options):
        published.append(summary["market_date"])
        return work

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "publish", publish)
    assert daily.main(run_args(tmp_path, arg_date)) == 0
    assert collected == published == [expected]


@pytest.fixture
def job_clock(tmp_path, monkeypatch):
    clock = [datetime.fromisoformat("2026-12-04T17:35:00+08:00")]
    monkeypatch.setattr(daily, "now", lambda: clock[0])

    def advance(seconds):
        clock[0] += timedelta(seconds=seconds)

    monkeypatch.setattr(daily, "sleep", advance)
    monkeypatch.setattr(daily, "WORK", tmp_path / "work")
    monkeypatch.setattr(daily, "DAILY", tmp_path / "data")
    monkeypatch.setattr(daily, "RECEIPTS", tmp_path / "receipts")
    monkeypatch.setattr(daily, "LOCK", tmp_path / "run" / "collect.lock")
    monkeypatch.setattr(daily.os, "umask", lambda _: 0)
    monkeypatch.setattr(daily, "read_codes", lambda *_: ("sz.000001",))
    daily.WORK.mkdir()
    calendar_fixture(tmp_path / "calendar.parquet", [("SSE", "2026-12-04", 1)])
    return clock


@pytest.mark.parametrize(("start", "rounds"), [("17:35", 11), ("20:55", 1), ("21:00", 0)])
def test_scheduled_retry_budget_and_cutoff_notice(tmp_path, monkeypatch, job_clock, start, rounds):
    job_clock[0] = datetime.fromisoformat(f"2026-12-04T{start}:00+08:00")
    called, notices = [], []

    def collect_pending(work, image, market_date, codes, evidence, *, cutoff, round_number):
        assert cutoff.isoformat() == "2026-12-04T21:00:00+08:00"
        called.append((round_number, job_clock[0]))
        return Counter(SUCCESS=1, _PENDING=1)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "publish", lambda *a, **k: pytest.fail("partial job published"))
    monkeypatch.setattr(daily, "notify_failure", lambda event: notices.append(event))
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    expected = datetime.fromisoformat("2026-12-04T21:00:00+08:00")
    assert job_clock[0] == expected
    assert [i for i, _ in called] == list(range(1, rounds + 1))
    assert all(
        b[1] - a[1] == timedelta(minutes=10) for a, b in zip(called, called[1:], strict=False)
    )
    assert len(notices) == 1
    event = json.loads(notices[0].read_bytes())
    assert event["observed_at"] == expected.isoformat()
    assert event["reason"] == "ASTOCK_DAILY_CUTOFF"
    assert not daily.DAILY.exists()


def test_interrupted_round_consumes_budget_and_mail_event_is_stable(
    tmp_path, monkeypatch, job_clock,
):
    work = daily.WORK / "astock-daily-20261204-scheduled"
    work.mkdir()
    daily.atomic_json(work / "retry.json", {
        "identity": {
            "market_date": "2026-12-04", "image": "sha256:" + "a" * 64,
            "source_revision": "b" * 40, "roster_sha256": "c" * 64,
        },
        "rounds": 10, "retry_at": None, "in_progress": True,
    })
    called, notices = [], []

    def collect_pending(*args, cutoff, round_number, **kwargs):
        called.append((round_number, job_clock[0]))
        return Counter(_PENDING=1)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "notify_failure", lambda p: notices.append(p.read_bytes()))
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    assert called == [(11, datetime.fromisoformat("2026-12-04T17:45:00+08:00"))]
    assert len(notices) == 2 and notices[0] == notices[1]


def test_retry_reuses_verified_batch_and_redispatches_only_unresolved(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "2")
    called = []

    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        called.append(str(rel))
        path = tmp_path / batch
        if len(called) == 2:
            # Round one's second batch dies before producing any output.
            return subprocess.CompletedProcess(args, 1)
        requests_file = tmp_path / str(rel).lstrip("/job/")
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            status = "SUCCESS" if batch == "batch-000" else "EMPTY"
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, status)
            rows.append({
                "request": item, "status": status,
                "records": [{"close": "1"}] if status == "SUCCESS" else [],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(hours=3, minutes=30)
    codes = ("sh.600001", "sz.000001")
    first = daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff)
    assert first["SUCCESS"] == 2
    second = daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff,
                                   round_number=2)
    assert second["SUCCESS"] == 2 and second["EMPTY"] == 2
    # batch-000 finished round one with SUCCESS rows, so round two only
    # re-dispatches the still-unresolved rows of batch-001.
    assert called[0].endswith("batch-000/requests.json")
    assert called[1].endswith("batch-001/requests.json")
    assert len(called) == 3 and called[2].endswith("batch-001/requests.json")
    assert "round-02" in called[2]


def test_inflight_batch_is_stopped_when_cutoff_arrives(tmp_path, monkeypatch, job_clock):
    deadline = job_clock[0] + timedelta(seconds=2)
    calls = []

    def docker(args, **kwargs):
        calls.append((args, kwargs["timeout"]))
        if "run" in args:
            job_clock[0] = deadline
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    timed_out = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), None,
                                      cutoff=deadline)
    assert not timed_out["SUCCESS"] and not timed_out["EMPTY"] and not timed_out["FAILED"]
    run, stop = calls
    assert run[1] == 2
    assert stop[0][-3:] == ["rm", "-f", run[0][run[0].index("--name") + 1]]
    assert not (tmp_path / "batch-000/stdout.json").exists()


def test_unconfirmed_container_stop_prevents_any_further_dispatch(
    tmp_path, monkeypatch, job_clock,
):
    called = []

    def collect_pending(*args, **kwargs):
        called.append(job_clock[0])
        raise daily.BatchCleanupError("fixture")

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "notify_failure", lambda _: None)
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    job_clock[0] = datetime.fromisoformat("2026-12-04T20:00:00+08:00")
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    assert len(called) == 1


def test_failure_mail_reuses_delivery_receipt(tmp_path, monkeypatch, job_clock):
    monkeypatch.setattr(mail, "CN01_DAILY_RECEIPTS", daily.RECEIPTS)
    monkeypatch.setenv("QUANTHUS_RESEND_FROM", "daily@example.invalid")
    monkeypatch.setenv("QUANTHUS_RESEND_TO", "ops@example.invalid")
    monkeypatch.setenv("QUANTHUS_RESEND_API_KEY", "fixture")
    monkeypatch.setenv("QUANTHUS_RESEND_RETRIES", "0")
    event_dir = daily.RECEIPTS / "events"
    event_dir.mkdir(parents=True)
    event = event_dir / "daily-2026-12-04-cn01-astock.json"
    daily.write_json(event, {
        "kind": "p10-container-job-event-v1", "role": "daily", "status": "failed",
        "run_id": event.stem, "market_date": "2026-12-04", "reason": "ASTOCK_DAILY_CUTOFF",
        "observed_at": "2026-12-04T21:00:00+08:00", "pipeline_revision": "b" * 40,
        "manifests": [], "execution_authorized": False,
    })
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, _):
            return b'{"id":"test-receipt"}'

    def send(req, *, timeout):
        calls.append(json.loads(req.data))
        assert req.get_header("Idempotency-key")
        return Response()

    monkeypatch.setattr(mail.request, "urlopen", send)
    assert mail.notify_cn01_daily_failure(event) == "sent"
    assert mail.notify_cn01_daily_failure(event) == "already_sent"
    assert len(calls) == 1 and "21:00" in calls[0]["text"]


def receipt_canonical(request: dict) -> dict:
    day_fields = [
        "date", "code", "open", "high", "low", "close", "volume", "amount", "turn",
        "pctChg", "tradestatus", "isST", "peTTM", "pbMRQ", "psTTM", "pcfNcfTTM",
    ]
    minute_fields = ["date", "time", "code", "open", "high", "low", "close", "volume", "amount"]
    canonical = {
        "provider": "baostock", "host": "public-api.baostock.com", "port": 10030,
        "api": "query_history_k_data_plus", "frequency": request["frequency"],
        "vendor_frequency": "d" if request["frequency"] == "1d" else "5",
        "adjustflag": "3", "code": request["code"], "date": request["date"],
        "timezone": "Asia/Shanghai",
        "fields": day_fields if request["frequency"] == "1d" else minute_fields,
        "first_page": 1, "page_size": 2000,
    }
    return canonical


def write_receipt(path: Path, request: dict, status: str) -> str:
    canonical = receipt_canonical(request)
    identity = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()
    document = {
        "schema": "baostock-receipt.v2", "request": canonical,
        "request_identity_sha256": identity, "status": status,
    }
    path.write_text(json.dumps(document, sort_keys=True) + "\n")
    return daily.sha(path)


def batch_fixture(root: Path) -> tuple[Path, list[dict], dict]:
    directory = root / "batch-000"
    evidence = directory / "evidence"
    evidence.mkdir(parents=True)
    receipt = evidence / "receipt.json"
    requested = [{"code": "sz.000001", "date": "2026-12-04", "frequency": "1d"}]
    write_receipt(receipt, requested[0], "SUCCESS")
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


def test_receiptless_failed_rows_are_accepted_and_other_null_receipts_rejected(tmp_path):
    output, requests, payload = batch_fixture(tmp_path)
    row = payload["results"][0]
    receiptless_failed = dict(row, status="FAILED", records=[], receipt=None,
                              receipt_sha256=None, reason="BATCH_TIMEOUT")
    output.write_text(json.dumps(dict(payload, results=[receiptless_failed])))
    assert daily.verify_batch(output, requests, tmp_path, allow_failed=True)["FAILED"] == 1
    with pytest.raises(ValueError):
        daily.verify_batch(output, requests, tmp_path)
    for bad in (
        dict(row, receipt=None, receipt_sha256=None),  # SUCCESS without evidence
        dict(receiptless_failed, receipt_sha256="0" * 64),  # hash without file
        dict(receiptless_failed, records=[{"close": "1"}]),  # payload without evidence
        dict(receiptless_failed, status="EMPTY"),  # EMPTY without evidence
    ):
        output.write_text(json.dumps(dict(payload, results=[bad])))
        with pytest.raises(ValueError, match="BATCH"):
            daily.verify_batch(output, requests, tmp_path, allow_failed=True)


def test_rejects_missing_duplicated_or_unbound_rows(tmp_path):
    output, requests, payload = batch_fixture(tmp_path)
    assert daily.verify_batch(output, requests, tmp_path)["SUCCESS"] == 1
    row = payload["results"][0]
    for invalid in ([], [row, row], [dict(row, receipt_sha256="0" * 64)]):
        output.write_text(json.dumps(dict(payload, results=invalid)))
        with pytest.raises(ValueError):
            daily.verify_batch(output, requests, tmp_path)


def test_rejects_cross_batch_and_attempt_namespaced_receipts(tmp_path):
    output, requests, payload = batch_fixture(tmp_path)
    row = payload["results"][0]
    other = tmp_path / "batch-001" / "evidence" / "000-1" / "receipt.json"
    other.parent.mkdir(parents=True)
    write_receipt(other, requests[0], "SUCCESS")
    output.write_text(json.dumps(dict(payload, results=[dict(
        row, receipt="/job/batch-001/evidence/000-1/receipt.json",
        receipt_sha256=daily.sha(other),
    )])))
    with pytest.raises(ValueError, match="BATCH_RECEIPT_MISMATCH"):
        daily.verify_batch(output, requests, tmp_path)

    attempt = tmp_path / "attempts" / "round-02" / "batch-000" / "evidence" / "000-1" / "receipt.json"
    attempt.parent.mkdir(parents=True)
    write_receipt(attempt, requests[0], "SUCCESS")
    output.write_text(json.dumps(dict(payload, results=[dict(
        row, receipt="/job/attempts/round-02/batch-000/evidence/000-1/receipt.json",
        receipt_sha256=daily.sha(attempt),
    )])))
    assert daily.verify_batch(output, requests, tmp_path)["SUCCESS"] == 1


@pytest.mark.parametrize("mutate", ["code", "date", "frequency", "status", "identity"])
def test_rejects_receipt_content_mismatch(tmp_path, mutate):
    output, requests, payload = batch_fixture(tmp_path)
    row = payload["results"][0]
    receipt = tmp_path / row["receipt"].removeprefix("/job/")
    document = json.loads(receipt.read_bytes())
    if mutate == "identity":
        document["request_identity_sha256"] = "0" * 64
    elif mutate == "status":
        document["status"] = "FAILED"
    else:
        document["request"][mutate] = {"code": "sh.600000", "date": "2026-12-03",
                                       "frequency": "5m"}[mutate]
        document["request_identity_sha256"] = hashlib.sha256(
            json.dumps(document["request"], sort_keys=True, separators=(",", ":"),
                       ensure_ascii=True).encode()
        ).hexdigest()
    receipt.write_text(json.dumps(document, sort_keys=True) + "\n")
    output.write_text(json.dumps(dict(payload, results=[
        dict(row, receipt_sha256=daily.sha(receipt)),
    ])))
    with pytest.raises(ValueError, match="BATCH_RECEIPT_MISMATCH"):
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


def test_cutoff_during_packaging_never_exposes_ready(tmp_path, job_clock):
    output = tmp_path / "daily"
    (output / "current").mkdir(parents=True)
    (output / "releases").mkdir()
    work = tmp_path / "job"
    batch_fixture(work)
    with pytest.raises(ValueError, match="DAILY_CUTOFF_REACHED"):
        daily.publish(work, output, completed_summary("2026-12-04"), cutoff=job_clock[0])
    assert not (work / "package" / "READY").exists()
    assert not (output / "current" / "CURRENT.json").exists()
    assert not list((output / "releases").iterdir())


def test_manual_run_retries_a_failed_round_and_completes(tmp_path, monkeypatch, job_clock):
    calls = []

    def collect_pending(work, image, market_date, codes, evidence, *, cutoff, round_number):
        assert cutoff is None
        calls.append((round_number, job_clock[0]))
        if round_number == 1:
            raise ValueError("BATCH_NOT_ACCEPTED: batch-000: synthetic")
        return Counter(SUCCESS=2)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    from quanthus.tdx_presence import TdxEvidence
    evidence = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "PRESENT_PRICED"})
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: evidence)
    monkeypatch.setattr(daily, "publish", lambda work, output, summary, **options: work)
    monkeypatch.setattr(daily, "notify_failure", lambda _: pytest.fail("manual runs never mail"))
    release = daily.manual_collection(
        argparse.Namespace(image="sha256:" + "a" * 64, source_revision="b" * 40,
                           roster_sha256="c" * 64, roster=tmp_path / "roster.json"),
        "2026-12-04",
    )
    assert release is not None
    assert [round_number for round_number, _ in calls] == [1, 2]
    assert calls[1][1] - calls[0][1] == timedelta(minutes=10)


def test_manual_exhaustion_reports_without_mail_or_event(tmp_path, monkeypatch, job_clock):
    def collect_pending(*args, **kwargs):
        return Counter(FAILED=2, _PENDING=2)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: None)
    monkeypatch.setattr(daily, "publish", lambda *a, **k: pytest.fail("incomplete run published"))
    monkeypatch.setattr(daily, "notify_failure", lambda _: pytest.fail("manual runs never mail"))
    monkeypatch.setenv("ASTOCK_RETRY_WAIT_SECONDS", "1")
    release = daily.manual_collection(
        argparse.Namespace(image="sha256:" + "a" * 64, source_revision="b" * 40,
                           roster_sha256="c" * 64, roster=tmp_path / "roster.json"),
        "2026-12-04",
    )
    assert release is None
    assert not (daily.RECEIPTS / "events").exists()


def test_checkpoint_reset_skips_existing_attempt_rounds(tmp_path, monkeypatch, job_clock):
    work = daily.WORK / "astock-daily-20261204-manual"
    (work / "attempts" / "round-01" / "batch-000").mkdir(parents=True)
    (work / "attempts" / "round-01" / "batch-000" / "stdout.json").write_text("interrupted")
    calls = []

    def collect_pending(work_arg, image, market_date, codes, evidence, *, cutoff, round_number):
        calls.append(round_number)
        return Counter(SUCCESS=2)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    from quanthus.tdx_presence import TdxEvidence
    evidence = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "PRESENT_PRICED"})
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: evidence)
    monkeypatch.setattr(daily, "publish", lambda work_arg, output, summary, **options: work_arg)
    release = daily.manual_collection(
        argparse.Namespace(image="sha256:" + "a" * 64, source_revision="b" * 40,
                           roster_sha256="c" * 64, roster=tmp_path / "roster.json"),
        "2026-12-04",
    )
    assert release is not None
    assert calls == [2]


def test_manual_resume_reuses_checkpoint_and_verified_release(tmp_path, monkeypatch, job_clock):
    identity = {
        "market_date": "2026-12-04", "image": "sha256:" + "a" * 64,
        "source_revision": "b" * 40, "roster_sha256": "c" * 64,
    }
    work = daily.WORK / "astock-daily-20261204-manual"
    work.mkdir(parents=True)
    daily.atomic_json(work / "retry.json", {
        "identity": identity, "rounds": 10, "retry_at": None, "in_progress": True,
    })
    calls = []

    def collect_pending(*args, round_number, **kwargs):
        calls.append(round_number)
        return Counter(FAILED=1, _PENDING=1)

    monkeypatch.setattr(daily, "collect_pending", collect_pending)
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: None)
    monkeypatch.setattr(daily, "publish", lambda *a, **k: pytest.fail("incomplete run published"))
    monkeypatch.setenv("ASTOCK_RETRY_WAIT_SECONDS", "1")
    args = argparse.Namespace(image=identity["image"], source_revision=identity["source_revision"],
                              roster_sha256=identity["roster_sha256"], roster=tmp_path / "roster.json")
    assert daily.manual_collection(args, "2026-12-04") is None
    assert calls == [11]
    saved = json.loads((work / "retry.json").read_bytes())
    assert saved["rounds"] == 11 and saved["identity"] == identity

def test_batch_resources_and_timeouts_come_from_environment(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_MEMORY_MB", "256")
    monkeypatch.setenv("ASTOCK_BATCH_CPU_MILLIS", "500")
    monkeypatch.setenv("ASTOCK_BATCH_TIMEOUT_SECONDS", "300")
    seen = []

    def docker(args, **kwargs):
        seen.append(args)
        if "run" in args:
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), None,
                          cutoff=job_clock[0] + timedelta(hours=1))
    run = seen[0]
    assert run[run.index("--memory") + 1] == "256m"
    assert run[run.index("--cpus") + 1] == "0.5"
    assert run[run.index("--timeout") + 1] == "300"


def test_batch_size_env_controls_request_partitioning(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "2")
    seen = []

    def docker(args, **kwargs):
        seen.append(args)
        if "run" in args:
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    daily.collect_pending(tmp_path, "image", "2026-12-04", ("sh.600001", "sz.000001"), None,
                          cutoff=job_clock[0] + timedelta(hours=1))
    assert (tmp_path / "attempts/round-01/batch-000").is_dir()
    assert (tmp_path / "attempts/round-01/batch-001").is_dir()
    assert not (tmp_path / "attempts/round-01/batch-002").exists()


def test_collection_window_reads_environment(monkeypatch):
    monkeypatch.setenv("ASTOCK_COLLECTION_START", "15:30")
    monkeypatch.setenv("ASTOCK_COLLECTION_CUTOFF", "21:00")
    start, cutoff = daily.collection_window()
    assert (start.hour, start.minute) == (15, 30)
    assert (cutoff.hour, cutoff.minute) == (21, 0)
    monkeypatch.setenv("ASTOCK_COLLECTION_START", "25:00")
    with pytest.raises(ValueError, match="ASTOCK_COLLECTION_START_INVALID"):
        daily.collection_window()
    monkeypatch.setenv("ASTOCK_COLLECTION_START", "21:30")
    with pytest.raises(ValueError, match="ASTOCK_COLLECTION_WINDOW_INVALID"):
        daily.collection_window()


def test_scheduled_before_window_error_uses_env_start(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_COLLECTION_START", "15:30")
    job_clock[0] = datetime.fromisoformat("2026-12-04T15:29:00+08:00")
    monkeypatch.setattr(daily, "collect_pending",
                        lambda *a, **k: pytest.fail("dispatched before window"))
    monkeypatch.setattr(daily, "notify_failure", lambda _: None)
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    job_clock[0] = datetime.fromisoformat("2026-12-04T15:31:00+08:00")
    monkeypatch.setattr(daily, "collect_pending", lambda *a, **k: Counter(SUCCESS=2))
    monkeypatch.setattr(daily, "publish", lambda *a, **k: daily.WORK)
    assert daily.main(run_args(tmp_path, "scheduled")) == 0


def test_priced_empty_rows_block_completion_but_absent_empty_is_final(tmp_path, monkeypatch, job_clock):
    from quanthus.tdx_presence import TdxEvidence

    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "EMPTY")
            rows.append({
                "request": item, "status": "EMPTY", "records": [],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    priced = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "PRESENT_PRICED"})
    counts = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), priced,
                                   cutoff=job_clock[0] + timedelta(hours=1))
    assert counts["EMPTY"] == 2 and counts["_BLOCKED_EMPTY"] == 2

    for child in sorted(tmp_path.iterdir()):
        if child.is_dir():
            import shutil
            shutil.rmtree(child)
    absent = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "ABSENT"})
    counts = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), absent,
                                   cutoff=job_clock[0] + timedelta(hours=1))
    assert counts["EMPTY"] == 2 and counts["_BLOCKED_EMPTY"] == 0


def test_priced_empty_job_never_publishes_and_evidence_reloads_each_round(
    tmp_path, monkeypatch, job_clock,
):
    from quanthus.tdx_presence import TdxEvidence
    loads = []
    evidence = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "PRESENT_PRICED"})

    def load(market_date, codes):
        loads.append(market_date)
        return evidence

    monkeypatch.setattr(daily, "load_tdx_presence", load)
    monkeypatch.setattr(daily, "collect_pending",
                        lambda *a, **k: Counter(EMPTY=2, _BLOCKED_EMPTY=2, _PENDING=2))
    monkeypatch.setattr(daily, "publish", lambda *a, **k: pytest.fail("empty job published"))
    monkeypatch.setattr(daily, "notify_failure", lambda _: None)
    monkeypatch.setenv("ASTOCK_RETRY_WAIT_SECONDS", "1")
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    # PRESENT_PRICED evidence amplifies the budget to the full TDX window:
    # one admission load plus one reload per round.
    assert len(loads) == 22

def test_evidenceless_empty_rows_are_blocked_by_collect_pending_itself(
    tmp_path, monkeypatch, job_clock,
):
    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "EMPTY")
            rows.append({
                "request": item, "status": "EMPTY", "records": [],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    counts = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), None,
                                   cutoff=job_clock[0] + timedelta(hours=1), round_number=1)
    assert counts["EMPTY"] == 2 and counts["_BLOCKED_EMPTY"] == 2
    # The blocked count never expires: unexplained EMPTY rows are never final.
    late = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), None,
                                 cutoff=job_clock[0] + timedelta(hours=1), round_number=11)
    assert late["EMPTY"] == 2 and late["_BLOCKED_EMPTY"] == 2


def test_evidenceless_empty_job_never_publishes_and_reports_cutoff(
    tmp_path, monkeypatch, job_clock,
):
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: None)
    monkeypatch.setattr(daily, "collect_pending",
                        lambda *a, **k: Counter(EMPTY=2, _BLOCKED_EMPTY=2, _PENDING=2))
    monkeypatch.setattr(daily, "publish", lambda *a, **k: pytest.fail("empty job published"))
    notices = []
    monkeypatch.setattr(daily, "notify_failure", lambda event: notices.append(event))
    monkeypatch.setenv("ASTOCK_RETRY_WAIT_SECONDS", "1")
    assert daily.main(run_args(tmp_path, "scheduled")) == 1
    # No amplification without evidence: exactly the normal round budget runs,
    # then the job reports a loud cutoff failure instead of publishing.
    assert len(notices) == 1
    event = json.loads(notices[0].read_bytes())
    assert event["reason"] == "ASTOCK_DAILY_CUTOFF"
    assert not daily.DAILY.exists() or not list((daily.DAILY / "releases").iterdir())


def test_batch_width_extends_beyond_three_digits_for_small_batch_sizes():
    assert daily.batch_width(10450, 128) == 3
    assert daily.batch_width(10450, 64) == 3
    assert daily.batch_width(10450, 10) == 4
    assert daily.batch_width(10450, 1) == 5
    assert daily.batch_width(2, 128) == 3


def test_compose_and_dropins_use_node_parameterized_identities():
    root = Path(__file__).resolve().parents[2]
    compose = (root / "ops/compose/astock-daily/compose.yaml").read_text()
    assert "${HOST_UID:-995}:${HOST_GID:-995}" in compose
    assert "${QUANTHUS_NODE:-cn01}" in compose
    assert 'user: "995:995"' not in compose
    for name in ("astock-daily@.service.d-0913-compose.conf", "astock-tdx@.service.d-0913-compose.conf"):
        dropin = (root / "ops/systemd" / name).read_text()
        assert "Environment=QUANTHUS_NODE=cn01" in dropin
        assert "Environment=HOST_UID=995" in dropin
        assert "Environment=DOCKER_GID=118" in dropin
    daily_dropin = (root / "ops/systemd/astock-daily@.service.d-0913-compose.conf").read_text()
    assert "TimeoutStartSec=12h" in daily_dropin
    assert "TimeoutStartSec=4h" not in daily_dropin
    tdx_dropin = (root / "ops/systemd/astock-tdx@.service.d-0913-compose.conf").read_text()
    assert "TimeoutStartSec=30min" in tdx_dropin

def test_receipt_paths_and_event_run_id_follow_node_identity(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANTHUS_NODE", "oci-1c")
    import importlib
    import quanthus.cn01_astock_daily as daily_mod
    importlib.reload(daily_mod)
    try:
        assert "oci-1c-daily-collection" in str(daily_mod.RECEIPTS)
        assert daily_mod.node_id() == "oci-1c"
    finally:
        monkeypatch.delenv("QUANTHUS_NODE", raising=False)
        importlib.reload(daily_mod)
    assert "cn01-daily-collection" in str(daily.RECEIPTS)


def test_manifest_binds_node_collection_parameters(tmp_path):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)
    release = daily.publish(work, root, completed_summary("2026-12-04"))
    inputs = json.loads((release / "package" / "manifest.json").read_bytes())["inputs"]
    assert inputs["node"] == "cn01"
    assert inputs["batch_size"] == 128
    assert inputs["batch_timeout_seconds"] == 180

def test_invalid_node_identity_fails_at_import(tmp_path):
    import os
    import sys

    import subprocess as sp
    result = sp.run(
        [sys.executable, "-c",
         "import os; os.environ['QUANTHUS_NODE'] = '../evil';"
         "import quanthus.cn01_astock_daily"],
        capture_output=True, text=True, env={**os.environ, "QUANTHUS_NODE": "../evil",
                                              "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")},
    )
    assert result.returncode != 0
    assert "QUANTHUS_NODE_INVALID" in result.stderr

def test_batch_pace_spreads_dispatch_across_slots(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_PACE_SECONDS", "10")
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "1")
    dispatches = []

    def docker(args, *, stdout, stderr, check, timeout):
        dispatches.append(job_clock[0])
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "SUCCESS")
            rows.append({
                "request": item, "status": "SUCCESS", "records": [{"close": "1"}],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        job_clock[0] += timedelta(seconds=2)  # each batch takes two seconds
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(hours=1)
    daily.collect_pending(tmp_path, "image", "2026-12-04", ("sh.600001", "sz.000001"), None,
                          cutoff=cutoff)
    # four single-request batches: each takes two seconds then sleeps the
    # remaining eight, so consecutive dispatches are exactly the pace apart.
    assert len(dispatches) == 4
    assert all(
        b - a == timedelta(seconds=10) for a, b in zip(dispatches, dispatches[1:], strict=False)
    )


def test_batch_pace_zero_dispatches_without_sleeping(tmp_path, monkeypatch, job_clock):
    started = job_clock[0]

    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "SUCCESS")
            rows.append({
                "request": item, "status": "SUCCESS", "records": [{"close": "1"}],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(hours=1)
    daily.collect_pending(tmp_path, "image", "2026-12-04", ("sz.000001",), None, cutoff=cutoff)
    assert job_clock[0] == started  # no pacing means no artificial delay

def test_pacing_only_applies_to_real_dispatches_in_sparse_rounds(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_PACE_SECONDS", "10")
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "1")
    dispatches = []

    def docker(args, *, stdout, stderr, check, timeout):
        dispatches.append(job_clock[0])
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "SUCCESS")
            rows.append({
                "request": item, "status": "SUCCESS", "records": [{"close": "1"}],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(hours=1)
    codes = ("sh.600001", "sz.000001")
    # round one: every batch is pending, so pacing applies everywhere.
    daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff)
    first = list(dispatches)
    assert len(first) == 4
    assert all(b - a == timedelta(seconds=10) for a, b in zip(first, first[1:], strict=False))

    # round two simulates one lost canonical file: only that batch is still
    # pending, so it dispatches immediately without paying pace for the
    # completed slots, and there is no trailing sleep.
    (tmp_path / "batch-003" / "stdout.json").unlink()
    dispatches.clear()
    resumed_at = job_clock[0]
    daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff,
                          round_number=2)
    assert len(dispatches) == 1
    assert dispatches[0] == resumed_at


def test_all_canonical_resume_never_sleeps(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_PACE_SECONDS", "10")
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "1")

    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "SUCCESS")
            rows.append({
                "request": item, "status": "SUCCESS", "records": [{"close": "1"}],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(hours=1)
    codes = ("sh.600001", "sz.000001")
    daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff)
    finished_first = job_clock[0]
    # every row is already canonical SUCCESS: a resumed process walks all
    # slots for verification and returns immediately, paying no pace at all.
    daily.collect_pending(tmp_path, "image", "2026-12-04", codes, None, cutoff=cutoff,
                          round_number=2)
    assert job_clock[0] == finished_first


def test_cutoff_during_pacing_sleep_stops_the_round(tmp_path, monkeypatch, job_clock):
    monkeypatch.setenv("ASTOCK_BATCH_PACE_SECONDS", "60")
    monkeypatch.setenv("ASTOCK_BATCH_SIZE", "1")

    def docker(args, *, stdout, stderr, check, timeout):
        rel = Path(args[args.index("--requests-json") + 1])
        batch = rel.parts[-2]
        path = tmp_path / batch
        requested = json.loads((tmp_path / str(rel).removeprefix("/job/")).read_bytes())
        rows = []
        for index, item in enumerate(requested):
            receipt = path / "evidence" / f"{index:03d}-1" / "receipt.json"
            receipt.parent.mkdir(parents=True, exist_ok=True)
            write_receipt(receipt, item, "EMPTY")
            rows.append({
                "request": item, "status": "EMPTY", "records": [],
                "receipt": f"/job/{batch}/evidence/{index:03d}-1/receipt.json",
                "receipt_sha256": daily.sha(receipt),
            })
        stdout.write(json.dumps({"schema": "baostock-batch-output.v1", "results": rows}).encode())
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(daily.subprocess, "run", docker)
    cutoff = job_clock[0] + timedelta(seconds=90)
    counts = daily.collect_pending(tmp_path, "image", "2026-12-04", ("sh.600001", "sz.000001"),
                                   None, cutoff=cutoff)
    # the pace would space four dispatches across three minutes, but the
    # cutoff at 90s ends the round after at most two dispatches.
    assert job_clock[0] <= cutoff + timedelta(seconds=61)

def test_publish_falls_back_to_verified_copy_on_exdev(tmp_path, monkeypatch):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)

    original_rename = type(work).rename
    release_target = root / "releases" / work.name
    def exdev_rename(self, target):
        if self == work and Path(str(target)) == release_target:
            raise OSError(18, "Invalid cross-device link")
        return original_rename(self, target)

    monkeypatch.setattr(type(work), "rename", exdev_rename)
    release = daily.publish(work, root, completed_summary("2026-12-04"))
    assert release == root / "releases" / work.name
    assert not work.exists()
    manifest = release / "package" / "manifest.json"
    assert manifest.with_name("READY").read_text().strip() == daily.sha(manifest)
    for line in (release / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split(None, 1)
        assert daily.sha(release / name) == expected


def test_copy_member_mismatch_removes_partial_release_and_keeps_work(tmp_path, monkeypatch):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)

    original_rename = type(work).rename
    release_target = root / "releases" / work.name
    def exdev_rename(self, target):
        if self == work and Path(str(target)) == release_target:
            raise OSError(18, "Invalid cross-device link")
        return original_rename(self, target)

    original_copy = daily.shutil.copytree
    def corrupting_copy(src, dst, *args, **kwargs):
        # copytree recurses through the same module attribute; only corrupt
        # after the outermost copy completes, not during nested copies.
        result = original_copy(src, dst, *args, **kwargs)
        if Path(str(src)) == work:
            (Path(str(dst)) / "batch-000" / "stdout.json").write_text("corrupted")
        return result

    monkeypatch.setattr(type(work), "rename", exdev_rename)
    monkeypatch.setattr(daily.shutil, "copytree", corrupting_copy)
    with pytest.raises(ValueError, match="RELEASE_COPY_MEMBER_MISMATCH"):
        daily.publish(work, root, completed_summary("2026-12-04"))
    assert work.exists()  # sealed work survives a failed copy
    assert not list((root / "releases").iterdir())

def test_partial_release_is_rebuilt_instead_of_blocking(tmp_path, monkeypatch):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)
    # simulate an interrupted copy fallback: partial release dir exists
    partial = root / "releases" / work.name
    partial.mkdir()
    (partial / "stale-fragment").write_text("interrupted")
    release = daily.publish(work, root, completed_summary("2026-12-04"))
    assert release == root / "releases" / work.name
    assert (release / "package" / "manifest.json").is_file()
    renamed = root / "releases" / (work.name + ".partial")
    assert (renamed / "stale-fragment").is_file()

def test_partial_copy_release_is_not_verified_and_gets_rebuilt(tmp_path):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)
    summary = completed_summary("2026-12-04")
    release = daily.publish(work, root, summary)
    identity = {
        "market_date": "2026-12-04", "image": summary["image"],
        "source_revision": summary["source_revision"], "roster_sha256": summary["roster_sha256"],
    }
    assert daily.verified_release(release, identity)
    # simulate the audit's case: copytree copied package/ + SHA256SUMS but
    # died before the batch member arrived.
    (release / "batch-000" / "stdout.json").unlink()
    assert not daily.verified_release(release, identity)
    # a member that exists but no longer matches must fail loudly instead.
    daily.write_json(release / "batch-000" / "stdout.json", {"schema": "forged"})
    with pytest.raises(ValueError, match="EXISTING_RELEASE_NOT_VERIFIED"):
        daily.verified_release(release, identity)

def test_truncated_ledger_and_missing_package_files_are_rebuilt(tmp_path):
    root = tmp_path / "data" / "daily"
    (root / "current").mkdir(parents=True)
    (root / "releases").mkdir()
    work = tmp_path / "work" / "astock-daily-20261204-test"
    result, requests, _ = batch_fixture(work)
    daily.verify_batch(result, requests, work)
    release = daily.publish(work, root, completed_summary("2026-12-04"))
    identity = {
        "market_date": "2026-12-04", "image": "sha256:" + "a" * 64,
        "source_revision": "b" * 40, "roster_sha256": "c" * 64,
    }
    # truncated ledger: dropping the batch line must not vouch for anything.
    lines = (release / "SHA256SUMS").read_text().splitlines()
    (release / "SHA256SUMS").write_text("\n".join(lines[:2]) + "\n")
    assert not daily.verified_release(release, identity)
    # restore, then remove READY: a copy that died before finishing package/
    # is incomplete, not corrupt.
    (release / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    (release / "package" / "READY").unlink()
    assert not daily.verified_release(release, identity)

def test_amplified_rounds_do_not_conflict_at_resume(tmp_path, monkeypatch, job_clock):
    from quanthus.tdx_presence import TdxEvidence
    identity = {
        "market_date": "2026-12-04", "image": "sha256:" + "a" * 64,
        "source_revision": "b" * 40, "roster_sha256": "c" * 64,
    }
    work = daily.WORK / "astock-daily-20261204-manual"
    work.mkdir(parents=True)
    daily.atomic_json(work / "retry.json", {
        "identity": identity, "rounds": 13, "retry_at": None, "in_progress": False,
    })
    evidence = TdxEvidence("2026-12-04", "a" * 64, 1, {"sz.000001": "PRESENT_PRICED"})
    monkeypatch.setattr(daily, "load_tdx_presence", lambda *a: evidence)
    monkeypatch.setattr(daily, "collect_pending",
                        lambda *a, **k: Counter(SUCCESS=2))
    monkeypatch.setattr(daily, "publish", lambda *a, **k: work)
    args = argparse.Namespace(image=identity["image"], source_revision=identity["source_revision"],
                              roster_sha256=identity["roster_sha256"], roster=tmp_path / "roster.json")
    # rounds consumed inside the amplified budget must not conflict at resume.
    assert daily.manual_collection(args, "2026-12-04") is not None


def test_tdx_only_ignores_a_held_collection_lock(tmp_path, monkeypatch, capsys):
    # The 16:23 TDX timer must still download while collection holds the
    # lock: a rejected download strands suspended EMPTY rows until cutoff.
    import fcntl

    freeze_utc(monkeypatch, "2026-12-04T08:30:00+00:00")
    calendar_fixture(tmp_path / "calendar.parquet", [("SSE", date(2026, 12, 4), 1)])
    lock_path = tmp_path / "run" / "collect.lock"
    monkeypatch.setattr(daily, "LOCK", lock_path)
    monkeypatch.setattr(daily, "WORK", tmp_path / "work")
    monkeypatch.setattr(daily.os, "umask", lambda _: 0)
    monkeypatch.setattr(daily, "scheduled_tdx_download",
                        lambda args, market_date: tmp_path / "evidence.json")
    lock_path.parent.mkdir(parents=True)
    with lock_path.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert daily.main(run_args(tmp_path, "scheduled") + ["--tdx-only"]) == 0
    captured = capsys.readouterr()
    assert "evidence.json" in captured.out


def test_collection_still_fails_when_the_lock_is_held(tmp_path, monkeypatch, capsys):
    # Splitting the TDX path out of the lock must not weaken mutual
    # exclusion between collection runs.
    import fcntl

    freeze_utc(monkeypatch, "2026-12-04T08:30:00+00:00")
    calendar_fixture(tmp_path / "calendar.parquet", [("SSE", date(2026, 12, 4), 1)])
    lock_path = tmp_path / "run" / "collect.lock"
    monkeypatch.setattr(daily, "LOCK", lock_path)
    monkeypatch.setattr(daily, "WORK", tmp_path / "work")
    monkeypatch.setattr(daily.os, "umask", lambda _: 0)
    monkeypatch.setattr(daily, "notify_failure", lambda _: None)
    monkeypatch.setattr(daily, "read_codes", lambda *_: pytest.fail("collection started"))
    lock_path.parent.mkdir(parents=True)
    with lock_path.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert daily.main(run_args(tmp_path, "scheduled")) == 1
    captured = capsys.readouterr()
    assert "Resource temporarily unavailable" in captured.err


def test_concurrent_tdx_downloads_are_serialized(tmp_path, monkeypatch):
    # Two overlapping downloads must not interleave their shared-day input:
    # the second caller waits, then revalidates the cache and downloads
    # nothing when the first one already produced valid evidence.
    import fcntl

    monkeypatch.setattr(daily, "TDX_LOCK", tmp_path / "run" / "tdx.lock")
    monkeypatch.setattr(daily, "TDX_PRESENCE_ROOT", tmp_path / "tdx-presence")
    args = argparse.Namespace(image="sha256:" + "a" * 64, roster=None, roster_sha256=None)
    codes = ("sz.000001",)
    monkeypatch.setattr(daily, "read_codes", lambda *_: codes)
    calls = []

    def fake_download(directory, image, market_date, codes):
        calls.append(market_date)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(daily, "download_tdx_presence", fake_download)
    directory, evidence, package = daily._tdx_paths("2026-12-04")
    loaded = [False]

    def fake_load(*a):
        # Valid evidence only exists after the first download finished.
        return object() if calls and evidence.exists() else None

    monkeypatch.setattr(daily.tdx_presence, "load", fake_load)
    first = daily.scheduled_tdx_download(args, "2026-12-04")
    second = daily.scheduled_tdx_download(args, "2026-12-04")
    assert calls == ["2026-12-04"]
    assert first == second == evidence


def test_tdx_download_waits_for_an_held_tdx_lock(tmp_path, monkeypatch):
    # A second caller must wait on the dedicated lock instead of racing the
    # shared input files; here the lock holder never produces evidence, so
    # the waiter still downloads exactly once after the lock releases.
    import fcntl
    import threading

    lock_path = tmp_path / "run" / "tdx.lock"
    monkeypatch.setattr(daily, "TDX_LOCK", lock_path)
    monkeypatch.setattr(daily, "TDX_PRESENCE_ROOT", tmp_path / "tdx-presence")
    args = argparse.Namespace(image="sha256:" + "a" * 64, roster=None, roster_sha256=None)
    monkeypatch.setattr(daily, "read_codes", lambda *_: ("sz.000001",))
    directory, evidence, package = daily._tdx_paths("2026-12-04")
    monkeypatch.setattr(daily.tdx_presence, "load", lambda *a: None)
    calls = []
    monkeypatch.setattr(daily, "download_tdx_presence",
                        lambda *a: calls.append(1))
    lock_path.parent.mkdir(parents=True)
    with lock_path.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        waiter = threading.Thread(
            target=daily.scheduled_tdx_download, args=(args, "2026-12-04"))
        waiter.start()
        assert calls == []  # blocked behind the held lock
    waiter.join(timeout=10)
    assert not waiter.is_alive()
    assert calls == [1]


