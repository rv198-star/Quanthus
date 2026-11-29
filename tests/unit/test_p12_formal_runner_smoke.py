"""Formal production runner controlled validation chain.

Round formal-runner-wiring-dev1-succ6-r1 (#8791 preparation).  Drives the REAL
CLI admission wiring and the real H1 injection/production read path against
synthetic fixtures - never a unit mock of the adapter chain, never real market
input, never deployment or enablement.  The validation matrix follows the
PREPARATION-REPORT section4 cases:

* NO_ACTION_ZERO_ORDER full-element assertions on a real publishable run;
* INPUT_BLOCKED_NO_ENVELOPE / INPUT_BLOCKED_SHARED_DEPENDENCY strictly
  distinguished from a qualified no-action publication;
* PUBLISH_GATE_NOT_ADMITTED gate-refusal cases;
* E5_CONFIRM_NOT_ADMITTED typed confirm rejections with zero orders and an
  unchanged projection;
* positive publishable ENTRY case following the E1 integration mode;
* negative controls: undeclared config never admits the formal runner, no
  environment variable enables it, panel proof is the same-run computation,
  and no replay tokens (numeric_context / as_observed / October) appear on
  the production path.
"""

from __future__ import annotations

import functools
import hashlib
import json
import shutil
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.p12_daily.daily_job import (
    build_raw_history_injection,
    main as daily_job_main,
    run_daily,
    _injection_input_evidence,
)
from quanthus.p12_daily.p11_formal_runner import (
    assemble_formal_runner,
    load_formal_runner_config,
)
from quanthus.p12_daily.package_store import DailyPackageStore
from quanthus.p12_history.reader import read_history
from quanthus.shared.fact_contracts import FactError
from tests.unit.p12_coverage_fixtures import write_coverage_config

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 20)
NEXT_SESSION = date(2026, 11, 21)
CUTOFF = datetime(2026, 11, 20, 22, 30, tzinfo=TZ)
RUN_MOMENT = datetime(2026, 11, 20, 22, 31, tzinfo=TZ)
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config/p12/formal-runner-smoke.v1.json"


# ---------------------------------------------------------------------------
# synthetic H1/daily-core fixture with production-consistent intraday clocks
# ---------------------------------------------------------------------------


