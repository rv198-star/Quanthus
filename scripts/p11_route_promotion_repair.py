#!/usr/bin/env python3
"""Transform a frozen P11 route ledger with the production repair policy.

This CLI is an offline compatibility wrapper around
quanthus.sentiment.route_promotion. The production render entry imports the
same module directly; this script does not pretend to be the production call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _load_policy() -> Any:
    root = Path(__file__).resolve().parents[1]
    src = root / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from quanthus.sentiment.route_promotion import POLICY_VERSION, repair_event

    return POLICY_VERSION, repair_event


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_owner_binding(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"status": "MISSING", "path": None, "sha256": None, "event_count": 0}
    if not path.is_file():
        return {"status": "MISSING", "path": str(path), "sha256": None, "event_count": 0}
    raw = json.loads(path.read_text(encoding="utf-8"))
    events = raw.get("events") if isinstance(raw, dict) else raw
    valid = isinstance(events, list) and bool(events) and (
        isinstance(raw, dict) and str(raw.get("schema", "")).startswith("p11.owner-point-events.")
    )
    return {
        "status": "BOUND" if valid else "INVALID",
        "path": str(path),
        "sha256": _sha256(path),
        "event_count": len(events) if isinstance(events, list) else 0,
    }


def transform(ledger_path: Path, output_path: Path, owner_path: Path | None) -> dict[str, Any]:
    policy_version, repair_event = _load_policy()
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    events = ledger.get("events")
    if not isinstance(events, list):
        raise ValueError("route ledger must contain an events list")
    repaired_events = [repair_event(event) for event in events]
    counts = Counter(event["route"] for event in repaired_events)
    original_counts = Counter(event.get("repair_original_route", "") for event in repaired_events)
    result = {
        "schema": "p11.w2.route-promotion-repair.v2",
        "policy_version": policy_version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_path": str(ledger_path),
        "input_sha256": _sha256(ledger_path),
        "owner_binding": load_owner_binding(owner_path),
        "source_result_count": ledger.get("source_result_count"),
        "candidate_count": ledger.get("candidate_count"),
        "original_route_counts": dict(sorted(original_counts.items())),
        "repaired_route_counts": dict(sorted(counts.items())),
        "events": repaired_events,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--owner-events", type=Path)
    args = parser.parse_args()
    result = transform(args.ledger, args.output, args.owner_events)
    print(json.dumps({
        "policy_version": result["policy_version"],
        "input_sha256": result["input_sha256"],
        "owner_binding": result["owner_binding"],
        "original_route_counts": result["original_route_counts"],
        "repaired_route_counts": result["repaired_route_counts"],
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
