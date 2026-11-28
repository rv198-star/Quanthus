"""Controlled acceptance matrix for the formal action-coverage admission seam.

Round coverage-admission-fix-dev1-succ6-r1.  Matrix per product ruling
a4703401 + P11 consumption convention v1 (5fc6fba9): every case drives the
REAL production chain (injection -> formal assembly -> run_daily) against
synthetic fixtures - never real supply, never a mock of the adapter chain.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.p12_daily.daily_job import run_daily, _injection_input_evidence
from quanthus.p12_daily.daily_job import build_raw_history_injection
from quanthus.p12_daily.p11_formal_runner import (
    assemble_formal_runner,
    load_formal_runner_config,
)
from quanthus.shared.fact_contracts import FactError
from tests.unit.p12_coverage_fixtures import (
    DEFAULT_SECURITY,
    make_coverage_doc,
    make_window,
    window_sessions,
    write_coverage_artifact,
    write_coverage_config,
)
from tests.unit.test_p12_formal_runner_smoke import (
    CONFIG_PATH,
    CUTOFF,
    MD,
    RUN_MOMENT,
    TZ,
    build_h1_fixture,
    _pinned_read_history,
    make_injection,
    run_formal_day,
)

UTC = timezone.utc


def _coverage_block(receipt):
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    consumption = p11.get("consumption_evidence") or closure.get("consumption_evidence") or {}
    return consumption.get("formal_action_coverage") or {}


def _exclusions(receipt):
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    rows = list(p11.get("exclusions") or closure.get("exclusions") or [])
    # Run-receipt-level exclusions (zero-scope blocked path): the P12 transport
    # lands SecurityExclusion rows on the run receipt itself with
    # security_code/reason_code/detail fields.
    for row in receipt.get("exclusions") or []:
        rows.append(
            {
                "security_code": row.get("security_code"),
                "reason": row.get("reason_code") or row.get("reason"),
                "member_or_field": row.get("detail") or row.get("member_or_field"),
                "scope": row.get("scope") or "per_security",
            }
        )
    return rows


# ---------------------------------------------------------------------------
# 1. baseline: verified_none full coverage publishes the no-action day
# ---------------------------------------------------------------------------


def test_baseline_verified_none_no_action_publishes(tmp_path):
    result = run_formal_day(tmp_path, trend=False, coverage="verified_none")
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:900]
    block = _coverage_block(receipt)
    assert block["schema_version"] == "p12.formal-coverage-input.v1"
    assert block["verdict_counts"].get("admitted:none") == 1
    verdict = block["verdicts"]["600000"]
    assert verdict["verdict"] == "admitted"
    assert verdict["entered_scan"] is True
    assert verdict["three_keys"]["security_id"] == "security-600000"
    assert verdict["windows"]["scan_two_session"]["event_state"] == "verified_none"
    assert block["h1_envelope_sha256"]
    assert block["input_sha256"]
    evaluation = receipt["evaluation_receipt"]
    assert evaluation["evaluated_count"] >= 1


# ---------------------------------------------------------------------------
# 2. KEY CONTROL: empty coverage object produces a DIFFERENT outcome than
#    verified-none (the FAIL-OPEN repair's direct proof)
# ---------------------------------------------------------------------------


def test_verified_none_vs_empty_coverage_diverge(tmp_path):
    good = run_formal_day(tmp_path / "good", trend=False, coverage="verified_none")
    bad = run_formal_day(tmp_path / "bad", trend=False, coverage="unknown_scan")
    assert good["receipt"]["status"] == "PUBLISHED"
    # unknown scan coverage isolates the only security -> zero qualified scope
    # -> the original blocked receipt family, NOT a publication.
    assert bad["receipt"]["status"] != "PUBLISHED"
    assert bad["receipt"]["status"] == "INPUT_BLOCKED"
    assert good["receipt"]["package"]["decision_count"] == 1
    assert "package" not in bad["receipt"] or bad["receipt"].get("status") == "INPUT_BLOCKED"


def test_zero_scope_all_unknown_blocked_receipt(tmp_path):
    result = run_formal_day(tmp_path, trend=False, coverage="unknown_scan")
    receipt = result["receipt"]
    assert receipt["status"] == "INPUT_BLOCKED", json.dumps(receipt, default=str)[:900]
    exclusions = _exclusions(receipt)
    cov_ex = [
        row for row in exclusions
        if "formal_action_coverage" in str(row.get("reason") or "")
        or "formal action coverage" in str(row.get("member_or_field") or "")
        or "formal_action_coverage" in str(row.get("member_or_field") or "")
    ]
    assert cov_ex, "the isolated security must land a coverage exclusion: " + json.dumps(exclusions)[:500]
    assert cov_ex[0].get("scope") == "per_security"


# ---------------------------------------------------------------------------
# 3. mixed matrix: one admitted + one unproven security evaluate independently
# ---------------------------------------------------------------------------


def test_one_qualified_one_unproven_independent(tmp_path):
    second = {
        "security_code": "600001",
        "security_id": "security-600001",
        "listing_id": "listing-600001",
        "venue_id": "SSE",
        "scan_two_session": make_window(MD, "scan_two_session", state="unknown",
                                        register="reg-syn-600001"),
    }
    result = run_formal_day_multi(tmp_path, extra_security=second)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:1200]
    block = _coverage_block(receipt)
    assert block["verdicts"]["600000"]["verdict"] == "admitted"
    assert block["verdicts"]["600000"]["entered_scan"] is True
    v2 = block["verdicts"]["600001"]
    assert v2["verdict"] == "isolated"
    assert v2["entered_scan"] is False
    assert v2["reason"] == "formal_action_coverage_unknown"
    evaluation = receipt["evaluation_receipt"]
    assert "600000" in evaluation["evaluated_universe"]
    # Convention v1 closure semantics: evaluated_universe UNIONS the
    # input_exclusions security codes (rule_seam.py:1374-1383) so the
    # evaluated-count family keeps its original consistency use - the actual
    # scan count is read from scan rows/history receipts instead.  The
    # unproven security is present in the universe but never entered scan rows.
    assert "600001" in evaluation["evaluated_universe"]
    exclusions = _exclusions(receipt)
    assert any(
        row.get("security_code") == "600001"
        and "coverage" in str(row.get("member_or_field") or row.get("detail") or "").lower()
        for row in exclusions
    ), json.dumps(exclusions)[:500]


def run_formal_day_multi(tmp_path: Path, *, extra_security: dict, trend: bool = False):
    """Two-security drive: fixture builds both securities; coverage admits the
    first and leaves extra_security per its own window specs."""
    first = dict(DEFAULT_SECURITY)
    securities = [first, extra_security]
    result = run_formal_day(
        tmp_path, trend=trend, coverage="verified_none",
        securities=securities, second_security=True,
    )
    return {"receipt": result["receipt"], "runner": result["runner"], "injection": result["injection"]}


# ---------------------------------------------------------------------------
# 4. verified_event boundary: original corporate_action_boundary rule fires
# ---------------------------------------------------------------------------


def test_verified_event_boundary_excludes_new_entry(tmp_path):
    result = run_formal_day_event(tmp_path)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:1200]
    block = _coverage_block(receipt)
    verdict = block["verdicts"]["600000"]
    # coverage admission stays ADMITTED (matching raw rows exist): the original
    # scan rule owns the boundary exclusion.
    assert verdict["verdict"] == "admitted"
    assert verdict["entered_scan"] is True
    # The scan verdict must NOT be a plain trigger path - the boundary rows
    # break the scan: either the events gate reports the boundary verdict, or
    # exclusions/history receipts carry corporate_action evidence.  Assert via
    # scan verdicts in history receipts or exclusion reasons.
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    receipts = p11.get("history_receipts") or []
    boundary_rows = [
        row for row in receipts
        if row.get("security_code") == "600000"
    ]
    assert boundary_rows, "the boundary security must carry a history receipt"
    events_gate = (boundary_rows[0].get("gates") or {}).get("events") or {}
    assert "corporate_action_boundary" in str(events_gate.get("reason") or ""), (
        "the original corporate_action_boundary scan rule must fire at T: "
        + json.dumps(events_gate, ensure_ascii=False)
    )
    assert events_gate.get("status") == "failed"
    # The clean security in the same run scans on the original path.
    clean_rows = [row for row in receipts if row.get("security_code") == "600001"]
    assert clean_rows and (clean_rows[0].get("gates") or {}).get("events", {}).get("status") != "failed"


def run_formal_day_event(tmp_path: Path):
    """Two-security drive: 600000 carries an effective corporate action on T-1
    with verified_event coverage matching the H1 raw rows (the original
    boundary rule owns its exclusion); 600001 is coverage-clean and keeps the
    day publishable."""
    win = window_sessions(MD)
    t_minus_1 = date.fromisoformat(win["scan"][0].isoformat())
    event_row = {
        "effective_date": t_minus_1.isoformat(),
        "kind": "cash_dividend",
    }
    scan_win = make_window(
        MD, "scan_two_session", state="verified_event", events=[event_row],
    )
    returns_win = make_window(
        MD, "returns_61_session", state="verified_event", events=[event_row],
    )
    second = {
        "security_code": "600001",
        "security_id": "security-600001",
        "listing_id": "listing-600001",
        "venue_id": "SSE",
    }
    securities = [
        dict(DEFAULT_SECURITY, scan_two_session=scan_win, returns_61_session=returns_win),
        second,
    ]
    result = run_formal_day(
        tmp_path, trend=True, coverage="verified_none",
        securities=securities, inject_action_on_t_minus_1=True,
        second_security=True,
    )
    return {"receipt": result["receipt"], "runner": result["runner"], "injection": result["injection"]}


# ---------------------------------------------------------------------------
# 5. binding refusal matrix: unbound input and each mismatch class refuse
# ---------------------------------------------------------------------------


def test_unbound_coverage_input_refused(tmp_path):
    result = run_formal_day(tmp_path, trend=False, coverage=None)
    receipt = result["receipt"]
    assert receipt["status"] == "FAILED", json.dumps(receipt, default=str)[:600]
    err = json.dumps(receipt.get("error") or {}, ensure_ascii=False)
    assert "coverage input is not bound" in err or "coverage_input" in err


def test_cutoff_mismatch_refused(tmp_path):
    result = _run_with_doc_mutation(tmp_path, lambda doc: doc["batch_binding"].update(
        decision_cutoff=datetime.combine(MD, time(21, 30), TZ).isoformat()))
    receipt = result["receipt"]
    assert receipt["status"] == "FAILED"
    assert "decision_cutoff" in json.dumps(receipt.get("error") or {})


def test_core_manifest_mismatch_refused(tmp_path):
    result = _run_with_doc_mutation(tmp_path, lambda doc: doc["batch_binding"]["h1"].update(
        core_manifest_sha256="sha256:" + "0" * 64))
    receipt = result["receipt"]
    assert receipt["status"] == "FAILED"
    assert "core_manifest_sha256" in json.dumps(receipt.get("error") or {})


def test_market_date_mismatch_refused(tmp_path):
    result = _run_with_doc_mutation(tmp_path, lambda doc: doc["batch_binding"].update(
        market_date=(MD - timedelta(days=1)).isoformat()))
    receipt = result["receipt"]
    assert receipt["status"] == "FAILED"
    assert "market_date" in json.dumps(receipt.get("error") or {})


def test_config_sha_mismatch_refused(tmp_path):
    """Combined item 4: a registration pin that no longer matches the
    original bytes is a named input-gate refusal, never a silent adoption."""
    from tests.unit.p12_coverage_fixtures import (
        registration_cfg_fragment,
        write_coverage_registration,
    )
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_injection(tmp_path, MD, trend=False)
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=product["core_sha"],
        securities=[dict(DEFAULT_SECURITY)],
    )
    # Corrupt the registration pin in place: the pinned digest no longer
    # matches the artifact bytes (the receipt recomputes off the SAME mutated
    # entry, so only the byte-vs-pin binding breaks).
    entries = reg["index_doc"]["entries"]
    entries[0]["version"]["original_sha256"] = "sha256:" + "0" * 64
    reg["index_doc"]["entries"] = entries
    body = (json.dumps(reg["index_doc"], ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
    reg["index_path"].write_bytes(body)
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(cfg, injection_evidence=built["injection"], repo_root=Path(__file__).resolve().parents[2])
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=built["injection"]["raw_history"],
        input_evidence=_injection_input_evidence(built["injection"]),
        account_mode="simulation",
    )
    assert receipt["status"] == "FAILED"
    err = json.dumps(receipt.get("error") or {})
    assert "registration pin" in err or "no longer match" in err or "sha256" in err


def _run_with_doc_mutation(tmp_path: Path, mutate):
    """Drive with a coverage artifact mutated after construction.

    The registration carrier re-pins the mutated bytes honestly (index pin,
    manifest inventory, publication receipt) so the tested adversary is the
    semantic mismatch itself - never a transport corruption that would
    already refuse at the byte-anchor layer.
    """
    from tests.unit.test_p12_daily_runtime import make_product
    from tests.unit.p12_coverage_fixtures import (
        registration_cfg_fragment,
        write_coverage_registration,
    )

    built = make_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=product["core_sha"],
        securities=[dict(DEFAULT_SECURITY)],
        doc_override=mutate,
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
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
    return {"receipt": receipt}


# ---------------------------------------------------------------------------
# 6. window mismatch and three-key mismatch isolate per security (not day)
# ---------------------------------------------------------------------------


def test_window_mismatch_refused_at_binding(tmp_path):
    """Addendum-1 item 2: a single-security window mismatch ISOLATES that
    security per the v1 contract (the rest of the binding is intact), not a
    batch refusal - the lone security's isolation zero-scopes the day into
    the blocked family carrying the unresolved reason and its three keys."""
    def mutate(doc):
        scan = doc["pool"][0]["windows"]["scan_two_session"]
        scan["sessions"] = [
            {"session_id": "cal-wrong", "date": "2026-11-18"},
            {"session_id": "cal-wrong2", "date": "2026-11-20"},
        ]
    result = _run_with_doc_mutation(tmp_path, mutate)
    receipt = result["receipt"]
    assert receipt["status"] == "INPUT_BLOCKED", json.dumps(receipt, default=str)[:800]
    exclusions = _exclusions(receipt)
    mismatch_rows = [
        row for row in exclusions
        if "window mismatch" in str(row.get("member_or_field") or row.get("detail") or "")
        or "scan window" in str(row.get("member_or_field") or row.get("detail") or "")
    ]
    assert mismatch_rows, (
        "the isolated security must carry the window-mismatch unresolved cause: "
        + json.dumps(exclusions)[:500]
    )
    assert mismatch_rows[0].get("security_code") == "600000"
    assert "unresolved" in str(mismatch_rows[0].get("reason") or "")


def test_window_mismatch_neighbour_continues_on_original_path(tmp_path):
    """Addendum-1 item 2 adversary positive: one security's verified scan
    window mismatches the authoritative calendar while the neighbour's
    binding is intact - the neighbour evaluates on the original path and the
    day publishes; only the mismatching security isolates."""
    from tests.unit.test_p12_daily_runtime import make_product
    from tests.unit.p12_coverage_fixtures import (
        registration_cfg_fragment,
        write_coverage_registration,
    )

    built = make_injection(tmp_path, MD, trend=False, fixture_kwargs={"second_security": True})
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    second = {
        "security_code": "600001",
        "security_id": "security-600001",
        "listing_id": "listing-600001",
        "venue_id": "SSE",
    }

    def mutate(doc):
        # Corrupt only 600000's scan window (pool[0]); 600001 stays clean.
        scan = doc["pool"][0]["windows"]["scan_two_session"]
        scan["sessions"] = [
            {"session_id": "cal-wrong", "date": "2026-11-18"},
            {"session_id": "cal-wrong2", "date": "2026-11-20"},
        ]

    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=product["core_sha"],
        securities=[dict(DEFAULT_SECURITY), second],
        doc_override=mutate,
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=built["injection"],
        repo_root=Path(__file__).resolve().parents[2],
    )
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=built["injection"]["raw_history"],
        input_evidence=_injection_input_evidence(built["injection"]),
        account_mode="simulation",
    )
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:900]
    block = _coverage_block(receipt)
    v0 = block["verdicts"]["600000"]
    assert v0["verdict"] == "isolated"
    assert v0["reason"] == "formal_action_coverage_unresolved"
    assert "window mismatch" in str(v0["detail"])
    assert v0["three_keys"]["security_id"] == "security-600000"
    assert v0["entered_scan"] is False
    assert block["verdicts"]["600001"]["verdict"] == "admitted"
    assert block["verdicts"]["600001"]["entered_scan"] is True


def test_unvenueable_window_anomaly_keeps_batch_refusal(tmp_path):
    """Addendum-1 item 2 adversary negative: a pool security on a venue with
    NO authoritative calendar authority in the same envelope - the honest
    window comparison cannot be formed at all (a shared binding-level
    defect, never an attributable per-security one), so the batch refusal
    stands."""
    from tests.unit.test_p12_daily_runtime import make_product
    from tests.unit.p12_coverage_fixtures import (
        registration_cfg_fragment,
        write_coverage_registration,
    )

    built = make_injection(tmp_path, MD, trend=False, fixture_kwargs={"second_security": True})
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    szse = {
        "security_code": "000001",
        "security_id": "security-600001",  # identity keys resolve to a pool member
        "listing_id": "listing-600001",
        "venue_id": "SZSE",
    }

    def mutate(doc):
        # Second pool member sits on SZSE - a venue the same H1 envelope
        # calendar rows never cover.
        doc["pool"][1].update(szse)

    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=product["core_sha"],
        securities=[dict(DEFAULT_SECURITY), dict(szse)],
        doc_override=mutate,
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=built["injection"],
        repo_root=Path(__file__).resolve().parents[2],
    )
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=built["injection"]["raw_history"],
        input_evidence=_injection_input_evidence(built["injection"]),
        account_mode="simulation",
    )
    assert receipt["status"] == "FAILED", json.dumps(receipt, default=str)[:600]
    err = json.dumps(receipt.get("error") or {})
    assert "authoritative open session" in err or "SZSE" in err


def test_parsed_bytes_digest_recorded_and_equal(tmp_path):
    """Addendum-1 item 1 positive: the receipt records the ACTUAL parsed
    digest inside the registration evidence and it equals both the
    registration pin and the coverage input digest - the verified byte
    object was parsed directly, never a second read."""
    result = run_formal_day(tmp_path, trend=False, coverage="verified_none")
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED"
    block = _coverage_block(receipt)
    reg = block.get("registration") or {}
    assert reg.get("parsed_sha256"), "the receipt must record the actual parsed digest"
    assert reg["parsed_sha256"] == reg["original_sha256"]
    assert reg["parsed_sha256"] == block["input_sha256"]


def test_three_key_mismatch_isolates_security(tmp_path):
    def mutate(doc):
        doc["pool"][0]["security_id"] = "security-WRONG"
    result = _run_with_doc_mutation(tmp_path, mutate)
    receipt = result["receipt"]
    # three-key mismatch is a PER-SECURITY isolation, not a shared refusal:
    # with the single security isolated the day zero-scopes into the blocked
    # receipt family carrying the conflict reason.
    assert receipt["status"] == "INPUT_BLOCKED"
    exclusions = _exclusions(receipt)
    assert any(
        "unresolved" in str(row.get("reason") or "")
        or "formal action coverage" in str(row.get("member_or_field") or "")
        for row in exclusions
    ), json.dumps(exclusions)[:500]


# ---------------------------------------------------------------------------
# 7. verified_none conflict: raw rows present in-window despite negative coverage
# ---------------------------------------------------------------------------


def test_verified_none_conflict_with_raw_rows_isolates(tmp_path):
    result = run_formal_day(tmp_path, trend=False, coverage="verified_none",
                            inject_action_on_t_minus_1=True)
    receipt = result["receipt"]
    assert receipt["status"] == "INPUT_BLOCKED"
    exclusions = _exclusions(receipt)
    assert any(
        "conflict" in str(row.get("member_or_field") or "").lower()
        or "unresolved" in str(row.get("reason") or "")
        for row in exclusions
    ), json.dumps(exclusions)[:600]


# ---------------------------------------------------------------------------
# 8. same-H1-bytes verification: envelope sha unchanged by coverage binding
# ---------------------------------------------------------------------------


def test_h1_envelope_bytes_unchanged_across_coverage_modes(tmp_path):
    good = run_formal_day(tmp_path / "good", trend=False, coverage="verified_none")
    bad = run_formal_day(tmp_path / "bad", trend=False, coverage="unknown_scan")
    env_a = json.dumps(good["injection"]["raw_history"], sort_keys=True, default=str)
    env_b = json.dumps(bad["injection"]["raw_history"], sort_keys=True, default=str)
    assert env_a == env_b, "the H1 envelope must be byte-identical across coverage inputs"
    assert good["injection"]["envelope_sha256"] == bad["injection"]["envelope_sha256"]


# ---------------------------------------------------------------------------
# 9. holdings continuity: coverage-isolated market inputs never disturb the
#    held path mechanics (convention section 3 requirement)
# ---------------------------------------------------------------------------


def test_holdings_continuity_under_coverage_isolation(tmp_path):
    """Convention v1 line 37专项: a HELD security whose coverage is unproven
    degrades to the RETAINED hold review (hold_alert / HOLD_AND_ALERT) that
    names the actual coverage cause - never a silent drop and never a bare
    held_market_input_unavailable placeholder.  The independently qualified
    market input (600000) keeps evaluating on the original path and the day
    publishes."""
    from tests.unit.test_p12_daily_runtime import make_product
    from quanthus.p12_daily.daily_job import run_daily as _run_daily_real, _injection_input_evidence as _ev
    from quanthus.p12_daily.rule_runner import HeldPositionFact
    from tests.unit.p12_coverage_fixtures import registration_cfg_fragment, write_coverage_registration

    second = {
        "security_code": "600001",
        "security_id": "security-600001",
        "listing_id": "listing-600001",
        "venue_id": "SSE",
        "scan_two_session": make_window(MD, "scan_two_session", state="unknown",
                                        register="reg-syn-600001"),
    }
    # The injection must carry the same held membership the ledger read
    # reports: account_facts_fn is the injection-time ledger seam.
    import quanthus.p12_daily.daily_job as daily_job_mod

    fixture_kwargs = {"second_security": True}
    fixture = build_h1_fixture(tmp_path / "fx", MD, trend=False, **fixture_kwargs)
    state = tmp_path / "state"
    held_facts_for_injection = (
        {"security_id": "security-600001", "security_code": "600001", "quantity": 500},
    )

    def _synthetic_account_facts(state_dir, account_id):
        return held_facts_for_injection, (), "OK", None

    import itertools
    from quanthus.p12_history import clocks as clocks_mod

    original_utcnow = clocks_mod.utcnow
    ticks = itertools.count()

    def _pinned_utcnow():
        return datetime.combine(MD, time(16, 30), TZ) + timedelta(milliseconds=next(ticks))

    clocks_mod.utcnow = _pinned_utcnow
    try:
        injection = build_raw_history_injection(
            raw_history_root=fixture["root"],
            state_dir=state,
            account_id="SYN-PAPER-A",
            market_date=MD,
            decision_cutoff=CUTOFF,
            base_package_root=fixture["base"],
            read_history_fn=_pinned_read_history(MD),
            account_facts_fn=_synthetic_account_facts,
        )
    finally:
        clocks_mod.utcnow = original_utcnow
    assert injection.get("ok"), injection.get("error")
    envelope_sec = [
        s for s in injection["raw_history"]["securities"]
        if s.get("identity", {}).get("listing_code") == "600001"
    ]
    assert envelope_sec and envelope_sec[0].get("held_membership") is True, (
        "the injection envelope must carry the held membership for 600001"
    )
    assert envelope_sec[0].get("held_quantity") == 500
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=product["core_sha"],
        securities=[dict(DEFAULT_SECURITY), second],
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=injection,
        repo_root=Path(__file__).resolve().parents[2],
    )
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(HeldPositionFact(security_code="600001", quantity=500),),
        raw_history=injection["raw_history"],
        input_evidence=_injection_input_evidence(injection),
        account_mode="simulation",
    )
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:1200]
    # The coverage-isolated held security surfaces its RETAINED hold review:
    # a hold_alert held_signal whose text names the coverage isolation cause.
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    closure_text = json.dumps(closure, default=str, ensure_ascii=False)
    assert "hold_alert" in closure_text, (
        "the coverage-isolated held security must surface a hold review: "
        + closure_text[:600]
    )
    assert "coverage isolation" in closure_text or "formal action coverage" in closure_text, (
        "the retained hold review must name the actual coverage cause, never "
        "the bare held_market_input_unavailable placeholder"
    )
    # The independently qualified input still evaluates on the original path.
    block = _coverage_block(receipt)
    assert block["verdicts"]["600000"]["verdict"] == "admitted"
    assert block["verdicts"]["600000"]["entered_scan"] is True
    assert block["verdicts"]["600001"]["verdict"] == "isolated"
    assert block["verdicts"]["600001"]["entered_scan"] is False