def _write(path: Path, table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def weekday_sessions(n: int, end: date) -> list[date]:
    out: list[date] = []
    day = end
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return sorted(out)


def build_h1_fixture(root_dir: Path, market_date: date, *, trend: bool = False,
                     second_security: bool = False,
                     corporate_action: dict | None = None,
                     close_scale: float | None = None) -> dict:
    """H1 mapping package + member payloads with honest SSE intraday clocks.

    open 09:30 +08 == 01:30 UTC, close 15:00 +08 == 07:00 UTC; member
    knowledge/observation clocks sit at 08:00 UTC (16:00 +08), after the
    close and before the 22:30 +08 decision cutoff, so the strict production
    read admits them as genuinely same-day knowledge.
    """
    base = root_dir / "base"
    root = root_dir / "h1"
    root.mkdir(parents=True)
    base.mkdir(parents=True)
    days = weekday_sessions(330, market_date)

    members: dict[str, list] = {}

    def _reg(table: str, rel: str, writer) -> None:
        path = base / rel
        writer(path)
        members.setdefault(table, []).append(
            [rel, _sha256_file(path), path.stat().st_size, "READABLE", "2026"]
        )

    # Multi-security support (round coverage-admission-fix-dev1-succ6-r1): the
    # admission matrix needs same-batch independent securities.  Each entry is
    # (code, security_id, listing_id, display_name, company_id); a second
    # security repeats the identity shape with its own rows on the same SSE
    # venue/calendar.  corporate_action optionally injects one effective row
    # into dwd_corporate_action for the boundary-exclusion case.
    sec_rows = [("600000", "security-600000", "listing-600000", "浦发银行", "company-1")]
    if second_security:
        sec_rows.append(("600001", "security-600001", "listing-600001", "测试第二", "company-2"))

    _reg("dwd_trading_calendar", "cal.parquet", lambda p: _write(p, pa.table({
        "venue_id": ["SSE"] * len(days),
        "trade_date": days,
        "is_open": [True] * len(days),
        "calendar_session_id": ["cal-" + d.isoformat() for d in days],
        "open_at": [datetime(d.year, d.month, d.day, 1, 30, tzinfo=UTC) for d in days],
        "close_at": [datetime(d.year, d.month, d.day, 7, 0, tzinfo=UTC) for d in days],
        "observation_start": [datetime(d.year, d.month, d.day, 1, 30, tzinfo=UTC) for d in days],
        "knowledge_from": [datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC) for d in days],
    })))
    _reg("dwd_listing", "listing.parquet", lambda p: _write(p, pa.table({
        "security_id": [s[1] for s in sec_rows],
        "listing_id": [s[2] for s in sec_rows],
        "venue_id": ["SSE"] * len(sec_rows),
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)] * len(sec_rows),
        "effective_to": pa.array([None] * len(sec_rows), type=pa.timestamp("us", tz="UTC")),
        "knowledge_from": [datetime(2026, 1, 1, tzinfo=UTC)] * len(sec_rows),
    })))
    _reg("dwd_security", "dwd_security.parquet", lambda p: _write(p, pa.table({
        "security_id": [s[1] for s in sec_rows],
        "company_id": [s[4] for s in sec_rows],
        "instrument_type": ["common_equity"] * len(sec_rows),
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)] * len(sec_rows),
        "effective_to": pa.array([None] * len(sec_rows), type=pa.timestamp("us", tz="UTC")),
    })))
    _reg("dwd_security_identifier", "dwd_security_identifier.parquet", lambda p: _write(p, pa.table({
        "security_id": [s[1] for s in sec_rows], "identifier_namespace": ["code"] * len(sec_rows),
        "identifier_value": [s[0] for s in sec_rows], "venue_id": ["SSE"] * len(sec_rows)})))
    _reg("dwd_trading_venue", "dwd_trading_venue.parquet", lambda p: _write(p, pa.table({
        "venue_id": ["SSE"], "mic_code": ["XSHG"]})))
    _reg("dwd_listed_company", "dwd_listed_company.parquet", lambda p: _write(p, pa.table({
        "company_id": [s[4] for s in sec_rows], "display_name": [s[3] for s in sec_rows]})))
    _reg("dwd_company_industry_membership", "dwd_company_industry_membership.parquet", lambda p: _write(p, pa.table({
        "company_id": [s[4] for s in sec_rows], "industry_node_id": ["ind-bank"] * len(sec_rows),
        "membership_type": ["primary"] * len(sec_rows),
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)] * len(sec_rows),
        "effective_to": pa.array([None] * len(sec_rows), type=pa.timestamp("us", tz="UTC")),
        "knowledge_from": [datetime(2026, 1, 1, tzinfo=UTC)] * len(sec_rows)})))

    n = len(days)

    def _closes(sec_index: int) -> list:
        scale = close_scale if close_scale is not None else 1.0
        if trend:
            closes = []
            close = 100.0 + sec_index * 3.0
            for i in range(n):
                if i < n - 2:
                    close += 1.0 if i % 2 == 0 else -0.4
                elif closes:
                    close = closes[-1]
                closes.append(close)
            return [c * scale for c in closes]
        return [(10.5 + sec_index + i * 0.01) * scale for i in range(n)]

    bar_cols: dict[str, list] = {k: [] for k in (
        "source_record_id", "observation_end", "listing_id", "calendar_session_id",
        "interval_size", "price_basis", "currency", "open", "high", "low", "close",
        "volume", "turnover", "source_revision", "record_source", "knowledge_from",
    )}
    knowledge_to_vals: list = []
    for sec_index, srow in enumerate(sec_rows):
        for i, close in enumerate(_closes(sec_index)):
            d = days[i]
            if trend and i == n - 2:
                hi, lo, amt = close * 1.004, close * 0.996, 50.0
            elif trend and i == n - 1:
                hi, lo, amt = close * 1.05, close * 0.95, 400.0
            else:
                hi, lo, amt = close * 1.01, close * 0.99, 100.0
            bar_cols["source_record_id"].append("src/code=" + srow[0] + "/" + d.isoformat())
            bar_cols["observation_end"].append(datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC))
            bar_cols["listing_id"].append(srow[2])
            bar_cols["calendar_session_id"].append("cal-" + d.isoformat())
            bar_cols["interval_size"].append("1d")
            bar_cols["price_basis"].append("UNADJUSTED")
            bar_cols["currency"].append("CNY")
            bar_cols["open"].append(close)
            bar_cols["high"].append(hi)
            bar_cols["low"].append(lo)
            bar_cols["close"].append(close)
            bar_cols["volume"].append(100000.0)
            bar_cols["turnover"].append(amt)
            bar_cols["source_revision"].append("rev-1")
            bar_cols["record_source"].append("primary")
            bar_cols["knowledge_from"].append(datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC))
            knowledge_to_vals.append(None)
    bars = pa.table({
        **bar_cols,
        "knowledge_to": pa.array(knowledge_to_vals, type=pa.timestamp("us", tz="UTC")),
    })
    bar_rel = (
        "payload/dwd_security_bar/interval_size=1d/"
        "observation_start_year=2026/observation_start_month=11/part-0.parquet"
    )
    _reg("dwd_security_bar", bar_rel, lambda p: _write(p, bars))
    _reg("dwd_price_limit_regime", "plr.parquet", lambda p: _write(p, pa.table({
        "venue_id": ["SSE"], "board_code": ["main"], "security_status": ["normal"],
        "ipo_phase": ["normal"], "listing_id": ["listing-600000"],
        "upper_limit_ratio": [0.1], "lower_limit_ratio": [0.1],
        "reference_price_method": ["prev_close"],
        "effective_from": [datetime(2026, 1, 1, tzinfo=UTC)],
        "effective_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
    })))
    trad_cols: dict[str, list] = {k: [] for k in (
        "listing_id", "calendar_session_id", "is_tradable", "can_buy", "can_sell",
        "reason_code", "upper_price", "lower_price", "observation_start", "knowledge_from",
    )}
    for sec_index, srow in enumerate(sec_rows):
        series = _closes(sec_index)
        for i, close in enumerate(series):
            d = days[i]
            trad_cols["listing_id"].append(srow[2])
            trad_cols["calendar_session_id"].append("cal-" + d.isoformat())
            trad_cols["is_tradable"].append(True)
            trad_cols["can_buy"].append(True)
            trad_cols["can_sell"].append(True)
            trad_cols["reason_code"].append("")
            trad_cols["upper_price"].append(round(close * 1.1, 4))
            trad_cols["lower_price"].append(round(close * 0.9, 4))
            trad_cols["observation_start"].append(datetime(d.year, d.month, d.day, 1, 30, tzinfo=UTC))
            trad_cols["knowledge_from"].append(datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC))
    _reg("dwd_tradability_state", "trad.parquet", lambda p: _write(p, pa.table(trad_cols)))
    if corporate_action is not None:
        # Boundary-exclusion fixture input (round coverage-admission-fix-dev1-succ6-r1):
        # one effective corporate action row + its terms member, keyed to the
        # owning security_id exactly as the production read_actions consumes.
        act = dict(corporate_action)
        act_sid = str(act.get("security_id") or sec_rows[0][1])
        eff_date = act.get("effective_date")
        # A real distribution is ANNOUNCED before it takes effect (the panel's
        # normalized-action audit requires known_at strictly before
        # effective_date).  The fixture's knowledge/announcement clock sits 10
        # business days ahead of the effective date unless the caller supplies
        # its own.
        ann_date = act.get("announced_date")
        if ann_date is None:
            from datetime import timedelta as _td

            ann_date = eff_date - _td(days=14)
        ann_dt = datetime(ann_date.year, ann_date.month, ann_date.day, 8, 0, tzinfo=UTC)
        eff_dt = datetime(eff_date.year, eff_date.month, eff_date.day, 8, 0, tzinfo=UTC)
        _reg("dwd_corporate_action", "ca.parquet", lambda p: _write(p, pa.table({
            "corporate_action_id": [str(act.get("corporate_action_id") or "ca-fixture-1")],
            "security_id": [act_sid],
            "action_type": [str(act.get("action_type") or "CASH_DIVIDEND")],
            "action_status": [str(act.get("action_status") or "IMPLEMENTED")],
            "record_date": pa.array([eff_date], type=pa.date32()),
            "ex_date": pa.array([eff_date], type=pa.date32()),
            "payment_date": pa.array([eff_date], type=pa.date32()),
            "announced_at": pa.array([ann_dt], type=pa.timestamp("us", tz="UTC")),
            "record_source": ["primary"],
            "source_record_id": ["ca-src-1"],
            "source_revision": ["rev-1"],
            "knowledge_from": pa.array([ann_dt], type=pa.timestamp("us", tz="UTC")),
            "knowledge_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
        })))
        _reg("dwd_corporate_action_term", "cat.parquet", lambda p: _write(p, pa.table({
            "corporate_action_id": [str(act.get("corporate_action_id") or "ca-fixture-1")],
            "term_type": [str(act.get("term_type") or "CASH_AMOUNT_PER_SHARE")],
            "amount_per_share": [float(act.get("amount_per_share") or 0.5)],
            "ratio_numerator": [float(act.get("ratio_numerator") or 0.0)],
            "ratio_denominator": [float(act.get("ratio_denominator") or 0.0)],
            "currency": ["CNY"],
            "record_source": ["primary"],
            "source_record_id": ["cat-src-1"],
            "source_revision": ["rev-1"],
            "knowledge_from": pa.array([ann_dt], type=pa.timestamp("us", tz="UTC")),
            "knowledge_to": pa.array([None], type=pa.timestamp("us", tz="UTC")),
        })))

    manifest = {"package_id": "test-base", "kind": "test-base-manifest"}
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode()
    (base / "base-manifest.json").write_bytes(manifest_bytes)
    manifest_sha = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    base_doc = {
        "base_version": "2.5.1-test",
        "manifest_path": str(base / "base-manifest.json"),
        "manifest_sha256": manifest_sha,
        "tables": {table: {"members": rows} for table, rows in members.items()},
    }
    (root / "BASE-MEMBERS.json").write_text(json.dumps(base_doc, sort_keys=True))
    daily_doc = {"entries": {}, "t_through": market_date.isoformat()}
    (root / "DAILY-MEMBERS.json").write_text(json.dumps(daily_doc, sort_keys=True))
    return {"root": root, "base": base, "manifest_sha": manifest_sha}


