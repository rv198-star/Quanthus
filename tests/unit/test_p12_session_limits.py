"""FR-IR-B1/B2/B3 counter-case probes (formal-runner-rework-dev1-succ6-r1).

The five SESSION-LIMIT-CONTRACT-PROBE counter-cases and the two
CLOCK-EVIDENCE-PROBE counter-cases from the independent audit
(2de37ae4) are reproduced here against the reworked H1 projection and
the production assembly: each formerly-violating behaviour must now fail
closed / keep NULL / select correctly, and the positive controls must
stay green.  Driven at the projection layer plus one end-to-end envelope
inspection so the real read path is covered, never a mock.
"""

from __future__ import annotations

import shutil
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from quanthus.p12_history.session_limits import (
    prev_open_session,
    project_session_limits,
    select_regime,
)

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 20)
CUTOFF = datetime(2026, 11, 20, 22, 30, tzinfo=TZ)

D18 = date(2026, 11, 18)
D19 = date(2026, 11, 19)
D20 = date(2026, 11, 20)


def _bar(day, close, *, can_buy=True, is_tradable=True, reason=""):
    return {
        "session_date": day.isoformat(),
        "close_price": str(close),
        "can_buy": can_buy,
        "is_tradable": is_tradable,
        "tradability_reason": reason,
    }


def _regime(ratio=0.1, *, eff_from="2026-01-01T00:00:00Z", eff_to=None,
            status="normal", ipo="normal", priority=None, knowledge=None):
    row = {
        "venue_id": "SSE",
        "board_code": "main",
        "security_status": status,
        "ipo_phase": ipo,
        "listing_id": "listing-600000",
        "upper_limit_ratio": ratio,
        "lower_limit_ratio": ratio,
        "reference_price_method": "prev_close",
        "effective_from": eff_from,
        "effective_to": eff_to,
    }
    if priority is not None:
        row["priority"] = priority
    if knowledge is not None:
        row["knowledge_from"] = knowledge
    return row


# ---------------------------------------------------------------------------
# case 1: calendar adjacency gap - a non-adjacent close never substitutes
# ---------------------------------------------------------------------------


