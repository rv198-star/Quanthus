"""Observe the 08:00–09:00 tail without adding it to formal evaluation."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from quanthus.sentiment.runtime import ACTUAL, run
from quanthus.sentiment.shadow_input import load_shadow
from quanthus.sentiment.trees import Policy

PENDING = frozenset({"MODEL_PENDING_756", "MODEL_REPLAY_UNAVAILABLE", "UNCONFIRMED_LEAD"})


def _clock(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("OBSERVATION_CLOCK_REQUIRES_ZONE")
    return parsed


def _first_seen(row: dict[str, Any]) -> datetime:
    for name in ("first_seen", "first_seen_at", "version_first_seen_at", "received_at"):
        value = row.get(name)
        if isinstance(value, str):
            return _clock(value)
    raise ValueError("OBSERVATION_FIRST_SEEN_MISSING")


def _unique_cards(stages: Iterable[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    selected: dict[tuple[str, str, str], dict[str, Any]] = {}
    for stage in stages:
        for card in stage.get("cards", ()):
            identity = (
                str(card.get("source_id", "")),
                str(card.get("id", "")),
                str(card.get("revision", "")),
            )
            if identity[1]:
                selected[identity] = card
    return selected


def observe(
    owner_manifest: Path,
    owner_sha256: str,
    result_date: str,
    policy_path: Path,
    observed_at: datetime,
    *,
    measured_items: int | None = None,
    measured_seconds: float | None = None,
    formal_cutoff: datetime | None = None,
) -> dict[str, Any]:
    owner = json.loads(owner_manifest.read_bytes())
    package = load_shadow(owner_manifest, owner_sha256, result_date)
    start = _clock(package["window"]["start_exclusive"])
    end = _clock(package["window"]["end_inclusive"])
    late_start = _clock("2026-12-01T08:00:00+08:00")
    late_end = _clock("2026-12-01T09:00:00+08:00")
    if end <= late_start or start >= late_end:
        raise ValueError("OBSERVATION_WINDOW_NOT_0800_0900")
    rows = [row for row in package["records"] if late_start < _first_seen(row) <= late_end]
    source_rows = [
        row
        for row in owner.get("window", {}).get("rows", [])
        if isinstance(row, dict)
        and any(
            field in row and late_start < _clock(str(row[field])) <= late_end
            for field in ("first_seen_at", "version_first_seen_at")
        )
    ]

    def clock_range(name: str) -> list[str]:
        values = sorted(str(row[name]) for row in source_rows if name in row)
        return [values[0], values[-1]] if values else []

    package_ready_raw = owner.get("recorded_at_utc")
    package_ready = _clock(str(package_ready_raw)) if package_ready_raw else None
    result = run(package, Policy.load(policy_path), ACTUAL)
    cards = _unique_cards(result["stages"])
    selected = [card for card in cards.values() if late_start < _first_seen(card) <= late_end]
    pending = [card for card in selected if card.get("status") in PENDING]
    major = [card for card in selected if card.get("status") == "MODEL_PENDING_756"]
    estimate = None
    if measured_items and measured_items > 0 and measured_seconds is not None:
        estimate = len(rows) / measured_items * measured_seconds
    margin = None
    can_hold = None
    if formal_cutoff is not None and package_ready is not None:
        margin = (formal_cutoff - package_ready).total_seconds()
        can_hold = estimate is not None and estimate <= margin
    return {
        "schema": "quanthus.sentiment.late-window-observation.v1",
        "result_date": result_date,
        "observed_at": observed_at.isoformat(),
        "package_ready_at": package_ready.isoformat() if package_ready else None,
        "source_manifest": str(owner_manifest),
        "source_manifest_sha256": owner_sha256,
        "source_window": [start.isoformat(), end.isoformat()],
        "observation_window": [late_start.isoformat(), late_end.isoformat()],
        "source_first_seen_at_range": clock_range("first_seen_at"),
        "source_version_first_seen_at_range": clock_range("version_first_seen_at"),
        "source_receipt_response_completed_at_range": clock_range("receipt_response_completed_at"),
        "package_ready_recorded_at_utc": owner.get("recorded_at_utc"),
        "package_ready_clock_semantics": (
            "P10 owner package ready/recorded clock, not source first-seen clock"
        ),
        "arrived_count": len(rows),
        "local_pending_count": len(pending),
        "local_major_candidate_proxy_count": len(major),
        "candidate_definition": (
            "MODEL_PENDING_756 after local deterministic DAG gate; no model answer"
        ),
        "network_calls": sum(stage.get("network_calls") or 0 for stage in result["stages"]),
        "formal_evaluation_included": False,
        "formal_cutoff": formal_cutoff.isoformat() if formal_cutoff else None,
        "estimated_processing_seconds": estimate,
        "remaining_seconds_to_cutoff": margin,
        "seal_can_hold_with_estimate": can_hold,
        "input_rows_sha256": hashlib.sha256(
            json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--owner-manifest", type=Path, required=True)
    parser.add_argument("--owner-sha256", required=True)
    parser.add_argument("--result-date", required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--observed-at", required=True)
    parser.add_argument("--measured-items", type=int)
    parser.add_argument("--measured-seconds", type=float)
    parser.add_argument("--formal-cutoff")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cutoff = _clock(args.formal_cutoff) if args.formal_cutoff else None
    result = observe(
        args.owner_manifest,
        args.owner_sha256,
        args.result_date,
        args.policy,
        _clock(args.observed_at),
        measured_items=args.measured_items,
        measured_seconds=args.measured_seconds,
        formal_cutoff=cutoff,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
