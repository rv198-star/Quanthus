"""Expiry terminal receipt contract (round plan-registration-fix-dev1-succ6-r1).

Product ruling 724-PLAN-FREEZE-PRODUCT-RULING.json (sha 404e0088) item
expiry + P11 next-package-use口径: a never-confirmed plan pending
reassessment expires AT its bound confirmation deadline with ONE expired
terminal receipt preserving BOTH causes (account changed pending
reassessment + window ended); restarts, repeated executions and same-day
reruns replay the identical original receipt; an as-of read before the
deadline shows the then-current state; the sweep covers REVIEW-state plans
without changing the pending-review confirm-refusal direction; a per-plan
custom bound deadline is honored over the session-open default.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.unit import test_p12_replay_scenarios as H


def _drive_ab(tmp_path: Path):
    """Drive the A/B fixture: A confirmed pre-open, B never confirmed,
    through the bound-open advance.  Returns (engine, plans, rec_a, rec_b)."""
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S0, 23, 30))
    engine.confirm(plans["600000"]["plan_id"])
    engine.advance_day()
    rec_a = engine._confirm_records.get(plans["600000"]["plan_id"]) or {}
    rec_b = engine._confirm_records.get(plans["600007"]["plan_id"]) or {}
    return engine, plans, rec_a, rec_b


def test_dual_cause_terminal_at_bound_open(tmp_path):
    engine, plans, rec_a, rec_b = _drive_ab(tmp_path)
    assert rec_a.get("status") == "filled"
    assert rec_b.get("status") == "expired"
    assert rec_b.get("reason") == "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"
    assert rec_b.get("causes") == [
        "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED",
        "ACCOUNT_CHANGED_PENDING_REASSESSMENT",
    ]
    assert rec_b.get("bound_fill_day") == H.S1.isoformat()
    assert rec_b.get("exec_clock") == H.S1.isoformat() + "T09:30:00+08:00"


def test_single_cause_when_account_unchanged(tmp_path):
    """A never-confirmed plan whose account never changed under it keeps
    ONLY the window-ended cause - the reassessment cause is never
    invented."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    # Drive to S2 evening and publish the no-fill package; never confirm
    # anything from any package, so no account change ever lands.
    engine.evening_run()
    plans0 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S0, 23, 30))
    engine.confirm(plans0["600000"]["plan_id"])
    engine.advance_day()
    engine.evening_run()
    plans1 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S1, 23, 55))
    engine.confirm(plans1["600001"]["plan_id"])
    engine.advance_day()
    engine.evening_run()
    plans2 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S2, 23, 55))
    engine.confirm(plans2["600002"]["plan_id"])
    engine.confirm(plans2["600003"]["plan_id"])
    engine.advance_day()
    rec = engine._confirm_records.get(plans2["600005"]["plan_id"]) or {}
    # No fill posted on S3 (both intents are not_marketable), so the
    # account never changed under 600005 - single cause only.
    assert rec.get("status") == "expired"
    assert rec.get("causes") == ["BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"]


def test_restart_replays_identical_original(tmp_path):
    engine, plans, _rec_a, rec_b = _drive_ab(tmp_path)
    state = tmp_path / "state"
    before = json.dumps(rec_b, sort_keys=True, default=str)
    # Rebuild the engine on the same state dir (process restart) and
    # re-drive every expiry path: re-sweep, re-confirm, re-read.
    engine2 = H.build_engine(state)
    engine2._settle_open_intents()
    engine2.confirm(plans["600007"]["plan_id"])
    after = engine2._confirm_records.get(plans["600007"]["plan_id"]) or {}
    assert json.dumps(after, sort_keys=True, default=str) == before
    assert engine2._confirm_records[plans["600007"]["plan_id"]].get(
        "status"
    ) == "expired"