def test_calendar_adjacency_gap_null_not_substituted():
    """Bars carry 11-18 then 11-20; the calendar-adjacent previous open
    session for 11-20 is 11-19 (absent).  The projected 11-20 row keeps NULL
    prices with the named prior_close_unproven rejection - never the 11-18
    close the original candidate silently substituted."""
    calendar = [D18, D19, D20]
    bars = [_bar(D18, "10.00"), _bar(D20, "10.50")]
    rows, evidence = project_session_limits(
        calendar_days=calendar,
        bars=bars,
        regimes=[_regime()],
        decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_price"] is None
    assert row20["lower_limit_price"] is None
    assert row20["derivation"]["rejection"] == "prior_close_unproven"
    assert row20["derivation"]["reference_session"] == "2026-11-19"
    assert any(
        r["rejection"] == "prior_close_unproven" and r["session_date"] == "2026-11-20"
        for r in evidence["rejections"]
    )
    # the 11-18 row itself has no prior open session within the calendar
    # window start - also NULL, never a self-proof.
    row18 = next(r for r in rows if r["session_date"] == "2026-11-18")
    assert row18["upper_limit_price"] is None


def test_calendar_adjacency_positive_control():
    """With 11-19 present, 11-20 binds exactly that close."""
    calendar = [D18, D19, D20]
    bars = [_bar(D18, "10.00"), _bar(D19, "10.20"), _bar(D20, "10.50")]
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    # 10.20 * 1.1 = 11.22 exactly at tick precision
    assert row20["upper_limit_price"] == "11.22"
    assert row20["lower_limit_price"] == "9.18"
    assert row20["derivation"]["reference_session"] == "2026-11-19"
    assert row20["derivation"]["rejection"] is None


# ---------------------------------------------------------------------------
# case 2: first bar without prior close + precision
# ---------------------------------------------------------------------------


def test_first_bar_no_prior_close_never_self_proven_and_tick_precision():
    """The first bar in the delivery has no proven prior close: NULL with a
    named rejection, never the same-bar close.  Where a prior close IS
    proven, the price is round(close*(1+ratio),2) half-up - 10.005*1.1 is
    11.01, not 11.0055."""
    calendar = [D18, D19, D20]
    bars = [_bar(D19, "10.005"), _bar(D20, "10.30")]
    rows, evidence = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row19 = next(r for r in rows if r["session_date"] == "2026-11-19")
    # the adjacent previous open session of 11-19 is 11-18, whose bar is
    # absent here - NULL, never the same-bar 10.005.
    assert row19["upper_limit_price"] is None
    assert row19["derivation"]["rejection"] == "prior_close_unproven"
    # positive precision control on the same shape: with the 11-18 close
    # proven at 10.005, the 11-19 upper is round(10.005*1.1,2) = 11.01.
    bars2 = [_bar(D18, "10.005"), _bar(D19, "10.10"), _bar(D20, "10.30")]
    rows2, _ = project_session_limits(
        calendar_days=calendar, bars=bars2, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row19b = next(r for r in rows2 if r["session_date"] == "2026-11-19")
    assert row19b["upper_limit_price"] == "11.01"
    assert row19b["lower_limit_price"] == "9.00"
    # percent fields carry the regime ratio at simple precision text
    assert row19b["upper_limit_pct"] == "10.0"


# ---------------------------------------------------------------------------
# case 3: expired regime never wins over the valid one
# ---------------------------------------------------------------------------


def test_expired_regime_never_wins_by_position():
    """An expired 20% regime listed first must not beat the valid 10%
    regime: effective interval, status, ipo phase and priority all
    participate in the selection."""
    calendar = [D18, D19, D20]
    bars = [_bar(D18, "10.00"), _bar(D19, "10.10"), _bar(D20, "10.30")]
    expired = _regime(0.2, eff_from="2025-01-01T00:00:00Z", eff_to="2026-01-01T00:00:00Z")
    valid = _regime(0.1, eff_from="2026-01-01T00:00:00Z", eff_to=None)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[expired, valid], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_pct"] == "10.0"
    # reference close for 11-20 is the 11-19 close 10.10: upper 11.11
    assert row20["upper_limit_price"] == "11.11"
    assert row20["derivation"]["regime"]["security_status"] == "normal"


def test_priority_participates_in_selection():
    """Two applicable rows resolve by declared priority before uniqueness.

    Authority direction (tradability_state.py ORDER BY priority ASC NULLS
    LAST; base24_p6_purpose.py min + REGIME_PRIORITY_CONFLICT): the smaller
    declared value names the more specific rule and wins.  Here the
    priority=1 row carries the 20% band and must beat the priority=2 10%
    row; the reverse direction was the FR-IR-B1-D1 deviation."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    specific = _regime(0.2, priority=1)
    general = _regime(0.1, priority=2)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[specific, general], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_pct"] == "20.0"
    assert row20["derivation"]["regime"]["priority"] == 1
    assert row20["derivation"]["regime_selection"]["priority_selected"] == 1


def test_missing_priority_loses_to_valued_row():
    """A row without a declared priority ranks NULLS LAST - the worst
    candidate - so it loses to any valued row.  Even the coarsest valued
    number (60, the base-row value in the warehouse oracle) beats a missing
    priority; missing never wins by default."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    no_priority = _regime(0.2)  # helper omits the priority key entirely
    valued_coarse = _regime(0.1, priority=60)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[no_priority, valued_coarse], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_pct"] == "10.0"
    assert row20["derivation"]["regime"]["priority"] == 60
    assert row20["derivation"]["regime_selection"]["priority_selected"] == 60


def test_null_priority_tie_still_conflicts():
    """Two distinct rows that both lack a declared priority tie at the
    NULLS-LAST worst rank; content-distinct ties are a named conflict,
    never a silent pick - the dedup/conflict logic is rank-agnostic."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    a = _regime(0.1)
    b = _regime(0.2)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[a, b], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_price"] is None
    assert row20["derivation"]["rejection"] == "regime_conflict"
    assert row20["derivation"]["regime"] is None


def test_invalid_priority_is_nulls_last_worst():
    """An unparseable priority value is as absent as a missing one - it
    ranks NULLS LAST and loses to any valued row; a lone invalid value
    still yields its row with priority_selected NULL in evidence."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    invalid = _regime(0.2, priority="not-a-number")
    valued = _regime(0.1, priority=2)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[invalid, valued], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_pct"] == "10.0"
    assert row20["derivation"]["regime"]["priority"] == 2

    rows2, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[invalid], decision_cutoff=CUTOFF,
    )
    row20b = next(r for r in rows2 if r["session_date"] == "2026-11-20")
    assert row20b["upper_limit_pct"] == "20.0"
    assert row20b["derivation"]["regime_selection"]["priority_selected"] is None


# ---------------------------------------------------------------------------
# case 4: conflicting regimes - named rejection, never a silent pick
# ---------------------------------------------------------------------------


def test_conflicting_regimes_named_rejection():
    """Two distinct applicable regimes at the same priority are a conflict:
    NULL prices with regime_conflict, never one silently selected."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    a = _regime(0.1, priority=2)
    b = _regime(0.2, priority=2)
    rows, evidence = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[a, b], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_price"] is None
    assert row20["derivation"]["rejection"] == "regime_conflict"
    assert row20["derivation"]["regime"] is None
    assert any(r["rejection"] == "regime_conflict" for r in evidence["rejections"])


def test_identical_regime_replicas_collapse():
    """Byte-equivalent replicas are not a conflict - they fold to one winner."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    a = _regime(0.1)
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[dict(a), dict(a)], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    # reference close for 11-20 is the 11-19 close 10.00: upper 11.00
    assert row20["upper_limit_price"] == "11.00"


# ---------------------------------------------------------------------------
# case 5: missing state stays NULL, proven buy-ban keeps its reason
# ---------------------------------------------------------------------------


def test_missing_tradability_state_null_not_false():
    """Absent can_buy/is_tradable evidence leaves both NULL - never an
    explicit False; missing evidence is not a definitive negative fact.
    entry_policy_allows is distinct from executability evidence."""
    calendar = [D19, D20]
    bars = [
        {"session_date": D19.isoformat(), "close_price": "10.00",
         "can_buy": None, "is_tradable": None, "tradability_reason": ""},
        {"session_date": D20.isoformat(), "close_price": "10.10",
         "can_buy": None, "is_tradable": None, "tradability_reason": ""},
    ]
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["entry_policy_allows"] is None
    assert row20["is_executable"] is None
    assert row20["derivation"]["state_evidence"]["state_missing"] is True


def test_proven_buy_ban_false_with_reason():
    """A proven buy ban surfaces False WITH its source reason preserved -
    distinct from missing evidence."""
    calendar = [D19, D20]
    bars = [
        _bar(D19, "10.00", can_buy=False, is_tradable=True, reason="SUSPENDED_BUY"),
        _bar(D20, "10.10", can_buy=False, is_tradable=True, reason="SUSPENDED_BUY"),
    ]
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["entry_policy_allows"] is False
    assert row20["is_executable"] is False
    assert row20["derivation"]["state_evidence"]["tradability_reason"] == "SUSPENDED_BUY"


def test_normal_state_positive_control():
    """Ordinary tradable rows qualify on both facts."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    rows, _ = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[_regime()], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["entry_policy_allows"] is True
    assert row20["is_executable"] is True


def test_no_regime_rows_empty_list_no_invented_band():
    rows, evidence = project_session_limits(
        calendar_days=[D19, D20], bars=[_bar(D19, "10.00"), _bar(D20, "10.10")],
        regimes=[], decision_cutoff=CUTOFF,
    )
    assert rows == []
    assert evidence["rejections"] == []


def test_regime_knowledge_clock_participates():
    """A regime row whose knowledge clock post-dates the decision cutoff is
    dropped as not yet knowable; with no other applicable row the session
    falls to the named no_applicable_regime rejection."""
    calendar = [D19, D20]
    bars = [_bar(D19, "10.00"), _bar(D20, "10.10")]
    future = _regime(0.1, knowledge="2026-11-20T23:00:00+08:00")
    rows, evidence = project_session_limits(
        calendar_days=calendar, bars=bars, regimes=[future], decision_cutoff=CUTOFF,
    )
    row20 = next(r for r in rows if r["session_date"] == "2026-11-20")
    assert row20["upper_limit_price"] is None
    assert row20["derivation"]["rejection"] == "no_applicable_regime"
    assert row20["derivation"]["regime_selection"]["unknowable_dropped"] == 1


# ---------------------------------------------------------------------------
# end-to-end envelope inspection: the real read path projects the rows
# ---------------------------------------------------------------------------


def test_envelope_projects_session_rows_and_preserves_regime(tmp_path):
    """The real H1 read path carries per-session rows inside limits[] (never
    regime-shaped rows), preserves the originals verbatim under
    listing_regime, and keeps the frozen 61-session delivery window."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T

    built = T.make_injection(tmp_path, T.MD, trend=False)
    env = built["injection"]["raw_history"]
    sec = env["securities"][0]
    assert len(sec["bars"]) == 61
    limits = sec["limits"]
    assert limits, "session rows must be projected"
    assert all("session_date" in row for row in limits)
    assert all("upper_limit_ratio" not in row for row in limits)
    assert sec.get("listing_regime"), "original regime rows preserved verbatim"
    regime_row = sec["listing_regime"][0]
    assert "upper_limit_ratio" in regime_row
    # the projected row carries the derivation provenance
    sample = limits[-1]
    assert sample["derivation"]["kind"] == "h1_session_qualification_projection"
    assert sample["derivation"]["reference_session"]
    assert sample["upper_limit_price"] is not None
    assert len(sample["upper_limit_price"].split(".")[-1]) <= 2


# ---------------------------------------------------------------------------
# B2 clock evidence probes
# ---------------------------------------------------------------------------


def test_b2_source_available_binds_signal_row_not_calendar(tmp_path):
    """The calendar knowledge stamp is never adopted as signal availability:
    source_available_at comes from the signal bar own knowledge_from."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = built["injection"]
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    from quanthus.p12_daily.rule_runner import RunnerRequest

    class FakeSnap:
        market_date = T.MD
        package_id = "core-2026-11-20"
        core_manifest_sha256 = "sha256:" + "1" * 64

    req = RunnerRequest(
        snapshot=FakeSnap(), next_session=T.NEXT_SESSION, holdings=(), pending_securities=(),
        published_at=T.RUN_MOMENT, run_id="b2probe", decision_cutoff=T.CUTOFF,
        raw_history=injection["raw_history"],
    )
    objects = runner._build_run_objects(req)
    clock = objects["source_policy"].clock
    # fixture bars knowledge_from: 08:00 UTC on the signal day
    assert clock.source_available_at == datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
    # and crucially NOT the calendar-row knowledge cutoff value when they differ
    sec = injection["raw_history"]["securities"][0]
    cal_value = (sec.get("knowledge_cutoff_by_date") or {}).get("2026-11-20")
    bar_value = next(
        b for b in sec["bars"] if str(b.get("session_date"))[:10] == "2026-11-20"
    ).get("knowledge_from")
    if cal_value != bar_value:
        assert clock.source_available_at.isoformat() != cal_value


def test_b2_missing_signal_row_named_block_never_close_substitute(tmp_path):
    """No qualified same-batch signal row -> a named block; the 15:00 close
    is never promoted into availability evidence."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    from quanthus.shared.fact_contracts import FactError

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = built["injection"]
    env = dict(injection["raw_history"])
    # strip the signal-day bars from every security
    stripped = []
    for sec in env["securities"]:
        sec2 = dict(sec)
        sec2["bars"] = [
            b for b in sec["bars"]
            if str(b.get("session_date"))[:10] != T.MD.isoformat()
        ]
        stripped.append(sec2)
    env["securities"] = stripped
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    from quanthus.p12_daily.rule_runner import RunnerRequest

    class FakeSnap:
        market_date = T.MD
        package_id = "core-2026-11-20"
        core_manifest_sha256 = "sha256:" + "1" * 64

    req = RunnerRequest(
        snapshot=FakeSnap(), next_session=T.NEXT_SESSION, holdings=(), pending_securities=(),
        published_at=T.RUN_MOMENT, run_id="b2probe2", decision_cutoff=T.CUTOFF,
        raw_history=env,
    )
    with pytest.raises(FactError) as exc:
        runner._build_run_objects(req)
    assert "signal row" in str(exc.value)
    assert "15:00" not in str(exc.value)


# ---------------------------------------------------------------------------
# B3 intake triple probes
# ---------------------------------------------------------------------------


def test_b3_intake_triple_distinct_ordered_from_member_evidence(tmp_path):
    """FR-IR-B3 ruling-compliant event sources: received_at is the batch
    intake reception event (source_map_binding.batch_intake_at), first_read
    is the earliest member read event (read_started_at), verified is the
    latest verification finish (hash_finished_at) - distinct, ordered, and
    verified precedes the evaluation instants."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = built["injection"]
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    received, first_read, verified = runner._intake_clock_triple()
    binding = injection["source_map_binding"]
    assert binding.get("batch_intake_at"), "reception event must be stamped"
    consumption = injection["coverage"]["member_consumption"]
    run_read_at = consumption.get("run_read_at")
    members = [m for m in consumption["members"] if m.get("status") == "READ"]
    starts = sorted(m["read_started_at"] for m in members if m.get("read_started_at"))
    finishes = sorted(m["hash_finished_at"] for m in members if m.get("hash_finished_at"))
    assert starts and finishes, "per-member read/finish events must be carried"
    assert first_read.isoformat().replace("+00:00", "Z") == starts[0]
    assert verified.isoformat().replace("+00:00", "Z") == finishes[-1]
    assert received <= first_read <= verified
    assert verified < datetime.combine(T.MD, time(22, 30), TZ)
    # the events are distinct instants, never one value filling three slots
    assert len({received, first_read, verified}) == 3
    # job-start read_at keeps its own pre-read role, never promoted into reception
    assert run_read_at != finishes[-1]


def test_b3_received_is_reception_not_job_start(tmp_path):
    """received_at binds the batch_intake_at reception evidence; the
    job-start observation keeps its own pre-read role and is never promoted
    into reception."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = built["injection"]
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    received, first_read, verified = runner._intake_clock_triple()
    intake_raw = injection["source_map_binding"]["batch_intake_at"]
    expected = datetime.fromisoformat(
        intake_raw[:-1] + "+00:00" if intake_raw.endswith("Z") else intake_raw
    )
    assert received == expected
    assert injection.get("read_at")
    assert received <= first_read


def test_b3_missing_batch_intake_blocks_honestly(tmp_path):
    """An injection without the reception event fails closed - never the
    job-start observation substituting for reception."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    from quanthus.shared.fact_contracts import FactError

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = dict(built["injection"])
    binding = dict(injection["source_map_binding"])
    binding.pop("batch_intake_at", None)
    injection["source_map_binding"] = binding
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    with pytest.raises(FactError) as exc:
        runner._intake_clock_triple()
    assert "batch_intake_at" in str(exc.value)


def test_b3_missing_verify_evidence_blocks_honestly(tmp_path):
    """Consumed members without verify evidence fail closed - never one
    value filling the three slots."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    from quanthus.shared.fact_contracts import FactError

    built = T.make_injection(tmp_path, T.MD, trend=False)
    injection = dict(built["injection"])
    coverage = dict(injection["coverage"])
    consumption = dict(coverage["member_consumption"])
    members = [dict(m) for m in consumption["members"]]
    for row in members:
        if row.get("status") == "READ":
            row["verify_at"] = None
            row["read_started_at"] = None
            break
    consumption["members"] = members
    coverage["member_consumption"] = consumption
    injection["coverage"] = coverage
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=injection, repo_root=Path(__file__).resolve().parents[2])
    with pytest.raises(FactError) as exc:
        runner._intake_clock_triple()
    assert "read/verification events" in str(exc.value) or "verification evidence" in str(exc.value)