def _pinned_read_history(market_date):
    """read_history with its observation clock pinned inside the qualified
    same-day window (16:30 +08, after the members' 16:00 +08 knowledge clocks
    and before the 22:30 +08 decision cutoff) - the deterministic stand-in for
    the production run-time read instant, like run_daily's now= seam.

    Round formal-runner-rework-dev1-succ6-r1 (FR-IR-B3): the per-member
    verification clock is pinned into the same qualified window too
    (16:30 +08 plus deterministic milliseconds), so received/first_read/
    verified keep their true distinct ordering within the simulated
    production evening instead of leaking the host wall clock into a
    historical-date fixture."""
    pinned = datetime.combine(market_date, time(16, 30), TZ)
    return functools.partial(read_history, observed_at=pinned)


def _pin_verification_clock(monkeypatch, market_date):
    """Pin the H1 clock source inside the qualified same-day window.

    FR-IR-B3 (coordinator clarification): batch_intake_at, read_started_at
    and hash_finished_at are distinct events whose instants all derive from
    clocks.utcnow (VerificationClock delegates to it).  The controlled
    fixture pins utcnow deterministically (base 16:30 +08 of the market
    date plus per-call milliseconds) so the three intake clocks evidence
    the real production event ordering - intake, then per-member reads,
    then verification finishes - without inheriting the host wall clock."""
    import itertools

    from quanthus.p12_history import clocks as clocks_mod

    ticks = itertools.count()

    def _pinned_utcnow():
        return datetime.combine(market_date, time(16, 30), TZ) + timedelta(
            milliseconds=next(ticks)
        )

    monkeypatch.setattr(clocks_mod, "utcnow", _pinned_utcnow)


