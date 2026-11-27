"""Session-limit explicit projection inside the H1 layer (FR-IR-B1).

Round formal-runner-rework-dev1-succ6-r1.  Pure projection over already-read
rows: venue calendar, delivered bars, regime/tradability members.  The
envelope keeps raw transport bytes verbatim; no consumer-side rewrite exists.

Contract (P11 use disposition c6bda081 + rework ruling 4c68c791):
- reference close: the venue calendar adjacent previous open session close.
  Missing proof stays NULL with a named rejection - never a non-adjacent
  substitute, never the same bar close as self-proof.
- regime selection: unique applicable regime by effective interval, security
  status, ipo phase, priority and knowledge time.  Zero applicable or
  non-unique winner is a named rejection.
- entry_policy_allows and is_executable each take their own evidence; missing
  state stays NULL (never explicit False); a proven buy ban keeps its reason.
- precision: round(previous_close * (1 +/- ratio), 2) half-up.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def _iso_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _parse_ts(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _decimal_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except Exception:
        return None
    return parsed if parsed.is_finite() else None


def _round_tick(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def prev_open_session(calendar_days, day):
    """The venue calendar adjacent previous open session strictly before day."""
    earlier = [d for d in calendar_days if d < day]
    return max(earlier) if earlier else None


def _regime_knowable(regime, decision_cutoff):
    """Whether the regime row was knowable at the cutoff when a clock exists.

    None means the source carries no knowledge clock column at all -
    knowability cannot be judged for any row and is named in evidence,
    never silently assumed.
    """
    if "knowledge_from" not in regime:
        return None
    raw = regime.get("knowledge_from")
    if raw in (None, ""):
        # Explicitly no knowledge clock on the row: ordinary static source
        # knowledge, never a secret future fact.
        return True
    instant = _parse_ts(raw)
    if instant is None or decision_cutoff is None:
        return True
    return instant <= decision_cutoff


def select_regime(regimes, day, *, decision_cutoff=None):
    """Select the unique applicable regime for one session day.

    Returns (regime, rejection, evidence); regime is None with a named
    rejection when zero rows apply or the winner is not unique.
    """
    applicable = []
    evidence = {
        "regime_row_count": len(regimes),
        "knowledge_clock_column": any("knowledge_from" in r for r in regimes),
    }
    unknowable = 0
    for row in regimes:
        eff_from = _parse_ts(row.get("effective_from"))
        eff_to = _parse_ts(row.get("effective_to"))
        if eff_from is not None and eff_from.date() > day:
            continue
        if eff_to is not None and eff_to.date() <= day:
            continue
        knowable = _regime_knowable(row, decision_cutoff)
        if knowable is False:
            unknowable += 1
            continue
        applicable.append(row)
    evidence["effective_applicable"] = len(applicable)
    evidence["unknowable_dropped"] = unknowable
    if not applicable:
        return None, "no_applicable_regime", evidence

    def _priority_key(row):
        # Authority direction (tradability_state.py ORDER BY priority ASC
        # NULLS LAST; base24_p6_purpose.py min + REGIME_PRIORITY_CONFLICT):
        # the smaller declared value wins - it names the more specific rule.
        # Missing or unparseable values never win by default: they rank as
        # the worst candidate, the pure-Python equivalent of NULLS LAST, so
        # they only survive when no valued row applies; ties at that rank
        # still collapse or conflict by content exactly like valued ties.
        raw = row.get("priority")
        if raw is None or isinstance(raw, bool):
            return (1, 0)
        try:
            return (0, int(raw))
        except (TypeError, ValueError):
            return (1, 0)

    best_key = min(_priority_key(row) for row in applicable)
    winners = [row for row in applicable if _priority_key(row) == best_key]
    distinct = {}
    for row in winners:
        key = (
            str(row.get("upper_limit_ratio")),
            str(row.get("lower_limit_ratio")),
            str(row.get("security_status") or ""),
            str(row.get("ipo_phase") or ""),
            str(row.get("reference_price_method") or ""),
        )
        distinct.setdefault(key, row)
    evidence["priority_selected"] = best_key[1] if best_key[0] == 0 else None
    evidence["distinct_winners"] = len(distinct)
    if len(distinct) != 1:
        return None, "regime_conflict", evidence
    return next(iter(distinct.values())), None, evidence


def project_session_limits(*, calendar_days, bars, regimes, decision_cutoff=None):
    """Project per-session LimitFacts rows for one listing.

    Returns (rows, projection_evidence).  A listing with no regime rows at
    all keeps its empty list - no invented default band.
    """
    evidence = {
        "projection": "quanthus.p12_history.session-limits.v1",
        "rejections": [],
    }
    if not regimes:
        return [], evidence
    ordered = sorted(
        (b for b in bars if _iso_date(b.get("session_date")) is not None),
        key=lambda b: str(b["session_date"]),
    )
    close_by_day = {}
    for bar in ordered:
        day = _iso_date(bar.get("session_date"))
        close = _decimal_or_none(bar.get("close_price"))
        if day is not None and close is not None:
            close_by_day[day] = close
    calendar_sorted = sorted(set(calendar_days))
    rows = []
    for bar in ordered:
        day = _iso_date(bar.get("session_date"))
        rejection = None
        # 1. calendar-adjacent previous open session for the same venue.
        prev_day = prev_open_session(calendar_sorted, day)
        ref_close = None
        if prev_day is None:
            rejection = "no_prior_open_session_on_calendar"
        else:
            ref_close = close_by_day.get(prev_day)
            if ref_close is None:
                rejection = "prior_close_unproven"
        # 2. unique valid, knowable regime.
        regime, regime_rejection, regime_evidence = select_regime(
            regimes, day, decision_cutoff=decision_cutoff
        )
        if regime_rejection is not None and rejection is None:
            rejection = regime_rejection
        # 3. state evidence each on its own.
        can_buy = bar.get("can_buy")
        is_tradable = bar.get("is_tradable")
        state_missing = can_buy is None and is_tradable is None
        tradability_reason = bar.get("tradability_reason") or None
        upper_price = lower_price = None
        upper_ratio = lower_ratio = None
        if regime is not None and ref_close is not None:
            upper_ratio = _decimal_or_none(regime.get("upper_limit_ratio"))
            lower_ratio = _decimal_or_none(regime.get("lower_limit_ratio"))
            if upper_ratio is not None and lower_ratio is not None:
                upper_price = _round_tick(ref_close * (Decimal("1") + upper_ratio))
                lower_price = _round_tick(ref_close * (Decimal("1") - lower_ratio))
            elif rejection is None:
                rejection = "regime_ratio_missing"
        # entry_policy_allows: the policy qualification requires the unique
        # valid regime AND state evidence not prohibiting the buy; missing
        # state stays NULL, a proven buy ban is False with its source reason.
        if regime is None:
            entry_allows = None
        elif can_buy is False:
            entry_allows = False
        elif can_buy is True:
            entry_allows = True
        else:
            entry_allows = None
        # is_executable: can_buy AND is_tradable per each fact own evidence;
        # any missing input leaves NULL.
        if can_buy is None or is_tradable is None:
            is_executable = None
        else:
            is_executable = bool(can_buy) and bool(is_tradable)
        if upper_ratio is not None:
            pct_upper = str(upper_ratio * 100)
            pct_lower = str(lower_ratio * 100)
        else:
            pct_upper = pct_lower = None
        row = {
            "session_date": day.isoformat(),
            "entry_policy_allows": entry_allows,
            "is_executable": is_executable,
            "upper_limit_pct": pct_upper,
            "lower_limit_pct": pct_lower,
            "upper_limit_price": str(upper_price) if upper_price is not None else None,
            "lower_limit_price": str(lower_price) if lower_price is not None else None,
            "derivation": {
                "kind": "h1_session_qualification_projection",
                "reference_session": prev_day.isoformat() if prev_day else None,
                "reference_close": str(ref_close) if ref_close is not None else None,
                "regime": (
                    {
                        "effective_from": regime.get("effective_from"),
                        "effective_to": regime.get("effective_to"),
                        "security_status": regime.get("security_status"),
                        "ipo_phase": regime.get("ipo_phase"),
                        "priority": regime.get("priority"),
                        "reference_price_method": regime.get("reference_price_method"),
                        "upper_limit_ratio": str(regime.get("upper_limit_ratio")),
                        "lower_limit_ratio": str(regime.get("lower_limit_ratio")),
                    }
                    if regime is not None
                    else None
                ),
                "rejection": rejection,
                "state_evidence": {
                    "can_buy": can_buy,
                    "is_tradable": is_tradable,
                    "state_missing": state_missing,
                    "tradability_reason": tradability_reason,
                },
                "regime_selection": regime_evidence,
            },
        }
        if rejection is not None:
            evidence["rejections"].append(
                {"session_date": day.isoformat(), "rejection": rejection}
            )
        rows.append(row)
    return rows, evidence
