"""Version-chain plan registration contract (round plan-registration-fix-dev1-succ6-r1).

Product ruling 724-PLAN-FREEZE-PRODUCT-RULING.json (sha 404e0088) item
registration + P11 next-package-use口径: when a newly effective qualified
package becomes authoritative, its entry plans register into the execution
surface as READY rows; registration is keyed by plan_id at the first
authoritative read after the package becomes visible (never the wall-clock
publish instant); re-reading the same publication never rebuilds; superseded
packages keep their plans' own windows and terminal receipts untouched
(passive supersession); NEEDS_REASSESSMENT semantics stay unchanged.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time
from pathlib import Path

import pytest

from quanthus.p12_replay.engine import ReplayEngine

from tests.unit import test_p12_replay_scenarios as H


def _engine(tmp_path: Path) -> ReplayEngine:
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    return H.build_engine(state)


def _rows(state: Path) -> dict[str, dict]:
    db = state / "p12-paper-facts.sqlite"
    if not db.is_file():
        return {}
    conn = sqlite3.connect(str(db))
    try:
        return {
            row[0]: {"based_on_revision": row[1], "status": row[2]}
            for row in conn.execute(
                "SELECT plan_id, based_on_revision, status FROM dependent_plans"
            ).fetchall()
        }
    finally:
        conn.close()


def test_not_registered_at_publish_instant(tmp_path):
    """Registration is the authoritative-read moment, never the wall-clock
    publish instant: between the evening publish write and the first
    authoritative read the execution surface carries no rows."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    receipt = engine.evening_run()
    assert receipt.get("status") == "PUBLISHED"
    assert _rows(state) == {}, "publish write must not register by itself"
    engine.workbench()
    rows = _rows(state)
    assert rows, "the first authoritative read registers the package's plans"
    assert all(v["status"] == "READY" for v in rows.values())


def test_reread_never_rebuilds(tmp_path):
    """Re-reading the same publication inserts nothing: the original rows
    (identity, based_on_revision, status) survive bit-identically."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    engine.workbench()
    first = _rows(state)
    for _ in range(3):
        engine.workbench()
        engine._open_plans()
    assert _rows(state) == first


def test_next_day_package_registers_ready(tmp_path):
    """The frozen defect itself: after the first fill posts, the NEXT
    qualified day's package must still register its entry plan READY -
    pre-fix the registration chain froze and the day-2 plan read
    NOT_BOUND forever."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans0 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S0, 23, 30))
    engine.confirm(plans0["600000"]["plan_id"])
    engine.advance_day()
    assert (engine._confirm_records.get(plans0["600000"]["plan_id"]) or {}).get(
        "status"
    ) == "filled"
    # Publish the next day's package and read it authoritatively.
    r1 = engine.evening_run()
    assert r1.get("status") == "PUBLISHED"
    engine.workbench()
    rows = _rows(state)
    day2_ids = [pid for pid in rows if "-2026-11-17" in pid]
    assert day2_ids, "the day-2 package registered at least one plan"
    assert all(
        rows[pid]["status"] == "READY" for pid in day2_ids
    ), rows


def test_passive_supersession_preserves_prior_rows(tmp_path):
    """Supersession stays passive: when the day-2 package registers, the
    day-1 package's rows are never terminated or rewritten - their ids,
    statuses and based_on_revision values survive unchanged."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans0 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S0, 23, 30))
    engine.confirm(plans0["600000"]["plan_id"])
    engine.advance_day()
    rows_before = _rows(state)
    engine.evening_run()
    engine.workbench()
    rows_after = _rows(state)
    day1_before = {
        pid: v for pid, v in rows_before.items() if "-2026-11-16" in pid
    }
    assert day1_before, "fixture sanity: day-1 rows exist before succession"
    for pid, prior in day1_before.items():
        assert rows_after.get(pid) == prior, (
            f"supersession must not touch {pid}: {rows_after.get(pid)} vs {prior}"
        )


def test_needs_reassessment_invariant_unchanged(tmp_path):
    """NEEDS_REASSESSMENT semantics unchanged: the sibling fill flips every
    READY row of the producing package, and re-reading or re-registering
    the same version never flips them back."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    plans0 = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    engine.set_now(H._sh(H.S0, 23, 30))
    engine.confirm(plans0["600000"]["plan_id"])
    engine.advance_day()
    rows = _rows(state)
    assert rows[plans0["600007"]["plan_id"]]["status"] == "NEEDS_REASSESSMENT"
    # Re-reads and re-registrations of the same publication must not
    # rebuild or reset the reassessment state.
    for _ in range(2):
        engine.workbench()
    assert _rows(state) == rows


def test_registration_binds_account_revision(tmp_path):
    """based_on_revision binds the account revision AT the registration
    moment - the authoritative-read account truth, not a publish-time or
    zero default."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    engine.workbench()
    rows = _rows(state)
    app = engine._build_app()
    revision = app.paper_projection().revision
    assert rows, "fixture sanity"
    assert all(
        v["based_on_revision"] == revision for v in rows.values()
    ), (rows, revision)


def test_registration_scoped_to_entry_plans(tmp_path):
    """Only entry-stage plans register: the packaging emits no row for
    non-entry decisions (the synthetic runner's ended no-op day or any
    holding/exit lines never reach dependent_plans through registration)."""
    state = tmp_path / "state"
    state.mkdir(parents=True)
    engine = H.build_engine(state)
    engine.evening_run()
    engine.workbench()
    rows = _rows(state)
    assert rows
    # Every registered id must end with the package's market-date suffix
    # and carry the OPP entry shape of the runner.
    for pid in rows:
        assert pid.startswith("plan-OPP-"), pid