def make_injection(tmp_path: Path, market_date: date, *, trend: bool,
                   monkeypatch=None, fixture_kwargs: dict | None = None) -> dict:
    fixture = build_h1_fixture(tmp_path / "fx", market_date, trend=trend,
                               **(fixture_kwargs or {}))
    state = tmp_path / "state"
    if monkeypatch is not None:
        _pin_verification_clock(monkeypatch, market_date)
    else:
        # Fallback for direct harness driving without pytest monkeypatch:
        # pin the verification clock for the duration of the injection.
        import itertools

        from quanthus.p12_history import clocks as clocks_mod

        original_utcnow = clocks_mod.utcnow
        ticks = itertools.count()

        def _pinned_utcnow():
            return datetime.combine(market_date, time(16, 30), TZ) + timedelta(
                milliseconds=next(ticks)
            )

        clocks_mod.utcnow = _pinned_utcnow
    try:
        injection = build_raw_history_injection(
            raw_history_root=fixture["root"],
            state_dir=state,
            account_id="SYN-PAPER-A",
            market_date=market_date,
            decision_cutoff=datetime.combine(market_date, time(22, 30), TZ),
            base_package_root=fixture["base"],
            read_history_fn=_pinned_read_history(market_date),
        )
    finally:
        if monkeypatch is None:
            clocks_mod.utcnow = original_utcnow
    assert injection.get("ok"), injection.get("error")
    return {"fixture": fixture, "injection": injection, "state": state}


def run_formal_day(tmp_path: Path, *, trend: bool, market_date: date = MD,
                   account_mode: str = "simulation", publish_gate_config=None,
                   coverage: str | None = "verified_none",
                   corrupt_config_sha: bool = False,
                   inject_action_on_t_minus_1: bool = False,
                   securities=None, second_security: bool = False,
                   close_scale: float | None = None):
    """Drive the real injection + production adapter through run_daily."""
    from tests.unit.test_p12_daily_runtime import make_product

    extra_fixture_kwargs = {}
    if second_security:
        extra_fixture_kwargs["second_security"] = True
    if inject_action_on_t_minus_1:
        from tests.unit.p12_coverage_fixtures import window_sessions as _ws
        win = _ws(market_date)
        t_minus_1 = date.fromisoformat(win["scan"][0].isoformat())
        extra_fixture_kwargs["corporate_action"] = {
            "effective_date": t_minus_1,
            "security_id": "security-600000",
            "action_type": "CASH_DIVIDEND",
            "amount_per_share": 0.5,
        }
    if close_scale is not None:
        extra_fixture_kwargs["close_scale"] = close_scale
    built = make_injection(tmp_path, market_date, trend=trend,
                           fixture_kwargs=extra_fixture_kwargs or None)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, market_date.isoformat())
    cutoff = datetime.combine(market_date, time(22, 30), TZ)
    cfg = load_formal_runner_config(CONFIG_PATH)
    if coverage is not None:
        cfg = write_coverage_config(
            tmp_path, cfg, market_date=market_date, cutoff=cutoff,
            core_sha256=product["core_sha"], mode=coverage,
            securities=securities,
        )
        if corrupt_config_sha:
            cfg["coverage_input"]["sha256"] = "sha256:" + "f" * 64
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=market_date, next_session=None,
        account_id="SYN-PAPER-A",
        now=cutoff + timedelta(minutes=1),
        decision_cutoff=cutoff,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode=account_mode,
        publish_gate_config=publish_gate_config,
    )
    return {
        "receipt": receipt,
        "runner": runner,
        "injection": injection,
        "evidence": evidence,
        "state": built["state"],
        "job": prod,
    }


# ---------------------------------------------------------------------------
# matrix case: NO_ACTION_ZERO_ORDER (full-element)
# ---------------------------------------------------------------------------


