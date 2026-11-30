"""Daily simulation coverage and limits for #724, from bound P10 inputs."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.price_limits import round_limit_price

SHANGHAI = ZoneInfo("Asia/Shanghai")
TRIPLE = ("security_id", "listing_id", "venue_id")
CASH = "cash_dividend_per_share_gross"
BONUS = "bonus_share_ratio"
TRANSFER = "transfer_share_ratio"
TERM_FIELDS = (CASH, BONUS, TRANSFER)
VENUE_MICS = {
    "venue_bec59e31eb6bb28111a10d7e6d2c689f": "XSHG",
    "venue_8c0bd9088a0dc88f28e5e7fa8efdce87": "XSHE",
}
Row = dict[str, Any]
Key = tuple[str, str, str]


class DailyDataError(ValueError):
    """An input relation or its provenance failed admission."""


def json_object(path: Path) -> Row:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise DailyDataError(f"object required: {path.name}")
    return value


def local_day(value: Any) -> date:
    if isinstance(value, datetime) or (isinstance(value, str) and "T" in value):
        return instant(value).astimezone(SHANGHAI).date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value)


def instant(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise DailyDataError("timestamp with offset required")
    return value


def number(value: Any) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise DailyDataError("finite decimal required")
    return result


def key(row: Mapping[str, Any]) -> Key:
    security, listing, venue = (row.get(field) for field in TRIPLE)
    if not all(isinstance(value, str) and value for value in (security, listing, venue)):
        raise DailyDataError("full security/listing/venue key required")
    return str(security), str(listing), str(venue)


def known(row: Mapping[str, Any], cutoff: datetime) -> bool:
    beginning = row.get("knowledge_from") or row.get("known_at")
    ending = row.get("knowledge_to")
    return (
        bool(beginning)
        and instant(beginning) <= cutoff
        and (ending is None or cutoff < instant(ending))
    )


def effective(row: Mapping[str, Any], day: date) -> bool:
    return local_day(row["effective_from"]) <= day and (
        row.get("effective_to") is None or day < local_day(row["effective_to"])
    )


def rows(path: Path) -> list[Row]:
    if path.suffix == ".parquet":
        import pyarrow.parquet as pq

        value = pq.ParquetFile(path).read().to_pylist()
    elif path.suffix == ".gz":
        value = json.loads(gzip.decompress(path.read_bytes()))
    else:
        value = json.loads(path.read_bytes())
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise DailyDataError(f"row array required: {path.name}")
    return value


def action_terms(row: Mapping[str, Any]) -> dict[str, str] | None:
    """The adopted D2 terms are gross CNY and share ratios per original share."""
    terms = row.get("terms")
    if isinstance(terms, str):
        try:
            terms = json.loads(terms)
        except ValueError:
            return None
    if not isinstance(terms, dict) or not all(terms.get(name) is not None for name in TERM_FIELDS):
        return None
    if terms.get("currency") not in (None, "CNY") or terms.get("tax_basis") not in (None, "gross"):
        return None
    if row.get("terms_undetermined") or row.get("terms_knowable") is False:
        return None
    try:
        parsed = [number(terms[name]) for name in TERM_FIELDS]
    except (InvalidOperation, DailyDataError, ValueError):
        return None
    if any(value < 0 for value in parsed):
        return None
    # Rights, split and other action classes use distinct terms and price formulae.
    if str(row.get("event_type", "")).casefold() not in {
        "distribution",
        "dividend",
        "dividend_or_right",
        "cash_dividend",
        "bonus_share",
        "dividend_distribution",
        "cash_div",
        "share_distribution",
        "stock_dividend",
    } or terms.get("rights_share_ratio") not in (None, "", "0", 0):
        return None
    return {name: str(value.normalize()) for name, value in zip(TERM_FIELDS, parsed, strict=True)}


def _resolve_events(
    register: Iterable[Row], implemented: Iterable[Row], cutoff: datetime
) -> dict[Key, dict[date, Row | None]]:
    """Join Base/H1 positives before assigning a negative D2 state.

    Each implemented row comes from the selection's Base/H1 carrier, with
    exact listing identity. Its presence forbids a negative assertion. Terms
    and source time still have to meet the existing D2 contract.
    """
    grouped: dict[tuple[Key, date], list[tuple[str, Row]]] = defaultdict(list)
    for label, source in (("action_register", register), ("base_h1", implemented)):
        for row in source:
            if label == "base_h1" and row.get("action_status", "").casefold() != "implemented":
                continue
            ex = local_day(row["ex_date"])
            # Later evidence stays outside the decision snapshot. A Base/H1
            # row at the cutoff can establish presence with unknown terms.
            if not known(row, cutoff):
                continue
            grouped[(key(row), ex)].append((label, row))
    found: dict[Key, dict[date, Row | None]] = defaultdict(dict)
    for (identity, ex), hits in grouped.items():
        usable: list[tuple[str, Row, dict[str, str]]] = []
        for label, row in hits:
            notice = row.get("notice_day") or row.get("announced_at")
            terms = action_terms(row)
            if terms is not None and notice and local_day(notice) < ex:
                usable.append((label, row, terms))
        # A complete register may cover the *same* Base/H1 event. When the
        # available terms disagree or an unmatched action exists, fail closed.
        terms_versions = {tuple(sorted(terms.items())) for _, _, terms in usable}
        notice_ids = {str(row["notice"]) for _, row, _ in usable if row.get("notice")}
        unmatched = any(
            not any(
                candidate is row
                or (row.get("notice") and row["notice"] == candidate.get("notice"))
                or (
                    row.get("corporate_action_id")
                    and row["corporate_action_id"] == candidate.get("corporate_action_id")
                )
                for _, candidate, _ in usable
            )
            for _, row in hits
        )
        if len(terms_versions) != 1 or len(notice_ids) > 1 or unmatched:
            found[identity][ex] = None
            continue
        label, original, terms = min(
            usable,
            key=lambda item: (item[0] != "action_register", str(item[1].get("source_ref", ""))),
        )
        terms.update(
            currency="CNY", tax_basis="gross", share_basis="one original eligible ordinary A share"
        )
        event = dict(original)
        event.update(
            ex_date=ex.isoformat(),
            source=original.get("source", label),
            terms=json.dumps(terms, sort_keys=True),
            terms_present=True,
            notice_day=local_day(
                original.get("notice_day") or original["announced_at"]
            ).isoformat(),
            terms_knowable=True,
            identity_bound=True,
        )
        found[identity][ex] = event
    return found


def _factor_continuous(intervals: Iterable[Row], sessions: Sequence[date]) -> bool:
    if not intervals:
        return False
    ranges = [
        (
            local_day(item["effective_from"]),
            local_day(item["effective_to"]) if item.get("effective_to") else date.max,
        )
        for item in intervals
    ]
    return all(any(begin <= session < end for begin, end in ranges) for session in sessions)


def _classify_window(
    events: Mapping[date, Row | None],
    factors: list[Row],
    exceptions: set[date],
    sessions: Sequence[date],
    archive_covers_window: bool,
) -> tuple[str, Row]:
    selected = {day: events[day] for day in sessions if day in events}
    known_events = [event for event in selected.values() if event is not None]
    if any(event is None for event in selected.values()):
        return "unknown", {
            "reason": "implemented_action_lacks_bound_terms",
            "events": known_events,
            "unresolved_ex_dates": [
                day.isoformat() for day, event in selected.items() if event is None
            ],
        }
    boundaries = {local_day(row["anchor_date"]) for row in factors}.intersection(sessions)
    if boundaries.difference(selected):
        return "unknown", {"reason": "factor_boundary_without_terms", "events": known_events}
    if exceptions.intersection(sessions):
        return "unknown", {"reason": "p1_exception_in_window", "events": known_events}
    if known_events:
        return "verified_event", {"events": known_events}
    if not archive_covers_window:
        return "unknown", {"reason": "action_archive_coverage_unavailable"}
    if not _factor_continuous(factors, sessions):
        return "unknown", {"reason": "factor_or_p1_unresolved"}
    return "verified_none", {}


def _listings(roster: list[Row], day: date, cutoff: datetime) -> dict[Key, Row]:
    result: dict[Key, Row] = {}
    for row in roster:
        identity = key(row)
        if not known(row, cutoff) or not effective(row, day):
            continue
        if identity in result:
            raise DailyDataError("ambiguous cutoff-visible listing")
        result[identity] = row
    if not result:
        raise DailyDataError("cutoff-visible daily roster is empty")
    return result


def build_coverage(
    data: Mapping[str, list[Row]],
    day: date,
    sessions: Sequence[date],
    cutoff: datetime,
    archive_coverage: tuple[date, date] | None,
) -> list[Row]:
    """Output one existing D2-v3 shaped row per eligible Shanghai/Shenzhen listing."""
    index = sessions.index(day)
    if index < 60:
        raise DailyDataError("61 exact governed trading sessions required")
    scan, returns = sessions[index - 1 : index + 1], sessions[index - 60 : index + 1]
    events = _resolve_events(data["event_register"], data["implemented_actions"], cutoff)
    factors: dict[str, list[Row]] = defaultdict(list)
    for row in data["adjustment_factors"]:
        if row["adjustment_method"] == "PROVIDER_ADJUST_FACTOR" and known(row, cutoff):
            factors[row["security_id"]].append(row)
    exceptions: dict[str, set[date]] = defaultdict(set)
    for row in data["pit_exceptions"]:
        exceptions[str(row["stock_code"])].add(local_day(row["effective_date"]))
    result = []
    for identity, listing in sorted(_listings(data["roster"], day, cutoff).items()):
        security, _, venue = identity
        mic = listing.get("venue_mic") or VENUE_MICS.get(venue)
        if mic not in {"XSHG", "XSHE"}:
            continue
        code = str(listing["listing_code"])
        classification = {}
        for name, window in (("scan", scan), ("returns", returns)):
            state, detail = _classify_window(
                events.get(identity, {}),
                factors[security],
                exceptions[code],
                window,
                archive_coverage is not None
                and archive_coverage[0] <= window[0] <= window[-1] <= archive_coverage[1],
            )
            classification[name + "_state"] = state
            if detail:
                classification[name + "_detail"] = detail
        result.append(
            {
                "T": day.isoformat(),
                **dict(zip(TRIPLE, identity, strict=True)),
                "venue_mic": mic,
                "code": code,
                "scan_window": [value.isoformat() for value in scan],
                "returns_window_edges": [returns[0].isoformat(), returns[-1].isoformat()],
                "both_windows_covered": all(
                    classification[name + "_state"] != "unknown" for name in ("scan", "returns")
                ),
                **classification,
            }
        )
    if not result:
        raise DailyDataError("daily coverage has no supported venue rows")
    return result


def _baseline_board(listing: Mapping[str, Any], venue: str) -> str:
    board = listing["board_code"]
    if board in {"main", "MAIN"}:
        return (
            "SSE_main"
            if (listing.get("venue_mic") or VENUE_MICS.get(venue)) == "XSHG"
            else "SZ_main"
        )
    return "ChiNext" if board == "CHINEXT" else str(board)


def _select_regime(
    regimes: Iterable[Row],
    listing: Row,
    execution: date,
    sessions: Sequence[date],
    is_st: bool,
    cutoff: datetime,
) -> tuple[str, Row | None]:
    _, lid, venue = key(listing)
    board = _baseline_board(listing, venue)
    active = [
        row
        for row in regimes
        if row["venue_id"] == venue and known(row, cutoff) and effective(row, execution)
    ]
    ipo_index = sum(local_day(listing["effective_from"]) <= day <= execution for day in sessions)
    ipo = [
        row
        for row in active
        if row.get("listing_id") == lid
        and row.get("ipo_phase") == "INITIAL_LISTING_WINDOW"
        and 1 <= ipo_index <= (1 if row["regime_type"] == "PERCENT_LIMIT" else 5)
    ]
    status_rows = [
        row
        for row in active
        if row.get("listing_id") is None
        and row.get("ipo_phase") is None
        and row.get("security_status") == ("ST" if is_st else None)
        and (row.get("board_code") == board or is_st and row.get("board_code") in {None, "*"})
    ]
    kind, candidates = ("ipo", ipo) if ipo else ("st" if is_st else "board", status_rows)
    if not candidates:
        return kind, None
    # The adopted ledger preferred declared priority for overlays and latest
    # effective time for the board baseline.
    if kind == "st":
        best = min((row["priority"], str(row["effective_from"])) for row in candidates)
        selected = [
            row for row in candidates if (row["priority"], str(row["effective_from"])) == best
        ]
    else:
        latest = max(str(row["effective_from"]) for row in candidates)
        selected = [row for row in candidates if str(row["effective_from"]) == latest]
    return kind, selected[0] if len(selected) == 1 else None


def _status(rows: Iterable[Row], execution: date, cutoff: datetime) -> str:
    candidates = [
        row
        for row in rows
        if row.get("status_type") == "SPECIAL_TREATMENT"
        and known(row, cutoff)
        and effective(row, execution)
    ]
    if not candidates:
        return "UNVERIFIED"
    latest = max(str(row["effective_from"]) for row in candidates)
    values = {row["status_value"] for row in candidates if str(row["effective_from"]) == latest}
    if len(values) != 1:
        return "UNVERIFIED"
    value = next(iter(values))
    return (
        "ST"
        if value in {"ST", "DELISTING_RISK"}
        else "NORMAL"
        if value == "NORMAL"
        else "UNVERIFIED"
    )


def _trading_bar_day(value: datetime | str) -> date:
    # Existing Daily DWD 1d bars carry an exclusive Shanghai-midnight end.
    return (instant(value).astimezone(SHANGHAI) - timedelta(microseconds=1)).date()


def _term_reference(close: Decimal, event: Row) -> Decimal:
    terms = json.loads(event["terms"])
    return (close - number(terms[CASH])) / (1 + number(terms[BONUS]) + number(terms[TRANSFER]))


def build_limits(
    data: Mapping[str, list[Row]],
    bars: list[Row],
    day: date,
    sessions: Sequence[date],
    cutoff: datetime,
) -> list[Row]:
    """Compute next-session limits at the signal cutoff. Execution opens arrive separately."""
    execution = sessions[sessions.index(day) + 1]
    listing_rows = _listings(data["roster"], day, cutoff)
    events = _resolve_events(data["event_register"], data["implemented_actions"], cutoff)
    active_listings = {}
    for identity in listing_rows:
        if identity[1] in active_listings:
            raise DailyDataError("ambiguous listing id in the cutoff roster")
        active_listings[identity[1]] = identity
    closes = {}
    for bar in bars:
        if (
            bar["interval_size"] != "1d"
            or bar["price_basis"] != "none"
            or _trading_bar_day(bar["observation_end"]) != day
            or not known(bar, cutoff)
            or bar.get("currency") != "CNY"
            or bar.get("close") is None
        ):
            continue
        listing_id = bar["listing_id"]
        if listing_id not in active_listings:
            continue
        if bar.get("security_id") not in (None, active_listings[listing_id][0]):
            raise DailyDataError("close disagrees with cutoff listing security")
        if listing_id in closes:
            raise DailyDataError("ambiguous unadjusted daily close")
        closes[listing_id] = number(bar["close"]), str(bar.get("record_source") or "")
    status: dict[str, list[Row]] = defaultdict(list)
    for row in data["status_intervals"]:
        status[row["security_id"]].append(row)
    native = {}
    for row in data.get("native_limits", []):
        if local_day(row["market_date"]) == execution and known(row, cutoff):
            identity = key(row)
            if identity in native:
                raise DailyDataError("ambiguous native limit coordinate")
            native[identity] = row
    result = []
    for identity, listing in sorted(listing_rows.items()):
        security, lid, venue = identity
        mic = listing.get("venue_mic") or VENUE_MICS.get(venue)
        if mic not in {"XSHG", "XSHE"}:
            continue
        st = _status(status[security], execution, cutoff)
        kind, regime = _select_regime(
            data["regimes"], listing, execution, sessions, st == "ST", cutoff
        )
        previous = closes.get(lid)
        reference = previous[0] if previous else None
        reference_kind = "previous_close" if previous else None
        ex = execution in events.get(identity, {})
        if ex:
            event = events[identity][execution]
            reference = (
                _term_reference(reference, event)
                if reference is not None and event is not None
                else None
            )
            reference_kind = (
                "ex_date_reference_dividend_or_right"
                if reference is not None
                else "ex_date_reference_unavailable"
            )
        upper = lower = None
        source = None
        limit_type = "unknown"
        reason = None
        exchange = native.get(identity)
        if (
            exchange
            and exchange.get("upper_limit") is not None
            and exchange.get("lower_limit") is not None
        ):
            upper, lower = number(exchange["upper_limit"]), number(exchange["lower_limit"])
            if not 0 < lower <= upper:
                raise DailyDataError("invalid native limit pair")
            limit_type, source = "native", "native"
        elif exchange and any(
            exchange.get(name) is not None for name in ("upper_limit", "lower_limit")
        ):
            reason = "incomplete_native_limit_pair"
        elif regime and regime["regime_type"] == "NO_LIMIT":
            limit_type, source = (
                "no_limit_ipo_window" if kind == "ipo" else "no_limit_board",
                "derived",
            )
        elif (
            regime
            and regime["regime_type"] == "PERCENT_LIMIT"
            and reference is not None
            and reference > 0
        ):
            upper = round_limit_price(
                reference, number(regime["upper_limit_ratio"]) * 100, upper=True
            )
            lower = round_limit_price(
                reference, number(regime["lower_limit_ratio"]) * 100, upper=False
            )
            limit_type, source = (
                ("percent_ipo_first_day" if kind == "ipo" else f"percent_{kind}"),
                "derived",
            )
        else:
            reason = (
                ("ex_date_reference_unavailable" if ex else "reference_missing")
                if reference is None
                else "regime_unresolved"
            )
        result.append(
            {
                "signal_date": day.isoformat(),
                "execution_date": execution.isoformat(),
                **dict(zip(TRIPLE, identity, strict=True)),
                "listing_code": str(listing["listing_code"]),
                "mic": mic,
                "board_code": _baseline_board(listing, venue),
                "bar_source": previous[1] if previous else None,
                "limit_source": source,
                "limit_type": limit_type,
                "upper_limit": None if upper is None else str(upper),
                "lower_limit": None if lower is None else str(lower),
                "reference_price": None if reference is None else str(reference),
                "reference_kind": reference_kind,
                "reference_day": day.isoformat() if previous else None,
                "st_status": st,
                "ipo_window": kind == "ipo",
                "ex_date": ex,
                "suspended": None,
                "exec_open": None,
                "open_price_status": "t1_not_delivered",
                "native_upper": str(upper) if source == "native" else None,
                "native_lower": str(lower) if source == "native" else None,
                "native_present": source == "native",
                "reasons": reason,
            }
        )
    if not result:
        raise DailyDataError("daily limits have no supported venue rows")
    return result