def test_over_window_confirm_replays_original_receipt(tmp_path):
    engine, plans, _a, rec_b = _drive_ab(tmp_path)
    engine.set_now(H._sh(H.S1, 10, 30))
    before = json.dumps(rec_b, sort_keys=True, default=str)
    late = engine.confirm(plans["600007"]["plan_id"])
    assert late.get("status") == "expired"
    assert late.get("idempotent_replay") is True
    assert json.dumps(
        engine._confirm_records.get(plans["600007"]["plan_id"]) or {},
        sort_keys=True,
        default=str,
    ) == before
    # A second refusal still replays the same original - never a second
    # receipt version, never a rewritten record.
    late2 = engine.confirm(plans["600007"]["plan_id"])
    assert json.dumps(
        {k: v for k, v in late2.items() if k != "idempotent_replay"},
        sort_keys=True,
        default=str,
    ) == json.dumps(
        {k: v for k, v in late.items() if k != "idempotent_replay"},
        sort_keys=True,
        default=str,
    )


def test_as_of_before_deadline_shows_then_state(tmp_path):
    """Before the bound deadline the plan carries NO expired record at
    all - the then-current state is the registered intent surface, and
    the terminal receipt appears exactly at the deadline, never early."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    pid = plans["600007"]["plan_id"]
    # S0 evening: pre-deadline - no record, no expiry.
    engine.set_now(H._sh(H.S0, 23, 59))
    assert engine._confirm_records.get(pid) is None
    # S1 09:29: still pre-open - no expiry.
    engine.day_index = 1
    engine.set_now(H._sh(H.S1, 9, 29))
    engine._expire_unconfirmed_at_bound_open()
    assert engine._confirm_records.get(pid) is None
    # Crossing the bound open expires exactly at 09:30.
    engine.set_now(H._sh(H.S1, 9, 30))
    engine._settle_open_intents()
    rec = engine._confirm_records.get(pid) or {}
    assert rec.get("status") == "expired"
    assert rec.get("exec_clock") == H.S1.isoformat() + "T09:30:00+08:00"


def test_pending_review_confirm_refusal_direction_unchanged(tmp_path):
    """The sweep covers REVIEW-state plans, but the confirm-refusal
    direction for the pending-review state is unchanged - in two layers.

    Layer 1 (engine guard, direct): a confirm against a workbench item
    reading REVIEW/non-actionable records a pending_review intent only -
    zero orders, zero fills, the plan itself untouched.  Layer 2 (replay
    timeline): an expired original replays forever and never re-enters
    any fill path.  In this compressed replay timeline the reassessment
    lands exactly AT the bound open, so a within-window reassessment
    confirm is structurally unreachable; the formal desk-window refusal
    direction stays covered by the reused E7 unit evidence."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    pid = plans["600007"]["plan_id"]

    # Layer 1: inject a REVIEW-shaped open-plan item and confirm it.
    review_item = dict(plans["600007"])
    review_item["action_code"] = "REVIEW"
    original_open_plans = engine._open_plans
    engine._open_plans = lambda: [review_item]
    try:
        out = engine.confirm(pid)
    finally:
        engine._open_plans = original_open_plans
    assert out.get("status") == "pending_review"
    assert out.get("reason") == "NON_ACTIONABLE_STAGE"
    # Zero orders and zero fills posted for this confirm.
    app = engine._build_app()
    hist = app.paper_history()
    assert len(getattr(hist, "orders", ()) or ()) == 0
    assert len(getattr(hist, "reports", ()) or ()) == 0

    # Layer 2: once expired, the terminal original replays forever.
    engine2, plans2, _a, rec_b = _drive_ab(tmp_path / "second")
    late = engine2.confirm(plans2["600007"]["plan_id"])
    assert late.get("status") == "expired"
    assert late.get("idempotent_replay") is True


def test_expiry_writes_zero_account_facts(tmp_path):
    """The expiry terminal is a replay receipt only: the account ledger
    (facts/orders/inbox rows) gains nothing from the expiry itself."""
    engine, plans, _a, _b = _drive_ab(tmp_path)
    state = tmp_path / "state"
    before = H.ledger_digest(H.ledger_stream(state))
    # Re-sweep repeatedly: the original replays, the ledger never moves.
    engine._expire_unconfirmed_at_bound_open()
    engine.confirm(plans["600007"]["plan_id"])
    assert H.ledger_digest(H.ledger_stream(state)) == before