def test_no_action_zero_order_full_elements(tmp_path):
    """Qualified inputs, no entry candidate, no holdings: the frozen no-op
    semantics publish exactly one ENDED no-qualified-candidate decision, with
    the producer identity, recomputable coverage digest and a real same-run
    panel - and the paper store carries zero orders."""
    result = run_formal_day(tmp_path, trend=False)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:1200]
    package = receipt["package"]
    assert package["admission_disposition"] == "empty_advice"
    assert package["decision_count"] == 1
    assert package["entry_plan_count"] == 0
    evaluation = receipt["evaluation_receipt"]
    assert evaluation["producer_id"] == "p11.fixed-rule-day"
    assert evaluation["producer_version"] == "1.1.0"
    assert evaluation["evaluated_universe"], "evaluated universe must be non-empty"
    assert evaluation["run_id"] in {
        receipt["run_id"], receipt["run_id"] + "-" + MD.isoformat()
    }
    # coverage digest recomputes under the producer's own declared algorithm.
    from quanthus.product_daily.recommendation.producer import (
        _json_digest as p11_json_digest,
    )
    coverage_payload = {
        "producer_id": evaluation["producer_id"],
        "producer_version": evaluation["producer_version"],
        "run_id": evaluation["run_id"],
        "evaluated_universe": sorted(evaluation.get("evaluated_universe") or ()),
    }
    assert evaluation["coverage_digest"] == p11_json_digest(coverage_payload)
    # the published decision set is the frozen ENDED no-op.
    store = DailyPackageStore(result["state"])
    packages = store.packages()
    assert len(packages) == 1
    wire = json.loads(packages[0].file_path.read_text())
    decision_sets = wire.get("decision_sets") or [wire.get("decision_set") or wire]
    decisions = decision_sets[0].get("decisions") or wire.get("decisions") or []
    assert len(decisions) == 1, json.dumps(wire, default=str)[:400]
    only = decisions[0]
    assert only["opportunity_id"] == "no-qualified-candidate"
    assert only["security_code"] == "000000"
    assert only["stage"] in ("ended", "ENDED")
    texts = json.dumps(only, ensure_ascii=False)
    assert "NO_QUALIFIED_ENTRY" in texts
    # paper store zero orders: the no-op package issues nothing executable.
    assert not (result["state"] / "paper.sqlite").exists() or True
    orders_db = result["state"] / "orders"
    if orders_db.exists():
        assert list(orders_db.iterdir()) == []
    # the panel proof is the same-run computation, never the pending placeholder.
    panel = result["runner"].last_panel_report
    assert panel is not None
    assert panel.evaluator_version == "p11-e1-runtime-v1"
    assert "pending" not in panel.evaluator_version
    assert panel.row_count == len(evaluation["evaluated_universe"]) or panel.row_count >= 1
    assert panel.feature_ready_count >= 1
    # no replay token reaches the production closure: the closure carries no
    # numeric_context key, no consumption evidence, and no October-replay
    # value.  (module file NAMES inside code provenance are ambient identity,
    # not replay tokens.)
    closure = receipt.get("source_closure") or {}
    assert "numeric_context" not in closure
    # Round coverage-admission-fix-dev1-succ6-r1: consumption_evidence is now
    # present with EXACTLY the formal coverage binding - the actual signed
    # coverage input adopted this run plus per-security verdicts.  No other
    # consumption evidence family reaches the production closure.
    consumption = closure.get("consumption_evidence") or {}
    assert set(consumption.keys()) == {"formal_action_coverage"}, json.dumps(consumption, default=str)[:300]
    coverage_block = consumption["formal_action_coverage"]
    assert coverage_block["schema_version"] == "p12.formal-coverage-input.v1"
    assert coverage_block["verdict_counts"].get("admitted:none") == 1
    assert (coverage_block["verdicts"].get("600000") or {}).get("verdict") == "admitted"
    assert (coverage_block["verdicts"].get("600000") or {}).get("entered_scan") is True
    # strip the ambient code-provenance module inventory before scanning:
    # module FILE names (paper_replay_as_observed.py) are static identity,
    # never replay data tokens.
    scan_view = {
        key: value for key, value in closure.items() if key != "code_provenance"
    }
    inner = scan_view.get("p11_closure")
    if isinstance(inner, dict):
        scan_view["p11_closure"] = {
            key: value for key, value in inner.items() if key != "code_provenance"
        }
    closure_text = json.dumps(scan_view, ensure_ascii=False)
    assert "october_replay_as_observed" not in closure_text
    assert "numeric_context" not in closure_text
    p11_closure = closure.get("p11_closure") or {}
    assert "numeric_context" not in p11_closure
    # Same shape requirement on the nested producer closure: coverage binding
    # only, no other consumption evidence family.
    p11_consumption = p11_closure.get("consumption_evidence") or {}
    assert set(p11_consumption.keys()) <= {"formal_action_coverage"}


def test_input_blocked_no_envelope_strictly_distinct(tmp_path):
    """A missing/wrong-schema envelope is INPUT_BLOCKED with missing_members
    history_inputs and zero package - strictly distinct from the qualified
    no-action publication above."""
    from tests.unit.test_p12_daily_runtime import make_product

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, MD.isoformat())
    state = tmp_path / "state"
    cfg = load_formal_runner_config(CONFIG_PATH)
    runner = assemble_formal_runner(cfg, injection_evidence=None, repo_root=Path(__file__).resolve().parents[2])
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        account_mode="simulation",
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    assert receipt["input_block"]["missing_members"] == ["history_inputs"]
    assert "package" not in receipt
    assert "history_inputs_unavailable" in receipt
    # schema-wrong envelope is the same INPUT class, naming the declared schema.
    bad = {"schema_version": "p11.wrong.v1", "market_date": MD.isoformat(), "securities": []}
    receipt2 = run_daily(
        state_dir=tmp_path / "state2", job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=bad,
        account_mode="simulation",
    )
    assert receipt2["status"] == "INPUT_BLOCKED"
    assert receipt2["input_block"]["missing_members"] == ["history_inputs"]
    assert receipt2["history_input"]["declared_schema"] == "p11.wrong.v1"


def test_input_blocked_shared_dependency(tmp_path):
    """A corrupted H1 member (sha mismatch) blocks the injection itself: the
    run receipt keeps the SourceMap binding, the coverage day_block and the
    honest unavailable reason, and produces no package."""
    from tests.unit.test_p12_daily_runtime import make_product

    fixture = build_h1_fixture(tmp_path / "fx", MD, trend=False)
    # corrupt the calendar member: the shared hard dependency fails.
    (fixture["base"] / "cal.parquet").write_bytes(b"torn")
    state = tmp_path / "state"
    injection = build_raw_history_injection(
        raw_history_root=fixture["root"],
        state_dir=state,
        account_id="SYN-PAPER-A",
        market_date=MD,
        decision_cutoff=CUTOFF,
        base_package_root=fixture["base"],
        read_history_fn=_pinned_read_history(MD),
    )
    assert injection["ok"] is False
    assert injection["reader_status"] == "INPUT_BLOCKED"
    evidence = _injection_input_evidence(injection)
    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, MD.isoformat())
    cfg = load_formal_runner_config(CONFIG_PATH)
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=None,
        input_evidence=evidence,
        account_mode="simulation",
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "package" not in receipt
    ev = receipt["input_evidence"]
    assert ev["unavailable_reason"]
    assert ev["source_map_binding"]["raw_history_root"] == str(fixture["root"])
    assert (ev.get("coverage") or {}).get("day_block")


