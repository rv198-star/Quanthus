"""Independent daily fact cards and cutoff references for sentiment evaluation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .evaluation import freeze_json

BJT = ZoneInfo("Asia/Shanghai")
BENCHMARK = "000300.SH"
OBJECTS = (
    BENCHMARK,
    "512480",
    "515880",
    "515030",
    "515790",
    "159992",
    "518880",
    "512400",
    "510880",
)
DIAGNOSTIC_DAYS = frozenset(date(2026, 11, day) for day in (24, 25, 26, 27))


@dataclass(frozen=True)
class DailyClose:
    instrument: str
    session: date
    close: Decimal
    available_at: datetime


def _aware(clock: datetime) -> None:
    if clock.utcoffset() is None:
        raise ValueError("EVALUATION_CLOCK_REQUIRES_ZONE")


def _close_at(session: date) -> datetime:
    return datetime.combine(session, time(15), BJT)


def decision_cutoffs(signal: date, result: date) -> tuple[datetime, ...]:
    return (
        datetime.combine(signal, time(22, 30), BJT),
        datetime.combine(result, time(8), BJT),
        datetime.combine(result, time(9, 5), BJT),
    )


def _calendar(sessions: Iterable[date]) -> tuple[date, ...]:
    calendar = tuple(sessions)
    if not calendar or sorted(set(calendar)) != list(calendar):
        raise ValueError("EVALUATION_CALENDAR_UNORDERED")
    return calendar


def _visible(
    closes: Iterable[DailyClose],
    cutoff: datetime,
    last_session: date,
) -> dict[tuple[str, date], Decimal]:
    _aware(cutoff)
    rows: dict[tuple[str, date], Decimal] = {}
    for row in closes:
        if row.instrument not in OBJECTS or row.session > last_session:
            continue
        _aware(row.available_at)
        if row.available_at > cutoff or _close_at(row.session) > cutoff:
            continue
        if not row.close.is_finite() or row.close <= 0:
            raise ValueError("EVALUATION_CLOSE_INVALID")
        key = row.instrument, row.session
        if key in rows and rows[key] != row.close:
            raise ValueError("EVALUATION_CLOSE_CONFLICT")
        rows[key] = row.close
    return rows


def _return(
    close: dict[tuple[str, date], Decimal], instrument: str, previous: date, session: date
) -> Decimal | None:
    before, after = close.get((instrument, previous)), close.get((instrument, session))
    return None if before is None or after is None else after / before - 1


def _excess(
    close: dict[tuple[str, date], Decimal], instrument: str, previous: date, session: date
) -> Decimal | None:
    own = _return(close, instrument, previous, session)
    if instrument == BENCHMARK or own is None:
        return own
    broad = _return(close, BENCHMARK, previous, session)
    return None if broad is None else own - broad


def _side(value: Decimal | None, instrument: str) -> str | None:
    if value is None:
        return None
    if abs(value) < (Decimal(".003") if instrument == BENCHMARK else Decimal(".005")):
        return "NEUTRAL"
    return "TAILWIND" if value > 0 else "HEADWIND"


def _strength(score: Decimal | None) -> int | None:
    if score is None:
        return None
    return sum(abs(score) >= boundary for boundary in (Decimal(".5"), Decimal(1), Decimal(2)))


def _fact_fields(
    observed: dict[tuple[str, date], Decimal],
    instrument: str,
    history: tuple[date, ...],
    result: date,
    history_returns: Mapping[tuple[str, date], Decimal],
) -> dict[str, Any]:
    current = _excess(observed, instrument, history[-1], result)
    recent = []
    for left, right in zip(history[:-1], history[1:], strict=True):
        own = _return(observed, instrument, left, right)
        if own is not None:
            own = history_returns.get((instrument, right), own)
        if instrument == BENCHMARK or own is None:
            recent.append(own)
            continue
        broad = _return(observed, BENCHMARK, left, right)
        recent.append(
            None if broad is None else own - history_returns.get((BENCHMARK, right), broad)
        )
    values = [number for number in recent if number is not None]
    score = None
    if current is not None and len(values) == 20:
        mean = sum(values, Decimal(0)) / 20
        variance = sum(((value - mean) ** 2 for value in values), Decimal(0)) / 20
        if variance:
            score = current / variance.sqrt()
    return {
        "object": instrument,
        "return": None if current is None else str(current),
        "direction": _side(current, instrument),
        "volatility_score": None if score is None else str(score),
        "strength": _strength(score),
        "history_returns": len(values),
        "prior_market_reaction": "NOT_EVALUATED_DAILY_ONLY",
        "three_day_retention": "NOT_EVALUATED_T1_ONLY",
    }


def freeze_fact_cards(
    path: Path,
    sessions: Iterable[date],
    closes: Iterable[DailyClose],
    signal_days: Iterable[date],
    as_of: datetime,
    *,
    diagnostic: bool = True,
    history_returns: Mapping[tuple[str, date], Decimal] | None = None,
) -> str:
    """Build fact cards using closes and optional qualified historical return fractions."""
    if history_returns and (
        not diagnostic or any(not value.is_finite() for value in history_returns.values())
    ):
        raise ValueError("EVALUATION_DIAGNOSTIC_HISTORY_RETURNS_INVALID")
    supplied_history = history_returns or {}
    calendar = _calendar(sessions)
    days = sorted(set(signal_days))
    # An early 11-24 receipt belongs to that result session and uses 11-23 close.
    first_result = date(2026, 11, 24)
    preceding_signal = date(2026, 11, 23)
    early = (
        preceding_signal in calendar
        and calendar.index(preceding_signal) + 1 < len(calendar)
        and calendar[calendar.index(preceding_signal) + 1] == first_result
    )
    admitted = DIAGNOSTIC_DAYS | ({preceding_signal} if early else set())
    if not days or (diagnostic and not set(days) <= admitted):
        raise ValueError("EVALUATION_SIGNAL_DAY_OUTSIDE_PARTITION")
    snapshot = tuple(closes)
    output = []
    with localcontext() as context:
        context.prec = 40
        for signal in days:
            pos = calendar.index(signal)
            if pos + 1 >= len(calendar):
                raise ValueError("EVALUATION_T1_SESSION_UNAVAILABLE")
            result = calendar[pos + 1]
            bounded = _visible(snapshot, as_of, result)
            history = calendar[max(0, pos - 20) : pos + 1]
            cards = [
                _fact_fields(bounded, instrument, history, result, supplied_history)
                for instrument in OBJECTS
            ]
            scores = [
                abs(Decimal(card["volatility_score"]))
                for card in cards
                if card["volatility_score"] is not None
            ]
            for card in cards:
                value = card["volatility_score"]
                card["rank"] = None
                if value is not None and len(scores) >= 2:
                    score = abs(Decimal(value))
                    # Midranks keep the expected rank (n+1)/2 in tied groups.
                    card["rank"] = (
                        1
                        + sum(v > score for v in scores)
                        + (sum(v == score for v in scores) - 1) / 2
                    )
                card["rank_candidate_count"] = len(scores)
            output.append(
                {
                    "signal_date": signal.isoformat(),
                    "result_date": result.isoformat(),
                    "no_marked_move": max(scores) < 1 if len(scores) == len(OBJECTS) else None,
                    "cards": cards,
                }
            )
    return freeze_json(
        path,
        {
            "schema": "quanthus.sentiment.t1-fact-cards.v1",
            "diagnostic": diagnostic,
            "as_of": as_of.isoformat(),
            "days": output,
        },
    )


def freeze_references(
    path: Path,
    sessions: Iterable[date],
    closes: Iterable[DailyClose],
    signal_days: Iterable[date],
    *,
    close_known_at: time | None = None,
) -> str:
    """Freeze cutoff references from actual arrival or a declared diagnostic close clock."""
    calendar = _calendar(sessions)
    snapshot = tuple(
        replace(row, available_at=datetime.combine(row.session, close_known_at, BJT))
        if close_known_at is not None
        else row
        for row in closes
    )
    rows = []
    with localcontext() as context:
        context.prec = 40
        for signal in sorted(set(signal_days)):
            pos = calendar.index(signal)
            if pos < 1 or pos + 1 >= len(calendar):
                raise ValueError("EVALUATION_REFERENCE_CALENDAR_INCOMPLETE")
            result = calendar[pos + 1]
            for cutoff in decision_cutoffs(signal, result):
                bounded = _visible(snapshot, cutoff, signal)
                broad = _side(_return(bounded, BENCHMARK, calendar[pos - 1], signal), BENCHMARK)
                for instrument in OBJECTS:
                    own = _side(_return(bounded, instrument, calendar[pos - 1], signal), instrument)
                    rows.append(
                        {
                            "signal_date": signal.isoformat(),
                            "cutoff": cutoff.isoformat(),
                            "object": instrument,
                            "always_tailwind": "TAILWIND",
                            "last_own_session": own,
                            "last_market_session": broad,
                        }
                    )
    return freeze_json(
        path,
        {
            "schema": "quanthus.sentiment.references.v1",
            "sealed_at": datetime.now(timezone.utc).isoformat(),
            "rows": rows,
            **(
                {"diagnostic_close_known_at_bjt": close_known_at.isoformat()}
                if close_known_at is not None
                else {}
            ),
        },
    )
