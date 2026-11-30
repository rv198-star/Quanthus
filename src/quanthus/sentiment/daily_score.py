"""Prospective #759 v1.1 scoring on explicitly admitted result days."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

from .daily_contract import verified_publication
from .daily_eval import VERSIONS, digest, parse_clock, read
from .evaluation import freeze_json
from .evaluation_market import BENCHMARK, BJT, OBJECTS, DailyClose, _excess, _return, _side
from .evaluation_score import DIRECTIONAL, REFERENCES, _metric

THRESHOLD = Decimal(".05")
MIN_DAYS = 6
MIN_CELLS = 12


def visible(
    closes: list[DailyClose], cutoff: datetime, last: date, diagnostic: bool = False
) -> dict[tuple[str, date], Decimal]:
    chosen: dict[tuple[str, date], tuple[datetime, Decimal]] = {}
    for row in closes:
        publication = datetime.combine(row.session, time(15, 30), BJT)
        arrival = publication if diagnostic else row.available_at
        if arrival.utcoffset() is None or row.available_at.utcoffset() is None:
            raise ValueError("CLOSE_CLOCK_REQUIRED")
        if (
            row.session > last
            or arrival >= cutoff
            or datetime.combine(row.session, time(15), BJT) >= cutoff
        ):
            continue
        if not row.close.is_finite() or row.close <= 0:
            raise ValueError("CLOSE_VALUE_INVALID")
        key = row.instrument, row.session
        actual_stamp = row.available_at
        previous = chosen.get(key)
        if previous and actual_stamp == previous[0] and row.close != previous[1]:
            raise ValueError("CLOSE_VERSION_CONFLICT")
        if previous is None or (
            actual_stamp < previous[0] if diagnostic else actual_stamp > previous[0]
        ):
            chosen[key] = actual_stamp, row.close
    return {key: value for key, (_, value) in chosen.items()}


def references(
    closes: list[DailyClose],
    calendar: list[date],
    previous: date,
    cutoff: datetime,
    diagnostic: bool,
) -> dict[str, dict[str, str | None]]:
    bounded = visible(closes, cutoff, previous, diagnostic)
    pairs = [
        (left, right)
        for left, right in zip(calendar[:-1], calendar[1:], strict=True)
        if right <= previous
    ]
    output = {}
    with localcontext() as ctx:
        ctx.prec = 40
        broad = next(
            (
                value
                for left, right in reversed(pairs)
                if (value := _return(bounded, BENCHMARK, left, right)) is not None
            ),
            None,
        )
        for target in OBJECTS:
            own = next(
                (
                    value
                    for left, right in reversed(pairs)
                    if (value := _excess(bounded, target, left, right)) is not None
                ),
                None,
            )
            output[target] = {
                "always_tailwind": "TAILWIND",
                "last_own_session": _side(own, target),
                "last_market_session": _side(broad, BENCHMARK),
            }
    return output


def vote(rows: list[dict[str, Any]], *, merged: bool) -> dict[str, str]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["state"] != "JUDGED":
            continue
        key = row["matter"] if merged else row["item_key"]
        groups[key].append(row)
    ballots: dict[str, Counter[str]] = defaultdict(Counter)
    for group in groups.values():
        latest = max(parse_clock(row["cutoff"]) for row in group)
        targets: dict[str, set[str]] = defaultdict(set)
        for row in group:
            if parse_clock(row["cutoff"]) == latest and row["instrument"] in OBJECTS:
                targets[row["instrument"]].add(row["business_direction"])
        for target, sides in targets.items():
            if len(sides) == 1:
                (side,) = sides
                if side in DIRECTIONAL:
                    ballots[target][side] += 1
    return {
        target: "TAILWIND" if counts["TAILWIND"] > counts["HEADWIND"] else "HEADWIND"
        for target, counts in ballots.items()
        if counts["TAILWIND"] != counts["HEADWIND"]
    }


def paired(rows: list[dict[str, Any]], left: str, right: str) -> dict[str, Any]:
    differences: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        if (
            row["actual"] in DIRECTIONAL
            and row.get(left) in DIRECTIONAL
            and row.get(right) in DIRECTIONAL
        ):
            differences[row["result_date"]].append(
                int(row[left] == row["actual"]) - int(row[right] == row["actual"])
            )
    count = sum(map(len, differences.values()))
    days = len(differences)
    average = (
        sum(Decimal(sum(values)) / len(values) for values in differences.values()) / days
        if days
        else None
    )
    return {
        "cells": count,
        "days": days,
        "status": "SUFFICIENT" if days >= MIN_DAYS and count >= MIN_CELLS else "INSUFFICIENT",
        "average_difference": None if average is None else str(average),
    }


def _positive(result: dict[str, Any]) -> bool:
    return result["average_difference"] is not None and Decimal(result["average_difference"]) > 0


def select(
    rows: list[dict[str, Any]], sessions: list[str], candidates: tuple[str, ...] = VERSIONS[1:]
) -> dict[str, Any]:
    baseline = VERSIONS[0]
    coverage = {name: _metric(rows, name)["coverage"] for name in VERSIONS}
    qualified = []
    comparisons = {}
    for name in candidates:
        refs = {ref: paired(rows, name, ref) for ref in REFERENCES}
        versus_current = paired(rows, name, baseline)
        sufficient = [ref for ref in REFERENCES if refs[ref]["status"] == "SUFFICIENT"]
        strongest = min(
            sufficient, key=lambda ref: Decimal(refs[ref]["average_difference"]), default=None
        )
        leave_one_out = {}
        if strongest is not None:
            for session in sessions:
                retained = [r for r in rows if r["result_date"] != session]
                leave_one_out[session] = {
                    "strongest_reference": paired(retained, name, strongest),
                    "current": paired(retained, name, baseline),
                }
        # Require enough paired non-benchmark cells for a cross-object conclusion.
        etf = paired([r for r in rows if r["object"] != BENCHMARK], name, baseline)
        good = (
            len(sessions) == 10
            and "always_tailwind" in sufficient
            and all(Decimal(refs[ref]["average_difference"]) >= THRESHOLD for ref in sufficient)
            and versus_current["status"] == "SUFFICIENT"
            and _positive(versus_current)
            and coverage[name] is not None
            and coverage[baseline] is not None
            and coverage[name] >= 0.9 * coverage[baseline]
            and etf["status"] == "SUFFICIENT"
            and all(
                _positive(row["strongest_reference"]) and _positive(row["current"])
                for row in leave_one_out.values()
            )
        )
        if good:
            qualified.append(name)
        comparisons[name] = {
            "references": refs,
            "current": versus_current,
            "leave_one_out": leave_one_out,
            "strongest_reference": strongest,
            "etf_support": etf,
            "qualified": good,
        }
    ranking = paired(rows, VERSIONS[1], VERSIONS[2])
    selected = baseline
    if len(qualified) == 1:
        selected = qualified[0]
    elif len(qualified) == 2 and ranking["status"] == "SUFFICIENT":
        selected = VERSIONS[1] if Decimal(ranking["average_difference"]) >= 0 else VERSIONS[2]
    return {
        "selected": selected,
        "coverage": coverage,
        "qualified": qualified,
        "comparisons": comparisons,
        "candidate_ranking": ranking,
    }


def score(plan: dict[str, Any]) -> dict[str, Any]:
    sessions = plan["sessions"]
    calendar = [date.fromisoformat(day) for day in plan["calendar"]]
    if (
        len(sessions) != 10
        or sorted(set(sessions)) != sessions
        or sorted(set(calendar)) != calendar
    ):
        raise ValueError("SCORING_REQUIRES_REGISTERED_TEN_DAY_SEGMENT")
    phase = plan["phase"]
    if phase not in {"validation", "test"}:
        raise ValueError("SCORING_PHASE_INVALID")
    candidates = VERSIONS[1:]
    if phase == "test":
        lock_path = Path(plan["candidate_lock"]["path"])
        lock = read(lock_path, plan["candidate_lock"]["sha256"])
        selected = lock["candidate"]
        if selected not in candidates or parse_clock(lock["locked_at"]) >= parse_clock(
            plan["results_opened_at"]
        ):
            raise ValueError("TEST_CANDIDATE_NOT_FROZEN_BEFORE_RESULT_OPEN")
        candidates = (selected,)
    opened = parse_clock(plan["results_opened_at"])
    if opened <= datetime.combine(date.fromisoformat(sessions[-1]), time(15), BJT):
        raise ValueError("SCORING_RESULT_SEGMENT_NOT_COMPLETE")
    ledger = read(Path(plan["close_file"]), plan["close_sha256"])
    if ledger.get("schema") != "quanthus.sentiment.daily-eval.qualified-closes.v1":
        raise ValueError("SCORING_CLOSE_PROJECTION_SCHEMA_MISMATCH")
    closes = [
        DailyClose(
            row["instrument"],
            date.fromisoformat(row["session"]),
            Decimal(row["close"]),
            parse_clock(row["available_at"]),
        )
        for row in ledger["rows"]
        if row["instrument"] in OBJECTS
    ]
    layers: dict[str, list[dict[str, Any]]] = {name: [] for name in ("all", "brief", "ungrouped")}
    status = {}
    for day in sessions:
        result = date.fromisoformat(day)
        previous = calendar[calendar.index(result) - 1]
        observed = visible(closes, opened, result)
        with localcontext() as ctx:
            ctx.prec = 40
            actual = {
                target: _side(_excess(observed, target, previous, result), target)
                for target in OBJECTS
            }
        folder = Path(plan["sealed_root"]) / day
        cutoff = datetime.combine(result, time(9, 25), BJT)
        usable = False
        all_rows: dict[str, list[dict[str, Any]]] = {}
        brief_rows: dict[str, list[dict[str, Any]]] = {}
        if (folder / "PUBLICATION.json").is_file():
            publication = verified_publication(folder)
            receipt = read(folder / "SEALED.json", publication["receipt_sha256"])
            if (
                receipt["result_date"] != day
                or receipt["previous_session"] != previous.isoformat()
                or receipt["next_session"] != calendar[calendar.index(result) + 1].isoformat()
                or receipt["preregistration_sha256"] != plan["preregistration_sha256"]
                or parse_clock(receipt["decision_cutoff"]) != cutoff
            ):
                raise ValueError("SCORING_SEAL_COORDINATE_MISMATCH")
            usable = publication["status"] == "ON_TIME"
            state = publication["status"]
            if usable:
                all_rows = read(folder / "FORECASTS.json", receipt["members"]["FORECASTS.json"])
                brief_rows = read(
                    folder / "BRIEF-CARDS.json", receipt["members"]["BRIEF-CARDS.json"]
                )
        else:
            state = "MISSING_SEAL"
        refs = references(closes, calendar, previous, cutoff, False)
        diagnostic = references(closes, calendar, previous, cutoff, True)
        status[day] = {
            "seal": state,
            "actual_close_count": sum((target, result) in observed for target in OBJECTS),
            "actual_close_coverage": sum((target, result) in observed for target in OBJECTS)
            / len(OBJECTS),
            "evaluable_count": sum(value is not None for value in actual.values()),
            "model_condition": receipt["model_condition"] if usable else None,
        }
        for name, items in (("all", all_rows), ("brief", brief_rows), ("ungrouped", all_rows)):
            votes = {
                version: vote(items.get(version, []), merged=name != "ungrouped")
                for version in VERSIONS
            }
            for target in OBJECTS:
                row = {
                    "result_date": day,
                    "object": target,
                    "cutoff": cutoff.isoformat(),
                    "actual": actual[target],
                    "admitted": usable,
                    **{version: votes[version].get(target) for version in VERSIONS},
                    **refs[target],
                    "diagnostic_1530": diagnostic[target],
                }
                layers[name].append(row)
    return {
        "schema": "quanthus.sentiment.daily-eval.scoring.v1.1",
        "days": status,
        "phase": phase,
        "qualified_days_by_object": {
            obj: sum(r["object"] == obj and r["actual"] is not None for r in layers["all"])
            for obj in OBJECTS
        },
        "layers": {
            name: {
                "rows": rows,
                "metrics": {
                    version: _metric([r for r in rows if r["admitted"]], version)
                    for version in VERSIONS
                },
                "paired": select([r for r in rows if r["admitted"]], sessions, candidates),
                "adoption_authority": name == "all",
            }
            for name, rows in layers.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    plan = read(args.plan, args.plan_sha256)
    result = score(plan)
    result["plan_sha256"] = digest(args.plan)
    print(freeze_json(args.out, result))


if __name__ == "__main__":
    main()