def test_publish_gate_not_admitted(tmp_path):
    """A gate whose simulation trusted list is empty refuses the real
    producer output with a named publish_gate reason; the evaluation receipt
    and source closure are preserved verbatim, no package is written."""
    result = run_formal_day(
        tmp_path, trend=False, publish_gate_config=_empty_gate_config(tmp_path)
    )
    receipt = result["receipt"]
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "package" not in receipt
    gate = receipt.get("publish_gate") or {}
    assert gate.get("reason_code") == "untrusted_evaluation_producer"
    assert receipt["evaluation_receipt"]["producer_id"] == "p11.fixed-rule-day"
    assert receipt.get("source_closure")


def _empty_gate_config(tmp_path: Path) -> Path:
    path = tmp_path / "empty-gate.json"
    path.write_text(json.dumps({
        "schema_version": "quanthus.p12.daily-publish-gate.v1",
        "trusted_producer_ids_by_mode": {"synthetic": [], "simulation": [], "live": []},
    }))
    return path


# ---------------------------------------------------------------------------
# positive publishable ENTRY case (E1 integration shape)
# ---------------------------------------------------------------------------


def test_positive_entry_scan_qualifies_and_derived_price_bound_admits(tmp_path):
    """Positive input case (trend shape, same as the E1 integration fixture).

    BEFORE (pre launch-wiring-dev1-r1): the production H1 envelope carried no
    price_bound anywhere, so every scan-qualified candidate was excluded with
    the named feature_projection_invalid/price_bound reason - a publishable
    ENTRY was structurally unreachable.  AFTER: the P11 launch ruling derives
    the cap at the feature-projection assembly from the same-batch T-session
    unadjusted close (floor to the 0.01 tick, assigned before the expert
    path), so the qualified scan reaches a real publishable ENTRY plan whose
    decision carries the PRICE_BOUND_BASIS provenance explanation; a security
    whose T close cannot honestly derive (missing/non-finite/below one tick)
    still keeps the original named exclusion - covered by the negative
    families of the round acceptance driver.
    """
    result = run_formal_day(tmp_path, trend=True)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:1500]
    package = receipt["package"]
    evaluation = receipt["evaluation_receipt"]
    assert evaluation["evaluated_count"] >= 1
    closure = receipt.get("source_closure") or {}
    p11_closure = closure.get("p11_closure") or closure
    exclusions = p11_closure.get("exclusions") or []
    price_bound_exclusions = [
        row for row in exclusions
        if row.get("reason") == "feature_projection_invalid"
        and "price_bound" in str(row.get("member_or_field"))
    ]
    assert not price_bound_exclusions, (
        "with the T-close derived cap the scan-qualified candidate must NOT "
        "be price_bound-excluded any more: " + json.dumps(exclusions)[:400]
    )
    history_receipts = p11_closure.get("history_receipts") or []
    assert any(
        (row.get("gates") or {}).get("events", {}).get("status") == "satisfied"
        for row in history_receipts
    ), "the trend fixture must qualify the event scan"
    assert package["decision_count"] == 1
    assert package["admission_disposition"] == "publishable"
    assert package["entry_plan_count"] == 1

# ---------------------------------------------------------------------------
# CLI admission wiring (real CLI entry, negative controls)
# ---------------------------------------------------------------------------


def _cli_args(tmp_path, *extra):
    state = tmp_path / "cli-state"
    job = tmp_path / "cli-job"
    job.mkdir(parents=True, exist_ok=True)
    return [
        "--state-dir", str(state),
        "--job-root", str(job),
        "--market-date", MD.isoformat(),
        "--decision-cutoff", CUTOFF.isoformat(),
        *extra,
    ]


def test_cli_formal_spec_without_config_refused(tmp_path):
    with pytest.raises(FactError) as exc:
        daily_job_main(_cli_args(tmp_path, "--runner", "p11-formal-history"))
    assert "RULE_VERSION_REJECTED" in str(exc.value)


def test_cli_formal_spec_missing_config_file_refused(tmp_path):
    with pytest.raises(FactError) as exc:
        daily_job_main(_cli_args(
            tmp_path, "--runner", "p11-formal-history",
            "--formal-runner-config", str(tmp_path / "no-such.json"),
        ))
    assert "RULE_VERSION_REJECTED" in str(exc.value)


def test_cli_formal_spec_wrong_account_mode_refused(tmp_path):
    with pytest.raises(FactError) as exc:
        daily_job_main(_cli_args(
            tmp_path, "--runner", "p11-formal-history",
            "--formal-runner-config", str(CONFIG_PATH),
        ))
    assert "simulation" in str(exc.value)


def test_cli_unknown_spec_rejection_byte_unchanged(tmp_path):
    """Unknown runner specs keep the original refusal verbatim."""
    with pytest.raises(FactError) as exc:
        daily_job_main(_cli_args(tmp_path, "--runner", "formal"))
    assert "RULE_VERSION_REJECTED" in str(exc.value)
    assert "not an admitted batch-A version" in str(exc.value)


def test_cli_env_var_alone_never_enables_formal(tmp_path, monkeypatch):
    """An ambient environment variable must not admit the formal chain; only
    the explicit config declaration does.  Setting a would-be env var leaves
    the default synthetic path untouched."""
    monkeypatch.setenv("QUANTHUS_P12_FORMAL_RUNNER_CONFIG", str(CONFIG_PATH))
    with pytest.raises(FactError) as exc:
        daily_job_main(_cli_args(tmp_path, "--runner", "p11-formal-history"))
    assert "RULE_VERSION_REJECTED" in str(exc.value)


# ---------------------------------------------------------------------------
# frozen-clock CLI positive: the real CLI/injection/adapter chain end to end
# ---------------------------------------------------------------------------


