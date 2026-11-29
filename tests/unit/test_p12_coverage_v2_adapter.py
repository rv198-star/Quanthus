"""P10 v2 simulation-coverage consumption seam - controlled acceptance matrix.

Round launch-wiring-dev1-r1 (dispatch a52a69ef, P11 delivery b83c1d50 coverage
convention v2): the v2 per-day records compose into the UNCHANGED v1 input
artifact shape at the P10-outward binding; the strict parse/registration/
consumption chain is unmodified.  Every case is fully synthetic - no real
supply bytes are read or fabricated.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from quanthus.p12_daily.coverage_admission import (
    compose_v2_coverage_input,
    load_v2_records,
    parse_coverage_input,
    window_cause_text,
    WINDOW_RETURNS,
    WINDOW_SCAN,
)
from quanthus.shared.fact_contracts import FactError
from tests.unit.p12_coverage_fixtures import (
    DEFAULT_SECURITY,
    registration_cfg_fragment,
    weekday_sessions,
    window_sessions,
    write_coverage_registration,
)
from tests.unit.test_p12_formal_runner_smoke import (
    CONFIG_PATH,
    MD,
    TZ,
    make_injection,
)
from tests.unit.test_p12_coverage_admission import _coverage_block


CORE_SHA = "sha256:" + hashlib.sha256(b"syn-core").hexdigest()
ORIGINAL_SHA = "sha256:" + hashlib.sha256(b"syn-v2-original").hexdigest()


def _cutoff(market_date: date) -> datetime:
    return datetime.combine(market_date, time(22, 30), TZ)


def _proven(market_date: date) -> datetime:
    return datetime.combine(market_date, time(16, 0), TZ)


def _venue_opens(market_date: date):
    return {"SSE": tuple(weekday_sessions(330, market_date))}


def v2_row(market_date: date, *, scan_state: str, returns_state: str,
           code: str = "600000", scan_detail=None, returns_detail=None,
           in_roster: bool = True) -> dict:
    win = window_sessions(market_date)
    row = {
        "T": market_date.isoformat(),
        "security_id": "security-" + code,
        "listing_id": "listing-" + code,
        "venue_id": "SSE",
        "venue_mic": "XSHG",
        "code": code,
        "scan_window": [d.isoformat() for d in win["scan"]],
        "scan_state": scan_state,
        "returns_window_edges": [
            win["returns"][0].isoformat(),
            market_date.isoformat(),
        ],
        "returns_state": returns_state,
        "in_consumable_roster": in_roster,
        "both_windows_covered": scan_state.startswith("verified") and returns_state.startswith("verified"),
    }
    if scan_detail is not None:
        row["scan_detail"] = scan_detail
    if returns_detail is not None:
        row["returns_detail"] = returns_detail
    return row


def _compose(records, market_date: date = MD, **overrides):
    kwargs = dict(
        market_date=market_date,
        decision_cutoff=_cutoff(market_date),
        core_manifest_sha256=CORE_SHA,
        batch_id="syn-batch-1",
        venue_open_sessions=_venue_opens(market_date),
        proven_at=_proven(market_date),
        coverage_id="syn-v2-coverage-1",
        signer="p10.owner.synthetic",
        signed_version="2.0.0",
        original_sha256=ORIGINAL_SHA,
    )
    kwargs.update(overrides)
    return compose_v2_coverage_input(records, **kwargs)


# ---------------------------------------------------------------------------
# unit matrix: composition, strict-schema roundtrip, honesty fail-closed
# ---------------------------------------------------------------------------


def test_compose_verified_none_roundtrips_strict_schema():
    doc = _compose([v2_row(MD, scan_state="verified_none", returns_state="verified_none")])
    assert doc["schema_version"] == "p12.formal-coverage-input.v1"
    assert doc["signed_original"]["coverage_id"] == "syn-v2-coverage-1"
    assert doc["signed_original"]["original_sha256"] == ORIGINAL_SHA
    parsed = parse_coverage_input(doc, path=None, input_sha256=ORIGINAL_SHA)
    sec = parsed.pool["600000"]
    scan = sec.windows[WINDOW_SCAN]
    assert scan.event_state == "verified_none"
    assert [s["date"] for s in scan.sessions] == [d.isoformat() for d in window_sessions(MD)["scan"]]
    returns = sec.windows[WINDOW_RETURNS]
    assert len(returns.sessions) == 61
    assert returns.sessions[-1]["date"] == MD.isoformat()
    # the expansion is contiguous against the supplied authoritative calendar
    opens = [d.isoformat() for d in weekday_sessions(330, MD)]
    assert [s["date"] for s in returns.sessions] == opens[-61:]
    assert scan.proven_at is not None
    assert scan.register_id
    assert doc["composition_stats"]["pool_count"] == 1


def test_compose_verified_event_maps_notice_day_verbatim():
    win = window_sessions(MD)
    ex = win["scan"][0].isoformat()
    notice_day = (win["scan"][0] - timedelta(days=7)).isoformat()
    event = {
        "ex_date": ex,
        "source": "b10_combined",
        "source_ref": "EVENTS.jsonl:852",
        "event_type": "distribution",
        "terms": None,
        "identity_bound": True,
        "notice": None,
        "notice_day": notice_day,
        "notice_day_basis": None,
        "terms_knowable": True,
        "knowability_issue": None,
        "doc_sha": "ab" * 32,
        "corroborated_by": ["astock_wide_registry:wide_registry.rows:1030"],
        "vendor_only": False,
    }
    row = v2_row(
        MD, scan_state="verified_event", returns_state="verified_event",
        scan_detail={"events": [event]}, returns_detail={"events": [event]},
    )
    doc = _compose([row])
    parsed = parse_coverage_input(doc, path=None, input_sha256=ORIGINAL_SHA)
    scan = parsed.pool["600000"].windows[WINDOW_SCAN]
    assert scan.event_state == "verified_event"
    assert len(scan.events) == 1
    mapped = scan.events[0]
    assert mapped["effective_date"] == ex
    assert mapped["source_publication_date"] == notice_day
    # v2 original keys pass through verbatim (nothing is parsed or inferred)
    assert mapped["notice_day"] == notice_day
    assert mapped["doc_sha"] == "ab" * 32
    assert mapped["ex_date"] == ex


def test_compose_unknown_preserves_typed_problems():
    detail = {
        "reason": "factor_or_p1_unresolved",
        "problems": [
            {"type": "factor_coverage_absent", "detail": "security has no provider factor rows in Base 2.5.1"},
        ],
    }
    row = v2_row(
        MD, scan_state="unknown", returns_state="unknown",
        scan_detail=dict(detail), returns_detail=dict(detail),
    )
    doc = _compose([row])
    parsed = parse_coverage_input(doc, path=None, input_sha256=ORIGINAL_SHA)
    scan = parsed.pool["600000"].windows[WINDOW_SCAN]
    assert scan.event_state == "unknown"
    assert scan.pending["problems"][0]["type"] == "factor_coverage_absent"
    assert scan.pending["missing"] == "factor_or_p1_unresolved"
    text = window_cause_text(scan)
    assert "factor_coverage_absent" in text
    assert "no provider factor rows" in text
    # the flat-opaque fallback never replaces typed entries
    assert text != "material absent"


def test_compose_fail_closed_matrix():
    good = v2_row(MD, scan_state="verified_none", returns_state="verified_none")
    # 1. proven_at is never invented
    with pytest.raises(FactError):
        _compose([good], proven_at=None)
    # 2. mixed-day record file is corrupt input
    bad_day = dict(good, T=(MD - timedelta(days=1)).isoformat())
    with pytest.raises(FactError):
        _compose([bad_day])
    # 3. malformed returns edges
    bad_edges = dict(good, returns_window_edges=[MD.isoformat()])
    with pytest.raises(FactError):
        _compose([bad_edges])
    # 4. returns end edge must be the market date
    wrong_end = dict(good, returns_window_edges=[good["returns_window_edges"][0], (MD - timedelta(days=1)).isoformat()])
    with pytest.raises(FactError):
        _compose([wrong_end])
    # 5. missing venue authority cannot expand honestly
    with pytest.raises(FactError):
        _compose([good], venue_open_sessions={})
    # 6. duplicate code
    with pytest.raises(FactError):
        _compose([good, dict(good)])
    # 7. non-consumable state literal
    bad_state = dict(good, scan_state="maybe")
    with pytest.raises(FactError):
        _compose([bad_state])


def test_compose_roster_excluded_rows_dropped_and_counted():
    inside = v2_row(MD, scan_state="verified_none", returns_state="verified_none")
    outside = v2_row(
        MD, scan_state="verified_none", returns_state="verified_none",
        code="600777", in_roster=False,
    )
    doc = _compose([inside, outside])
    assert doc["composition_stats"]["v2_record_count"] == 2
    assert doc["composition_stats"]["roster_excluded_count"] == 1
    assert doc["composition_stats"]["pool_count"] == 1
    assert [r["security_code"] for r in doc["pool"]] == ["600000"]


# ---------------------------------------------------------------------------
# end-to-end matrix: v2 composition -> registration carrier -> production run
# ---------------------------------------------------------------------------


def _run_with_v2(tmp_path: Path, records, *, trend: bool,
                 inject_action_on_t_minus_1: bool = False,
                 second_security: bool = False):
    """Drive run_daily against coverage composed FROM v2 records through the
    unchanged registration carrier - the same production path as the v1 matrix.
    """
    from quanthus.p12_daily.daily_job import run_daily, _injection_input_evidence
    from quanthus.p12_daily.p11_formal_runner import (
        assemble_formal_runner,
        load_formal_runner_config,
    )
    from tests.unit.test_p12_daily_runtime import make_product

    fixture_kwargs = {}
    if second_security:
        fixture_kwargs["second_security"] = True
    if inject_action_on_t_minus_1:
        win = window_sessions(MD)
        t_minus_1 = date.fromisoformat(win["scan"][0].isoformat())
        fixture_kwargs["corporate_action"] = {
            "effective_date": t_minus_1,
            "security_id": "security-600000",
            "action_type": "CASH_DIVIDEND",
            "amount_per_share": 0.5,
        }
    built = make_injection(tmp_path, MD, trend=trend,
                           fixture_kwargs=fixture_kwargs or None)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cutoff = _cutoff(MD)
    composed = _compose(
        records,
        core_manifest_sha256=product["core_sha"],
    )

    def _replace(doc):
        doc.clear()
        doc.update(composed)

    reg = write_coverage_registration(
        tmp_path, MD, cutoff=cutoff, core_sha256=product["core_sha"],
        securities=None, batch_id="syn-batch-1", doc_override=_replace,
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg = dict(cfg)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=injection,
        repo_root=Path(__file__).resolve().parents[2],
    )
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=cutoff + timedelta(minutes=1),
        decision_cutoff=cutoff,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    return {"receipt": receipt, "runner": runner, "injection": injection, "composed": composed}


def test_e2e_v2_verified_none_publishes(tmp_path):
    records = [v2_row(MD, scan_state="verified_none", returns_state="verified_none")]
    result = _run_with_v2(tmp_path, records, trend=False)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:900]
    block = _coverage_block(receipt)
    assert block["schema_version"] == "p12.formal-coverage-input.v1"
    verdict = block["verdicts"]["600000"]
    assert verdict["verdict"] == "admitted"
    assert verdict["entered_scan"] is True
    assert verdict["windows"]["scan_two_session"]["event_state"] == "verified_none"


def test_e2e_v2_unknown_isolates_with_typed_cause(tmp_path):
    detail = {
        "reason": "factor_or_p1_unresolved",
        "problems": [
            {"type": "factor_coverage_absent", "detail": "security has no provider factor rows in Base 2.5.1"},
        ],
    }
    records = [v2_row(
        MD, scan_state="unknown", returns_state="unknown",
        scan_detail=dict(detail), returns_detail=dict(detail),
    )]
    result = _run_with_v2(tmp_path, records, trend=False)
    receipt = result["receipt"]
    assert receipt["status"] == "INPUT_BLOCKED", json.dumps(receipt, default=str)[:900]
    from tests.unit.test_p12_coverage_admission import _exclusions
    exclusions = _exclusions(receipt)
    cov_rows = [row for row in exclusions if row.get("security_code") == "600000"]
    assert cov_rows, "the isolated security must land a coverage exclusion"
    row = cov_rows[0]
    assert row["reason"] == "formal_action_coverage_unknown"
    assert row["scope"] == "per_security"
    # P11 v2 verbatim contract: the distinct typed cause survives verbatim
    # into the per-security isolation detail - never flattened opaque.
    detail_text = str(row.get("member_or_field") or row.get("detail") or "")
    assert "factor_coverage_absent" in detail_text, detail_text
    assert "no provider factor rows" in detail_text, detail_text


def test_e2e_v2_verified_event_boundary_fires_original_rule(tmp_path):
    win = window_sessions(MD)
    ex = win["scan"][0].isoformat()
    notice_day = (win["scan"][0] - timedelta(days=7)).isoformat()
    event = {
        "ex_date": ex,
        "source": "b10_combined",
        "source_ref": "EVENTS.jsonl:1",
        "event_type": "distribution",
        "terms": None,
        "identity_bound": True,
        "notice_day": notice_day,
        "terms_knowable": True,
        "doc_sha": "cd" * 32,
        "vendor_only": False,
    }
    records = [
        v2_row(
            MD, scan_state="verified_event", returns_state="verified_event",
            scan_detail={"events": [dict(event)]}, returns_detail={"events": [dict(event)]},
        ),
        v2_row(
            MD, scan_state="verified_none", returns_state="verified_none",
            code="600001",
        ),
    ]
    result = _run_with_v2(
        tmp_path, records, trend=True, inject_action_on_t_minus_1=True,
        second_security=True,
    )
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED", json.dumps(receipt, default=str)[:900]
    block = _coverage_block(receipt)
    verdict = block["verdicts"]["600000"]
    assert verdict["verdict"] == "admitted"
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    receipts = p11.get("history_receipts") or []
    boundary_rows = [row for row in receipts if row.get("security_code") == "600000"]
    assert boundary_rows, "the boundary security must carry a history receipt"
    events_gate = (boundary_rows[0].get("gates") or {}).get("events") or {}
    assert "corporate_action_boundary" in str(events_gate.get("reason") or "")
    assert events_gate.get("status") == "failed"
    clean_rows = [row for row in receipts if row.get("security_code") == "600001"]
    assert clean_rows, "the clean neighbour must carry a history receipt"
    assert (clean_rows[0].get("gates") or {}).get("events", {}).get("status") != "failed"
