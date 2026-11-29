"""Round h1-sidecar-wiring-dev1-succ6-r1: H1 raw_history nightly injection.

The synthetic source fixture reuses the accepted 749A controlled-fixture
member shapes (tests/unit/test_p12_history.py): small real parquet members
plus a byte-constructed H1 mapping package (BASE-MEMBERS.json +
DAILY-MEMBERS.json) driving the real SourceMap, so the CLI/wrapper seam is
exercised against the production read path rather than a stubbed reader.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.p12_daily.daily_job import (
    build_raw_history_injection,
    _injection_input_evidence,
    run_daily,
)

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 24)
CUTOFF = datetime(2026, 11, 24, 22, 30, tzinfo=TZ)


def _write(path: Path, table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _sessions(n, end=None):
    end = end or MD
    return [end - timedelta(days=i) for i in range(n - 1, -1, -1)]


def _calendar_table(days, venue="SSE"):
    return pa.table({
        "venue_id": [venue] * len(days),
        "trade_date": days,
        "is_open": [True] * len(days),
        "calendar_session_id": [f"cal-{d.isoformat()}" for d in days],
        "open_at": [datetime(d.year, d.month, d.day, 1, 30, tzinfo=UTC) for d in days],
        "close_at": [datetime(d.year, d.month, d.day, 15, 0, tzinfo=UTC) for d in days],
        "observation_start": [datetime(d.year, d.month, d.day, 9, 30, tzinfo=UTC) for d in days],
        "knowledge_from": [datetime(d.year, d.month, d.day, 16, 0, tzinfo=UTC) for d in days],
    })


def _listing_table():
    return pa.table({
        "security_id": ["security-600000"],
        "listing_id": ["listing-600000"],
        "venue_id": ["SSE"],
        "effective_from": [datetime(2026, 1, 1, 0, 0, tzinfo=UTC)],
        "effective_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
        "knowledge_from": [datetime(2026, 1, 1, 0, 0, tzinfo=UTC)],
    })


def _security_table():
    return pa.table({
        "security_id": ["security-600000"],
        "company_id": ["company-1"],
        "instrument_type": ["common_equity"],
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)],
        "effective_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
    })


def _bar_table(days, listing="listing-600000"):
    n = len(days)
    return pa.table({
        "source_record_id": [f"src/code=600000/{d}" for d in days],
        "observation_end": [datetime(d.year, d.month, d.day, 16, 0, tzinfo=UTC) for d in days],
        "listing_id": [listing] * n,
        "calendar_session_id": [f"cal-{d}" for d in days],
        "interval_size": ["1d"] * n,
        "price_basis": ["UNADJUSTED"] * n,
        "currency": ["CNY"] * n,
        "open": [10.0 + i * 0.01 for i in range(n)],
        "high": [11.0 + i * 0.01 for i in range(n)],
        "low": [9.0 + i * 0.01 for i in range(n)],
        "close": [10.5 + i * 0.01 for i in range(n)],
        "volume": [1000.0] * n,
        "turnover": [10500.0] * n,
        "source_revision": ["rev-1"] * n,
        "record_source": ["primary"] * n,
        "knowledge_from": [datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC) for d in days],
        "knowledge_to": pa.array([None] * n, type=pa.timestamp("us", tz="UTC")),
    })


def build_h1_fixture(tmp_path: Path, market_date: date = MD) -> dict:
    """Materialize the H1 mapping package plus member payload tree.

    Layout: <root>/{BASE,DAILY}-MEMBERS.json is the mapping package root;
    <base>/... is the Base package payload root the member relative paths
    resolve against; <base>/base-manifest.json is the probed summary link.
    """
    base = tmp_path / "base"
    root = tmp_path / "h1"
    root.mkdir(parents=True)
    base.mkdir(parents=True)

    cal_days = _sessions(330, end=market_date)
    members: dict[str, list[str]] = {}

    def _reg(table: str, rel: str, table_bytes_writer) -> None:
        path = base / rel
        table_bytes_writer(path)
        members.setdefault(table, []).append(
            [rel, _sha256_file(path), path.stat().st_size, "READABLE", "2026"]
        )

    _reg("dwd_trading_calendar", "cal.parquet", lambda p: _write(p, _calendar_table(cal_days)))
    _reg("dwd_listing", "listing.parquet", lambda p: _write(p, _listing_table()))
    _reg("dwd_security", "dwd_security.parquet", lambda p: _write(p, _security_table()))
    _reg("dwd_security_identifier", "dwd_security_identifier.parquet", lambda p: _write(p, pa.table({
        "security_id": ["security-600000"], "identifier_namespace": ["code"],
        "identifier_value": ["600000"], "venue_id": ["SSE"]})))
    _reg("dwd_trading_venue", "dwd_trading_venue.parquet", lambda p: _write(p, pa.table({
        "venue_id": ["SSE"], "mic_code": ["XSHG"]})))
    _reg("dwd_listed_company", "dwd_listed_company.parquet", lambda p: _write(p, pa.table({
        "company_id": ["company-1"], "display_name": ["浦发银行"]})))
    _reg("dwd_company_industry_membership", "dwd_company_industry_membership.parquet", lambda p: _write(p, pa.table({
        "company_id": ["company-1"], "industry_node_id": ["ind-bank"],
        "membership_type": ["primary"],
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)],
        "effective_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
        "knowledge_from": [datetime(2026, 1, 1, tzinfo=UTC)]})))
    bar_rel = (
        "payload/dwd_security_bar/interval_size=1d/"
        "observation_start_year=2026/observation_start_month=11/part-0.parquet"
    )
    _reg("dwd_security_bar", bar_rel, lambda p: _write(p, _bar_table(cal_days)))

    manifest = {"package_id": "test-base", "kind": "test-base-manifest"}
    mb = json.dumps(manifest, sort_keys=True).encode()
    (base / "base-manifest.json").write_bytes(mb)
    manifest_sha = "sha256:" + hashlib.sha256(mb).hexdigest()

    base_doc = {
        "base_version": "2.5.1-test",
        "manifest_path": str(base / "base-manifest.json"),
        "manifest_sha256": manifest_sha,
        "tables": {table: {"members": rows} for table, rows in members.items()},
    }
    (root / "BASE-MEMBERS.json").write_text(json.dumps(base_doc, sort_keys=True))
    daily_doc = {"entries": {}, "t_through": MD.isoformat()}
    (root / "DAILY-MEMBERS.json").write_text(json.dumps(daily_doc, sort_keys=True))
    return {"root": root, "base": base, "manifest_sha": manifest_sha}


def test_injection_success_read_status_and_digests(tmp_path):
    fixture = build_h1_fixture(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    outcome = build_raw_history_injection(
        raw_history_root=fixture["root"],
        state_dir=state,
        account_id="SYN-PAPER-A",
        market_date=MD,
        decision_cutoff=CUTOFF,
        base_package_root=fixture["base"],
    )
    assert outcome["ok"] is True, outcome.get("error")
    assert outcome["reader_status"] == "READ"
    envelope = outcome["raw_history"]
    # v2 envelope contract (ruling FULLPOOL-SEAMS-DECISION sha256 46a504f2,
    # item D1 plan a): composite package::member identity everywhere.
    assert envelope["schema_version"] == "p11.raw-history-input.v2"
    assert outcome["envelope_sha256"].startswith("sha256:")
    assert outcome["coverage_sha256"].startswith("sha256:")
    binding = outcome["source_map_binding"]
    assert binding["base_members_sha256"] == _sha256_file(fixture["root"] / "BASE-MEMBERS.json")
    assert binding["daily_members_sha256"] == _sha256_file(fixture["root"] / "DAILY-MEMBERS.json")
    assert binding["raw_history_root"] == str(fixture["root"])
    evidence = _injection_input_evidence(outcome)
    assert evidence["kind"] == "p12.h1-raw-history-injection.v1"
    assert evidence["envelope_sha256"] == outcome["envelope_sha256"]
    assert evidence["purpose"] == "production_daily"
    assert "coverage" in evidence


def test_injection_missing_mapping_files_named(tmp_path):
    root = tmp_path / "h1"
    root.mkdir()
    outcome = build_raw_history_injection(
        raw_history_root=root,
        state_dir=tmp_path / "state",
        account_id="SYN-PAPER-A",
        market_date=MD,
        decision_cutoff=CUTOFF,
    )
    assert outcome["ok"] is False
    assert "incomplete" in outcome["error"]
    evidence = _injection_input_evidence(outcome)
    assert evidence["unavailable_reason"]


def test_injection_blocked_reader_never_yields_envelope(tmp_path):
    fixture = build_h1_fixture(tmp_path)
    # corrupt the calendar member bytes so the sha no longer matches: a
    # shared hard dependency failure -> INPUT_BLOCKED, never an envelope
    cal = fixture["base"] / "cal.parquet"
    cal.write_bytes(b"torn")
    outcome = build_raw_history_injection(
        raw_history_root=fixture["root"],
        state_dir=tmp_path / "state",
        account_id="SYN-PAPER-A",
        market_date=MD,
        decision_cutoff=CUTOFF,
        base_package_root=fixture["base"],
    )
    assert outcome["ok"] is False
    assert outcome["reader_status"] == "INPUT_BLOCKED"
    assert "raw_history" not in outcome
    assert "INPUT_BLOCKED" in outcome["error"]
    assert outcome["coverage"]["day_block"] is not None


def test_run_daily_carries_injected_envelope(tmp_path):
    """run_daily receives the verbatim envelope: history carried, the
    declared/expected schema agree on the receipt, and the injection
    evidence digests ride the same receipt."""
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        NEXT_SESSION,
        CUTOFF as RT_CUTOFF,
        make_product,
        one_candidate,
    )
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    state = tmp_path / "state"
    envelope = {
        "schema_version": "p11.raw-history-input.v1",
        "market_date": RT_MD.isoformat(),
        "securities": [],
    }
    injection_evidence = {
        "kind": "p12.h1-raw-history-injection.v1",
        "reader_status": "READ",
        "read_at": "2026-11-20T22:31:00+08:00",
        "source_map_binding": {"raw_history_root": "/synthetic"},
        "envelope_sha256": "sha256:" + "1" * 64,
        "coverage_sha256": "sha256:" + "2" * 64,
        "purpose": "production_daily",
    }
    runner = SyntheticRuleRunner(candidates=(one_candidate(),))
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=RT_MD, next_session=NEXT_SESSION,
        account_id="SYN-PAPER-A",
        now=datetime(2026, 11, 20, 22, 31, tzinfo=TZ),
        decision_cutoff=RT_CUTOFF,
        holdings=(),
        raw_history=envelope,
        input_evidence=injection_evidence,
    )
    history_stage = next(s for s in receipt["stages"] if s["stage"] == "history")
    assert history_stage["result"] == "carried"
    assert receipt["history_input"]["declared_schema"] == "p11.raw-history-input.v1"
    assert receipt["history_input"]["expected_schema"] == "p11.raw-history-input.v1"
    assert receipt["input_evidence"]["envelope_sha256"] == "sha256:" + "1" * 64


def test_run_daily_missing_envelope_keeps_history_blocked(tmp_path):
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        NEXT_SESSION,
        CUTOFF as RT_CUTOFF,
        make_product,
        one_candidate,
    )
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    runner = SyntheticRuleRunner(candidates=(one_candidate(),))
    receipt = run_daily(
        state_dir=tmp_path / "state", job_root=prod, runner=runner,
        market_date=RT_MD, next_session=NEXT_SESSION,
        account_id="SYN-PAPER-A",
        now=datetime(2026, 11, 20, 22, 31, tzinfo=TZ),
        decision_cutoff=RT_CUTOFF,
        holdings=(),
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    assert receipt["input_block"]["missing_members"] == ["history_inputs"]
    assert "history_inputs_unavailable" in receipt


def test_envelope_market_date_mismatch_named_refusal(tmp_path):
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        NEXT_SESSION,
        CUTOFF as RT_CUTOFF,
        make_product,
        one_candidate,
    )
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    envelope = {
        "schema_version": "p11.raw-history-input.v1",
        "market_date": "2026-11-19",  # wrong T
        "securities": [],
    }
    runner = SyntheticRuleRunner(candidates=(one_candidate(),))
    receipt = run_daily(
        state_dir=tmp_path / "state", job_root=prod, runner=runner,
        market_date=RT_MD, next_session=NEXT_SESSION,
        account_id="SYN-PAPER-A",
        now=datetime(2026, 11, 20, 22, 31, tzinfo=TZ),
        decision_cutoff=RT_CUTOFF,
        holdings=(),
        raw_history=envelope,
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "does not match this run" in receipt["input_block"]["detail"]
    assert receipt["input_block"]["missing_members"] == ["history_inputs"]


# ---------------------------------------------------------------------------
# CLI and wrapper wiring (addendum-level integration evidence)
# ---------------------------------------------------------------------------


def test_cli_injection_carries_history(tmp_path):
    """The daily_job CLI --raw-history-root path: the run receipt carries
    history result=carried with the injection input_evidence digests."""
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        CUTOFF as RT_CUTOFF,
        make_product,
    )
    from quanthus.p12_daily.daily_job import main as cli_main
    from quanthus.p12_daily.package_store import DailyPackageStore

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    fixture = build_h1_fixture(tmp_path / "fx", market_date=RT_MD)
    state = tmp_path / "state"
    rc = cli_main([
        "--state-dir", str(state),
        "--job-root", str(prod),
        "--account", "SYN-PAPER-A",
        "--market-date", RT_MD.isoformat(),
        "--decision-cutoff", RT_CUTOFF.isoformat(),
        "--raw-history-root", str(fixture["root"]),
        "--raw-history-base-root", str(fixture["base"]),
    ])
    # The labelled synthetic runner is not the subject of this test: what is
    # proven is the injection seam itself.  The runner may still refuse the
    # real-envelope bars downstream (FAILED receipt, rc 1) - the history
    # stage and the injection evidence are asserted on the receipt either way.
    assert rc in (0, 1)
    runs = DailyPackageStore(state).runs()
    assert len(runs) == 1
    run = runs[0]
    history_stage = next(s for s in run["stages"] if s["stage"] == "history")
    assert history_stage["result"] == "carried"
    evidence = run["input_evidence"]
    assert evidence["kind"] == "p12.h1-raw-history-injection.v1"
    assert evidence["reader_status"] == "READ"
    assert evidence["envelope_sha256"].startswith("sha256:")
    assert evidence["coverage_sha256"].startswith("sha256:")
    assert evidence["source_map_binding"]["raw_history_root"] == str(fixture["root"])
    assert evidence["source_map_binding"]["base_members_sha256"].startswith("sha256:")


def test_cli_injection_missing_root_input_blocked(tmp_path):
    """A configured but invalid raw-history root never becomes an envelope:
    the run blocks with history_inputs_unavailable semantics and the
    receipt carries the honest unavailable reason."""
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        CUTOFF as RT_CUTOFF,
        make_product,
    )
    from quanthus.p12_daily.daily_job import main as cli_main
    from quanthus.p12_daily.package_store import DailyPackageStore

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    empty = tmp_path / "empty-h1"
    empty.mkdir()
    state = tmp_path / "state"
    rc = cli_main([
        "--state-dir", str(state),
        "--job-root", str(prod),
        "--account", "SYN-PAPER-A",
        "--market-date", RT_MD.isoformat(),
        "--decision-cutoff", RT_CUTOFF.isoformat(),
        "--raw-history-root", str(empty),
    ])
    assert rc == 0
    runs = DailyPackageStore(state).runs()
    assert len(runs) == 1
    run = runs[0]
    assert run["status"] == "INPUT_BLOCKED"
    assert run["input_block"]["missing_members"] == ["history_inputs"]
    assert "history_inputs_unavailable" in run
    evidence = run["input_evidence"]
    assert evidence["unavailable_reason"]
    assert evidence["reader_status"] is None


def test_wrapper_missing_raw_history_root_input_blocked(tmp_path):
    """ops/bin/p12-daily-run: a set-but-invalid QUANTHUS_P12_RAW_HISTORY_ROOT
    is an input fault recorded through the shared writer - never a day run
    on a silently absent injection."""
    import os
    import subprocess
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        make_product,
    )
    from quanthus.p12_daily.package_store import DailyPackageStore

    job = tmp_path / "job"
    job.mkdir()
    make_product(job, RT_MD.isoformat())
    state = tmp_path / "state"
    missing_root = tmp_path / "no-such-h1-root"
    repo = Path(__file__).resolve().parents[2]
    env = {
        **os.environ,
        "QUANTHUS_P12_DAILY_JOB_ROOT": str(job),
        "QUANTHUS_P12_DAILY_STATE_DIR": str(state),
        "QUANTHUS_P12_DECISION_CUTOFF": "22:30:00+08:00",
        "P12_VENV_PYTHON": os.sys.executable,
        "QUANTHUS_P12_RAW_HISTORY_ROOT": str(missing_root),
        "PYTHONPATH": "src",
    }
    env.pop("P12_MARKET_DATE", None)
    result = subprocess.run(
        ["bash", str(repo / "ops/bin/p12-daily-run")],
        env=env, text=True, capture_output=True, timeout=300, cwd=str(repo),
    )
    assert result.returncode != 0
    runs = DailyPackageStore(state).runs()
    assert len(runs) == 1
    run = runs[0]
    assert run["status"] == "INPUT_BLOCKED"
    assert run["input_block"]["missing_members"] == ["raw_history_root"]


def test_wrapper_raw_history_injection_success(tmp_path):
    """End-to-end wrapper: QUANTHUS_P12_RAW_HISTORY_ROOT -> CLI injection ->
    run receipt carries history result=carried plus the SourceMap binding
    summary in input_evidence."""
    import os
    import subprocess
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        make_product,
    )
    from quanthus.p12_daily.package_store import DailyPackageStore

    job = tmp_path / "job"
    job.mkdir()
    make_product(job, RT_MD.isoformat())
    fixture = build_h1_fixture(tmp_path / "fx", market_date=RT_MD)
    state = tmp_path / "state"
    repo = Path(__file__).resolve().parents[2]
    env = {
        **os.environ,
        "QUANTHUS_P12_DAILY_JOB_ROOT": str(job),
        "QUANTHUS_P12_DAILY_STATE_DIR": str(state),
        "QUANTHUS_P12_DECISION_CUTOFF": "22:30:00+08:00",
        "P12_VENV_PYTHON": os.sys.executable,
        "QUANTHUS_P12_RAW_HISTORY_ROOT": str(fixture["root"]),
        "QUANTHUS_P12_RAW_HISTORY_BASE_ROOT": str(fixture["base"]),
        "PYTHONPATH": "src",
    }
    env.pop("P12_MARKET_DATE", None)
    result = subprocess.run(
        ["bash", str(repo / "ops/bin/p12-daily-run")],
        env=env, text=True, capture_output=True, timeout=300, cwd=str(repo),
    )
    assert result.returncode == 0, result.stderr
    runs = DailyPackageStore(state).runs()
    assert len(runs) == 1
    run = runs[0]
    history_stage = next(s for s in run["stages"] if s["stage"] == "history")
    assert history_stage["result"] == "carried"
    evidence = run.get("input_evidence") or {}
    assert evidence.get("kind") == "p12.h1-raw-history-injection.v1"
    assert evidence.get("reader_status") == "READ"
    assert evidence.get("envelope_sha256", "").startswith("sha256:")
    assert evidence.get("source_map_binding", {}).get("raw_history_root") == str(fixture["root"])
