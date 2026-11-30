"""Round fullpool-evaluation-dev1-r1 fix1 acceptance matrix (P11 disposition
1beaa95b item 1): window-bounded action validation and projection.

The consumption convention v2: corporate actions enter the scan two-session
[T-1, T] and the contiguous 61-session returns views only when their effective
session falls inside; rows certainly outside both windows - and unable to
affect the first-anchor baseline or any in-window adjacent return - stay in
the H1 original verbatim and are excluded from consumption validation.
In-window conflicts stay hard refusals; unlocatable rows are never excludable.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from quanthus.p12_daily.coverage_admission import (
    action_rows_projectable,
    project_raw_action_rows,
)

UTC = timezone.utc
IDENTITY = {
    "security_id": "security-002294",
    "listing_id": "listing-002294",
    "stock_code": "002294",
    "listing_code": "002294",
}


# The 002294 canonical shape (P10 directed read): IMPLEMENTED rows on
# 2026-05-26 - the original 5.50/share row plus a conflicting F10 successor
# 0.55/share row, a genuine warehouse-noise conflict OUTSIDE both windows.
def _row(action_id: str, amount: str, *, announced: str | None, ex: date | None) -> dict:
    ann = (
        datetime.fromisoformat(announced + "T08:00:00+00:00")
        if announced
        else None
    )
    return {
        "corporate_action_id": action_id,
        "security_id": "security-002294",
        "listing_id": "listing-002294",
        "action_type": "CASH_DIVIDEND",
        "action_status": "IMPLEMENTED",
        "ex_date": ex,
        "announced_at": ann,
        "knowledge_from": ann,
        "terms": {
            "CASH_AMOUNT_PER_SHARE": {
                "amount_per_share": amount,
                "currency": "CNY",
            }
        },
        "source_record_id": "src-" + action_id,
    }


def _full_window() -> frozenset[str]:
    # The venue open calendar weekdays 2026-08-27 .. 2026-11-27 inclusive -
    # validation is by membership, not ordinality; weekday coverage of the
    # true signed edges is the honest window shape.
    days = []
    cur = date(2026, 8, 27)
    end = date(2026, 11, 27)
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        cur += timedelta(days=1)
    return frozenset(days)


def test_out_of_window_conflict_excluded_from_validation():
    """002294's May-26 multiplicity is certainly outside the 61-session window
    (before even the first anchor) - excluded from validation entirely."""
    rows = [
        _row("ca-orig-550", "5.50", announced="2026-05-20", ex=date(2026, 5, 26)),
        _row("ca-f10-055", "0.55", announced="2026-05-20", ex=date(2026, 5, 26)),
        _row("ca-f10-055-restated", "0.55", announced="2026-05-20", ex=date(2026, 5, 26)),
    ]
    defect = action_rows_projectable(rows, identity=IDENTITY, effective_window=_full_window())
    assert defect is None, defect


def test_out_of_window_conflict_not_projected():
    """The same rows project nothing into the panel feature rows."""
    rows = [
        _row("ca-orig-550", "5.50", announced="2026-05-20", ex=date(2026, 5, 26)),
        _row("ca-f10-055", "0.55", announced="2026-05-20", ex=date(2026, 5, 26)),
    ]
    projected = project_raw_action_rows(rows, identity=IDENTITY, effective_window=_full_window())
    assert projected == (), projected


def test_in_window_conflict_still_hard_refusal():
    """A same-date multiplicity INSIDE the window is a hard refusal - the
    boundary semantics never weaken for real in-window conflicts."""
    rows = [
        _row("ca-a", "5.50", announced="2026-10-20", ex=date(2026, 11, 3)),
        _row("ca-b", "0.55", announced="2026-10-20", ex=date(2026, 11, 3)),
    ]
    defect = action_rows_projectable(rows, identity=IDENTITY, effective_window=_full_window())
    assert defect is not None
    assert "multiplicity" in defect


def test_in_window_single_row_projects():
    rows = [_row("ca-in", "0.50", announced="2026-10-20", ex=date(2026, 11, 3))]
    defect = action_rows_projectable(rows, identity=IDENTITY, effective_window=_full_window())
    assert defect is None, defect
    projected = project_raw_action_rows(rows, identity=IDENTITY, effective_window=_full_window())
    assert len(projected) == 1
    assert projected[0]["effective_date"] == "2026-11-03"
    assert projected[0]["known_at"] == "2026-10-20"


def test_unlocatable_row_never_excludable():
    """A row whose effective date cannot be located in or out of the window
    keeps full validation - never silently excluded as out-of-window."""
    rows = [
        _row("ca-no-ex", "0.50", announced="2026-05-20", ex=None),
    ]
    defect = action_rows_projectable(rows, identity=IDENTITY, effective_window=_full_window())
    assert defect is not None
    assert "lacks ex_date" in defect


def test_no_window_preserves_full_history_validation():
    """Without a window the original full-history validation stands - the
    May-26 conflict fails exactly as before the fix."""
    rows = [
        _row("ca-orig-550", "5.50", announced="2026-05-20", ex=date(2026, 5, 26)),
        _row("ca-f10-055", "0.55", announced="2026-05-20", ex=date(2026, 5, 26)),
    ]
    defect = action_rows_projectable(rows, identity=IDENTITY)
    assert defect is not None
    assert "multiplicity" in defect


def test_first_anchor_edge_in_window():
    """The first anchor session itself (2026-08-27) is IN the returns window -
    an action effective there is in-window and validates fully."""
    rows = [_row("ca-anchor", "0.30", announced="2026-08-20", ex=date(2026, 8, 27))]
    defect = action_rows_projectable(rows, identity=IDENTITY, effective_window=_full_window())
    assert defect is None, defect
    projected = project_raw_action_rows(rows, identity=IDENTITY, effective_window=_full_window())
    assert len(projected) == 1
