"""Bind #724 derivation to the existing H1 and versioned CN02 source artifacts."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path

from quanthus.p10_724_daily_data import (
    BONUS,
    CASH,
    TRANSFER,
    VENUE_MICS,
    DailyDataError,
    Row,
    effective,
    instant,
    json_object,
    known,
    local_day,
    number,
    rows,
)
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.base_build_inputs import identity, member

BASE_TABLES = {
    "roster": "dwd_listing",
    "adjustment_factors": "dwd_adjustment_factor",
    "actions": "dwd_corporate_action",
    "terms": "dwd_corporate_action_term",
    "regimes": "dwd_price_limit_regime",
    "status_intervals": "dwd_security_status_interval",
}
TERMS = {
    "CASH_AMOUNT_PER_SHARE": CASH,
    "BONUS_SHARES_PER_SHARE": BONUS,
    "TRANSFER_SHARES_PER_SHARE": TRANSFER,
}


def checked(path: Path, digest: str) -> Path:
    if not path.is_absolute():
        raise DailyDataError("source path must be absolute")
    # H1 mirrors may use hard links. Preserve their read-only byte identity.
    member(path.parent, path.name)
    expected = "sha256:" + str(digest).removeprefix("sha256:")
    if file_sha(path) != expected:
        raise DailyDataError("source digest mismatch: " + path.name)
    return path


def _native_members(path: Path) -> list[Row]:
    manifest = json_object(path)
    return manifest.get("content", manifest)["files"]


def _at_root(root: Path, locator: str, extra_roots: Iterable[Path] = ()) -> Path:
    path = Path(locator)
    if not path.is_absolute():
        return member(root, locator)
    for approved in (root, *extra_roots):
        if path.is_relative_to(approved):
            return member(approved, path.relative_to(approved).as_posix())
    raise DailyDataError("H1 map names a member outside its approved read roots")


def _same_rows(table: list[Row]) -> list[Row]:
    # The H1 map can name identical source rows in Base and a day overlay.
    return list({tuple(sorted(row.items())): row for row in table}.values())


def _action_events(
    listings: list[Row],
    actions: list[Row],
    terms: list[Row],
    start: date,
    end: date,
    cutoff: datetime,
) -> list[Row]:
    """Bind security-level implemented rows to the effective ordinary A-share listing."""
    by_security: dict[str, list[Row]] = defaultdict(list)
    for row in listings:
        if known(row, cutoff):
            by_security[row["security_id"]].append(row)
    by_action: dict[str, list[Row]] = defaultdict(list)
    for row in terms:
        if known(row, cutoff):
            by_action[row["corporate_action_id"]].append(row)
    result = []
    for row in actions:
        if row["action_status"] != "IMPLEMENTED" or not known(row, cutoff):
            continue
        ex = local_day(row["ex_date"] or row["effective_at"])
        if not start <= ex <= end:
            continue
        candidates = [item for item in by_security[row["security_id"]] if effective(item, ex)]
        # Any ambiguous match is kept as an unresolved action on its candidate
        # listing keys. No match cannot contribute negative evidence to the
        # security's currently selected listing either.
        matched = candidates or by_security[row["security_id"]]
        exact_listing = len(candidates) == 1
        action_id = row["corporate_action_id"]
        values: dict[str, set[str]] = defaultdict(set)
        unsupported = False
        for term in by_action[action_id]:
            field = TERMS.get(term["term_type"])
            if (
                field == CASH
                and term.get("currency") == "CNY"
                and term.get("amount_per_share") is not None
            ):
                values[field].add(str(number(term["amount_per_share"]).normalize()))
            elif (
                field in (BONUS, TRANSFER)
                and term.get("ratio_numerator") is not None
                and term.get("ratio_denominator")
            ):
                values[field].add(
                    str(
                        (
                            number(term["ratio_numerator"]) / number(term["ratio_denominator"])
                        ).normalize()
                    )
                )
            else:
                unsupported = True
        # DWD's native CASH_DIVIDEND type declares a cash-only action. Missing
        # cash is unresolved. Combined distributions require all three terms.
        if row["action_type"] == "CASH_DIVIDEND" and set(values) == {CASH}:
            values.update({BONUS: {"0"}, TRANSFER: {"0"}})
        projected = (
            {name: next(iter(items)) for name, items in values.items()}
            if exact_listing
            and not unsupported
            and all(len(items) == 1 for items in values.values())
            else None
        )
        for listing in matched:
            result.append(
                {
                    "security_id": row["security_id"],
                    "listing_id": listing["listing_id"],
                    "venue_id": listing["venue_id"],
                    "action_status": "IMPLEMENTED",
                    "corporate_action_id": action_id,
                    "event_type": row["action_type"],
                    "ex_date": str(ex),
                    "knowledge_from": instant(row["knowledge_from"]).isoformat(),
                    "announced_at": instant(row["announced_at"]).isoformat()
                    if row["announced_at"]
                    else None,
                    "terms": projected,
                    "source_ref": row["source_record_id"],
                    "doc_sha": row["source_artifact_sha256"],
                }
            )
    return result


def _append_register(
    source: Row, allowed: Path, cutoff: datetime, provenance: dict[str, str]
) -> tuple[list[Row], tuple[date, date] | None]:
    """Load the existing normalized P10 register plus its real observation clock."""
    receipt_path = _at_root(allowed, source["receipt"])
    receipt_sha = file_sha(receipt_path)
    receipt = json_object(receipt_path)
    checked(receipt_path, receipt_sha)
    if receipt.get("schema_version") != "quanthus.p10.724.action-register-receipt.v1":
        raise DailyDataError("action register has no governed source receipt")
    observed = instant(receipt["observed_at"])
    if observed > cutoff:
        raise DailyDataError("action register could not be known at the cutoff")
    data = _at_root(allowed, receipt["member"]["path"])
    checked(data, receipt["member"]["sha256"])
    provenance[str(receipt_path)] = receipt_sha
    provenance[str(data)] = file_sha(data)
    if data.suffix == ".jsonl":
        parsed = [json.loads(line) for line in data.read_bytes().splitlines() if line]
    else:
        parsed = rows(data)
    for event in parsed:
        # The receipt's actual observed clock is a conservative bound when
        # the normalized register only has day-level issuer notice labels.
        if not event.get("knowledge_from"):
            event["knowledge_from"] = observed.isoformat()
        if isinstance(event.get("fields"), dict) and not event.get("terms"):
            event["terms"] = event["fields"]
        if not event.get("notice") and event.get("issuer_document_id"):
            event["notice"] = str(event["issuer_document_id"])
    checked(data, provenance[str(data)])
    window = receipt.get("negative_coverage")
    coverage = (
        None
        if not window
        else (date.fromisoformat(window["start"]), date.fromisoformat(window["end"]))
    )
    return parsed, coverage


def bind_sources(
    cfg: Row,
    daily: Row,
    sessions: list[date],
    day: date,
    cutoff: datetime,
) -> tuple[str, dict[str, list[Row]], list[Row], tuple[date, date] | None]:
    """Resolve immutable members through H1 and the exact same-day manifest."""
    base = Path(cfg["base_root"])
    h1 = Path(cfg["h1_root"])
    action_root = Path(cfg["action_root"])
    core = Path(daily["core_root"])
    extra = tuple(Path(p) for p in cfg.get("approved_h1_overlay_roots", ()))
    manifest = checked(base / "manifest.json", daily["base_manifest_sha256"])
    base_map = h1 / "BASE-MEMBERS.json"
    base_map_sha = file_sha(base_map)
    mapping = json_object(base_map)
    if mapping["manifest_sha256"] != daily["base_manifest_sha256"]:
        raise DailyDataError("H1 map names a different Daily parent")
    checked(base_map, base_map_sha)
    daily_map = h1 / "DAILY-MEMBERS.json"
    daily_map_sha = file_sha(daily_map)
    mapped_day = json_object(daily_map)["entries"].get(str(day))
    if not mapped_day:
        raise FileNotFoundError("H1 daily closure for " + str(day))
    mapped_core = mapped_day["core_manifest"]
    if mapped_core["sha256"] != daily["core_manifest_sha256"]:
        raise DailyDataError("H1 daily map chooses a different same-date Core")
    checked(daily_map, daily_map_sha)
    described = {m["path"]: m for m in _native_members(manifest)}
    selected = {
        str(manifest): daily["base_manifest_sha256"],
        str(base_map): base_map_sha,
        str(daily_map): daily_map_sha,
    }
    start = sessions[sessions.index(day) - 60]
    next_day = sessions[sessions.index(day) + 1]

    def load(path: Path, digest: str) -> list[Row]:
        out = rows(checked(path, digest))
        checked(path, digest)
        selected[str(path)] = "sha256:" + digest.removeprefix("sha256:")
        return out

    def months(table: str, name: str) -> bool:
        if table != "dwd_corporate_action":
            return True
        partition = next(
            (part for part in Path(name).parts if part.startswith("market_date=")), None
        )
        if partition is None:
            return True
        year_month = partition.split("=", 1)[1][:7]
        return start.isoformat()[:7] <= year_month <= next_day.isoformat()[:7]

    data: dict[str, list[Row]] = {}
    for role, table in BASE_TABLES.items():
        result = []
        matches = mapping["tables"][table]["members"]
        for locator, digest, size, *_ in matches:
            if not months(table, locator):
                continue
            path = _at_root(base, locator, extra)
            if path.stat().st_size != size:
                raise DailyDataError("H1 source size differs: " + path.name)
            if not Path(locator).is_absolute():
                raw_member = described.get(locator)
                if not raw_member or raw_member["sha256"] != digest:
                    raise DailyDataError("H1 Base member differs from its native manifest")
            result.extend(load(path, digest))
        for entry in daily["members"]:
            if table in Path(entry["relative"]).parts:
                result.extend(load(Path(entry["path"]), entry["sha256"]))
        data[role] = _same_rows(result)
    data["implemented_actions"] = _action_events(
        data["roster"], data.pop("actions"), data.pop("terms"), start, next_day, cutoff
    )
    data["event_register"], coverage = _append_register(
        cfg["action_register"], action_root, cutoff, selected
    )
    p1 = cfg["pit_exceptions"]
    data["pit_exceptions"] = load(_at_root(action_root, p1["path"]), p1["sha256"])
    bars = []
    for entry in daily["members"]:
        parts = Path(entry["relative"]).parts
        if "dwd_security_bar" in parts:
            bars.extend(load(Path(entry["path"]), entry["sha256"]))
        elif "dwd_tradability_state" in parts:
            # Admit a native pair only when the selected member actually
            # declares its next-session key, existence and own clock.
            native = load(Path(entry["path"]), entry["sha256"])
            data["native_limits"] = [
                {**row, "market_date": row["trade_date"]}
                for row in native
                if row.get("trade_date") == next_day
                and row.get("security_id")
                and row.get("venue_id")
            ]
    checked(core / "manifest.json", daily["core_manifest_sha256"])
    return identity(selected), data, bars, coverage


def history_open_days(cfg: Row, daily: Row, day: date, cutoff: datetime) -> list[date]:
    """Extend T's forward calendar using the approved H1 Base/Daily history."""
    root = Path(cfg["base_root"])
    h1 = Path(cfg["h1_root"])
    manifest = checked(root / "manifest.json", daily["base_manifest_sha256"])
    base_map_path = h1 / "BASE-MEMBERS.json"
    daily_map_path = h1 / "DAILY-MEMBERS.json"
    sha_base, sha_daily = file_sha(base_map_path), file_sha(daily_map_path)
    base_map = json_object(base_map_path)
    daily_map = json_object(daily_map_path)
    if base_map["manifest_sha256"] != daily["base_manifest_sha256"]:
        raise DailyDataError("H1 calendar names a different Base parent")
    described = {item["path"]: item["sha256"] for item in _native_members(manifest)}
    history: dict[date, dict[str, bool]] = defaultdict(dict)
    earliest = day - timedelta(days=120)
    for rel, sha, _, *_ in base_map["tables"]["dwd_trading_calendar"]["members"]:
        if not Path(rel).is_absolute() and described.get(rel) != sha:
            raise DailyDataError("H1 calendar member is outside the native manifest")
        if Path(rel).is_absolute():
            raise DailyDataError("historical Base calendar requires native members")
        member_path = checked(member(root, rel), sha)
        for row in rows(member_path):
            venue = VENUE_MICS.get(row["venue_id"])
            d = local_day(row["trade_date"])
            if venue is None or not earliest <= d < day or not known(row, cutoff):
                continue
            flag = row["is_open"]
            if not isinstance(flag, bool) or history[d].get(venue, flag) != flag:
                raise DailyDataError("ambiguous H1 Base calendar state")
            history[d][venue] = flag
        checked(member_path, sha)
    agreed: dict[date, bool] = {}
    for d, flags in history.items():
        if len(flags) == 2 and len(set(flags.values())) == 1:
            agreed[d] = next(iter(flags.values()))
    index_cache = {}
    daily_root = Path(daily["core_root"]).parent.parent
    allowed = (daily_root, *(Path(p) for p in cfg.get("approved_h1_overlay_roots", ())))
    for token, entry in daily_map["entries"].items():
        d = date.fromisoformat(token)
        if not earliest <= d < day or entry.get("date") != token:
            continue
        flag = entry.get("session_class")
        done = entry.get("producer_index_completed_at")
        if flag == "CLOSED" and not done:
            # The existing closed-day index intentionally omits completed_at.
            # Its pinned date row supplies the calendar fact, with no clock
            # synthesized for the event source or the frozen index.
            source = entry["descriptor"]
            locator = _at_root(h1, source["path"], allowed)
            sha = source["index_sha256"]
            if (locator, sha) not in index_cache:
                checked(locator, sha)
                index_cache[(locator, sha)] = json_object(locator)
                checked(locator, sha)
            original = index_cache[(locator, sha)]["dates"].get(token, {})
            if (
                original.get("status") != "AUTHORITATIVE_CLOSED_EVENT_SOURCE_READY"
                or original.get("market_date") != token
                or original.get("price_provider_requests") != 0
                or not original.get("calendar_sha256")
            ):
                raise DailyDataError("H1 closed-day index row differs: " + token)
        elif flag not in {"OPEN", "CLOSED"} or not done or instant(done) > cutoff:
            continue
        if agreed.get(d, flag == "OPEN") != (flag == "OPEN"):
            raise DailyDataError("governed Base and Daily calendars disagree")
        agreed[d] = flag == "OPEN"
    checked(base_map_path, sha_base)
    checked(daily_map_path, sha_daily)
    opens = sorted(d for d, is_open in agreed.items() if is_open)
    if len(opens) < 60:
        raise DailyDataError("H1 calendar has fewer than 60 prior open sessions")
    start = opens[-60]
    missing = sorted(
        str(d) for i in range((day - start).days) if (d := start + timedelta(days=i)) not in agreed
    )
    if missing:
        raise DailyDataError("H1 calendar missing dated proof: " + ", ".join(missing[:12]))
    return opens[-60:]