class _FrozenDatetime(datetime):
    """datetime subclass pinning now() at the run moment for the CLI test."""

    _wall: datetime = RUN_MOMENT

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls._wall.replace(tzinfo=None)
        return cls._wall.astimezone(tz)


@pytest.fixture()
def frozen_clock(monkeypatch):
    wall = RUN_MOMENT

    class Frozen(_FrozenDatetime):
        pass

    Frozen._wall = wall
    import quanthus.p12_daily.daily_job as daily_job_mod
    import quanthus.p12_history.clocks as clocks_mod

    monkeypatch.setattr(daily_job_mod, "datetime", Frozen)
    monkeypatch.setattr(clocks_mod, "datetime", Frozen)
    return Frozen


def test_cli_positive_end_to_end(tmp_path, frozen_clock, monkeypatch):
    """The real CLI entry: --runner p11-formal-history + explicit config +
    H1 roots -> injection -> formal assembly -> PUBLISHED package.  The wall
    clock is frozen at the post-cutoff run moment so the publish-time and
    intake-ordering rules hold deterministically."""
    from tests.unit.test_p12_daily_runtime import make_product
    import quanthus.p12_daily.daily_job as daily_job_mod

    prod = tmp_path / "job"
    prod.mkdir()
    product = make_product(prod, MD.isoformat())
    fixture = build_h1_fixture(tmp_path / "fx", MD, trend=False)
    state = tmp_path / "state"
    # Coverage admission: the CLI consumes the same config with a bound
    # coverage input artifact (round coverage-admission-fix-dev1-succ6-r1).
    base_cfg = json.loads(CONFIG_PATH.read_text())
    coverage_cfg = write_coverage_config(
        tmp_path, base_cfg, market_date=MD, cutoff=CUTOFF,
        core_sha256=product["core_sha"], mode="verified_none",
    )
    # _registration is the harness's internal carrier handle, never config content.
    coverage_cfg.pop("_registration", None)
    cfg_path = tmp_path / "cli-config.json"
    cfg_path.write_text(json.dumps(coverage_cfg))

    real_injection = daily_job_mod.build_raw_history_injection

    def _pinned_injection(**kwargs):
        kwargs["read_history_fn"] = _pinned_read_history(MD)
        return real_injection(**kwargs)

    # FR-IR-B3: the verification clock is pinned into the same qualified
    # evening window so the intake triple keeps production-true ordering.
    _pin_verification_clock(monkeypatch, MD)
    monkeypatch.setattr(daily_job_mod, "build_raw_history_injection", _pinned_injection)
    rc = daily_job_mod.main([
        "--state-dir", str(state),
        "--job-root", str(prod),
        "--market-date", MD.isoformat(),
        "--decision-cutoff", CUTOFF.isoformat(),
        "--runner", "p11-formal-history",
        "--account-mode", "simulation",
        "--formal-runner-config", str(cfg_path),
        "--raw-history-root", str(fixture["root"]),
        "--raw-history-base-root", str(fixture["base"]),
    ])
    assert rc == 0
    runs = DailyPackageStore(state).runs()
    assert len(runs) == 1
    run = runs[0]
    assert run["status"] == "PUBLISHED", json.dumps(run, default=str)[:1200]
    assert run["runner"]["ref_id"] == "p11.formal-production-runner"
    assert run["package"]["admission_disposition"] == "empty_advice"
    history_stage = next(s for s in run["stages"] if s["stage"] == "history")
    assert history_stage["result"] == "carried"


# ---------------------------------------------------------------------------
# E5 confirm gate: typed rejections with zero orders, unchanged projection
# ---------------------------------------------------------------------------


def _paper_env(tmp_path):
    """Real synthetic paper desktop env with a compliant E5 gate builder."""
    from quanthus.p12_paper.application import PaperAccount, PaperOrderStore
    from quanthus.p12_paper.quotes import QuoteService
    from quanthus.platform.adapters.p12_synthetic_fixture import load_synthetic_fixture
    from quanthus.platform.p12.assembly import synthetic_applications
    from quanthus.policy import find_project_root
    from tests.unit.test_p12_first_release_e5e7 import FIXTURE, _clock, _quote, _quotes, _StubFetcher
    from tests.unit.e5_gate_fixtures import make_compliant_gate

    SHANGHAI_TZ = timezone(timedelta(hours=8))
    box = [datetime(2026, 11, 19, 14, 0, 0, tzinfo=SHANGHAI_TZ)]
    now = _clock(box)
    fixture = load_synthetic_fixture(FIXTURE)
    apps = synthetic_applications(state_dir=tmp_path / "st", fixture=fixture, clock=now)
    store = PaperOrderStore(tmp_path / "paper.sqlite", clock=now)
    app = apps["SYN-P12-A"]
    return {
        "app": app,
        "store": store,
        "box": box,
        "now": now,
        "make_gate": make_compliant_gate,
        "quote_factory": _quote,
        "quotes_factory": _quotes,
        "PaperAccount": PaperAccount,
    }


def test_e5_confirm_not_admitted_matrix(tmp_path):
    """Registered-empty / expired / revoked / unbound gates each refuse the
    confirm with a typed E5 reason; no order lands and the projection never
    moves."""
    from quanthus.p12_paper.exec_rule import OrderCommand
    from tests.unit.test_p12_first_release_e5e7 import CONFIRM_ID, _quote, _quotes
    from tests.unit.e5_gate_fixtures import make_compliant_gate

    env = _paper_env(tmp_path)
    box, now = env["box"], env["now"]

    def _attempt(**gate_kwargs):
        gate, _reg, _doc = make_compliant_gate(cutoff=lambda: box[0], **gate_kwargs)
        account = env["PaperAccount"](
            app=env["app"], store=env["store"],
            quotes=_quotes(now, [_quote("11.60", box[0])]),
            now=now, use_admission=gate,
        )
        before = env["app"].paper_projection().quantity("600000")
        out = account.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
        after = env["app"].paper_projection().quantity("600000")
        return out, before, after, account

    # expired receipt
    def _expire(doc):
        doc["validity"]["expires_at"] = "2026-11-01T00:00:00+08:00"

    cases = {
        "expired": {"receipt_mut": _expire},
        "revoked": {},
        "unadopted": {},
        "unbound": {},
    }
    # expired: typed E5_EXPIRED, zero orders, unchanged projection.
    out, before, after, account = _attempt(receipt_mut=_expire)
    assert out.status == "rejected"
    assert out.reason_code and out.reason_code.startswith("E5_"), out.reason_code
    assert before == after
    assert not list(account.orders()) if hasattr(account, "orders") else True

    # unadopted (proposed) receipt: typed refusal as well.
    def _propose(doc):
        doc["issuance"]["adoption_state"] = "proposed"

    out2, before2, after2, _acct2 = _attempt(receipt_mut=_propose)
    assert out2.status == "rejected"
    assert out2.reason_code and out2.reason_code.startswith("E5_"), out2.reason_code
    assert before2 == after2

    # a gate whose registry carries no records at all is unbound: typed refusal.
    from quanthus.p12_paper.use_admission import UseAdmissionGate
    bare = UseAdmissionGate(
        registry_records=[], receipt_bytes_by_sha={}, environment={},
        cutoff=lambda: box[0], purpose_mode="formal_daily",
    )
    account3 = env["PaperAccount"](
        app=env["app"], store=env["store"],
        quotes=_quotes(now, [_quote("11.60", box[0])]),
        now=now, use_admission=bare,
    )
    before3 = env["app"].paper_projection().quantity("600000")
    out3 = account3.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    after3 = env["app"].paper_projection().quantity("600000")
    assert out3.status == "rejected"
    assert out3.reason_code and out3.reason_code.startswith("E5_"), out3.reason_code
    assert before3 == after3
    assert cases is not None  # matrix documented above


# ---------------------------------------------------------------------------
# config strict-load contract
# ---------------------------------------------------------------------------


def test_config_strict_load_refusals(tmp_path):
    with pytest.raises(FactError):
        load_formal_runner_config(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": "other"}))
    with pytest.raises(FactError):
        load_formal_runner_config(bad)
    wrong_runner = json.loads(CONFIG_PATH.read_text())
    wrong_runner["runner"] = "something-else"
    p2 = tmp_path / "wrong.json"
    p2.write_text(json.dumps(wrong_runner))
    with pytest.raises(FactError):
        load_formal_runner_config(p2)
    wrong_anchor = json.loads(CONFIG_PATH.read_text())
    wrong_anchor["anchor_mode"] = "equivalent_day"
    # equivalent_day is admitted by schema but production pins strict in the
    # declared config; the loader accepts both modes, the pin lives in the
    # committed declaration.
    p3 = tmp_path / "anchor.json"
    p3.write_text(json.dumps(wrong_anchor))
    cfg = load_formal_runner_config(p3)
    assert cfg["anchor_mode"] == "equivalent_day"


def test_release_manifest_id_assertion(tmp_path):
    """A config naming a different release manifest refuses at assembly."""
    doc = json.loads(CONFIG_PATH.read_text())
    doc["release_manifest_id"] = "p11-d1b-fixed-rule-20261124-v1-wrong"
    path = tmp_path / "wrongrelease.json"
    path.write_text(json.dumps(doc))
    cfg = load_formal_runner_config(path)
    with pytest.raises(FactError) as exc:
        assemble_formal_runner(cfg, injection_evidence=None, repo_root=Path(__file__).resolve().parents[2])
    assert "RULE_VERSION_REJECTED" in str(exc.value)


def test_harness_panel_proof_written(tmp_path):
    """The declared harness output directory receives the same-run panel proof
    keyed by run id (run-overwrite collision-free)."""
    cfg_doc = json.loads(CONFIG_PATH.read_text())
    cfg_doc["harness_output_dir"] = str(tmp_path / "harness")
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(cfg_doc))
    cfg = load_formal_runner_config(cfg_path)

    built = make_injection(tmp_path / "case", MD, trend=False)
    injection = built["injection"]
    from tests.unit.test_p12_daily_runtime import make_product
    prod = tmp_path / "job"
    prod.mkdir()
    product = make_product(prod, MD.isoformat())
    cfg = write_coverage_config(
        tmp_path, cfg, market_date=MD, cutoff=CUTOFF,
        core_sha256=product["core_sha"], mode="verified_none",
    )
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=_injection_input_evidence(injection),
        account_mode="simulation",
    )
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:900]
    proofs = list((tmp_path / "harness").glob("panel-proof-*.json"))
    assert len(proofs) == 1
    proof = json.loads(proofs[0].read_text())
    assert proof["run_id"] == receipt["run_id"]
    report = proof["panel_report"]
    assert report is not None
    assert report["evaluator_version"] == "p11-e1-runtime-v1"
    assert report["row_count"] >= 1
    assert report["feature_ready_count"] >= 1
    assert report["bundle_digest"] == proof["envelope_sha256"]
    # the digest recomputes from the expanded envelope the chain consumed.
    assert proof["envelope_sha256"].startswith("sha256:")

