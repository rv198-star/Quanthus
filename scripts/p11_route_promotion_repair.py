#!/usr/bin/env python3
"""Apply the isolated P11 W2 routing and promotion repair policy.

The script only transforms a frozen route ledger. It does not read the network,
production state, or model output. LINK_EVIDENCE_MISSING is terminal and
blocking for the transformed event.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


POLICY_VERSION = "p11-route-promotion-repair.v1"
REQUIRED_TOPICS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "QUANTUM_ENCRYPTION",
        ("量子", "后量子", "post-quantum", "encryption", "加密", "rsa", "密码学"),
        "fixed_view",
    ),
    (
        "ENERGY_OIL",
        ("原油", "石油", "oil", "crude", "opec", "炼油", "refinery", "天然气", "gas", "电价"),
        "fixed_view",
    ),
    (
        "FX",
        ("汇率", "外汇", "fx", "美元兑", "日元", "欧元", "英镑", "rupee", "yen", "dollar"),
        "fixed_view",
    ),
    (
        "MAJOR_INDEX",
        ("指数", "标普", "道指", "纳指", "日经", "恒生", "s&p", "nasdaq", "vix"),
        "fixed_view",
    ),
)
SUPPLY_CHAIN_TERMS = (
    "产业链", "供应链", "半导体", "芯片", "机器人", "产能", "稀土", "收购", "并购",
    "投资", "制造", "算力", "国模", "国芯", "合并", "industry", "supply chain", "semiconductor", "acquisition", "merger", "merge",
)
MACRO_POLICY_TERMS = (
    "央行", "美联储", "关税", "利率", "通胀", "国债", "政策", "监管", "警告",
    "干预", "制裁", "主权", "利差", "pmi", "federal reserve", "tariff", "intervention", "sanction", "sovereign", "spread",
)
IMPACT_TERMS = (
    "%", "暴跌", "大涨", "突破", "跌至", "升至", "breaks", "surge", "falls", "attack",
    "warning", "warns", "forecast", "peak", "invest", "billion", "million", "plan", "rollout",
    "adoption", "accelerated", "计划", "宣布", "启动", "完成", "targets", "risk", "风险",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _text(event: dict[str, Any]) -> str:
    return " ".join(str(event.get(key, "")) for key in ("title", "summary", "content")).lower()


def _matches(text: str, terms: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(term for term in terms if term.lower() in text)


def _link_missing(event: dict[str, Any]) -> tuple[str, ...]:
    required = ("event_id", "source", "source_published_at", "content_sha256")
    return tuple(key for key in required if not str(event.get(key, "")).strip())


def _topic_hits(text: str) -> tuple[dict[str, str], ...]:
    hits: list[dict[str, str]] = []
    for topic, terms, target in REQUIRED_TOPICS:
        matched = _matches(text, terms)
        if matched:
            hits.append({"topic": topic, "target": target, "matched_terms": ",".join(matched)})
    supply = _matches(text, SUPPLY_CHAIN_TERMS)
    if supply:
        hits.append({"topic": "INDUSTRY_SUPPLY_CHAIN", "target": "dynamic_event", "matched_terms": ",".join(supply)})
    macro = _matches(text, MACRO_POLICY_TERMS)
    if macro:
        hits.append({"topic": "MACRO_POLICY", "target": "dynamic_event", "matched_terms": ",".join(macro)})
    return tuple(hits)


def repair_event(event: dict[str, Any]) -> dict[str, Any]:
    text = _text(event)
    missing = _link_missing(event)
    hits = _topic_hits(text)
    impact = _matches(text, IMPACT_TERMS)
    original_route = str(event.get("route", ""))
    repaired = dict(event)
    repaired["repair_policy"] = POLICY_VERSION
    repaired["repair_original_route"] = original_route
    repaired["topic_hits"] = list(hits)
    repaired["impact_markers"] = list(impact)
    if missing:
        repaired.update(
            route="LINK_EVIDENCE_MISSING",
            blocking=True,
            route_reason="LINK_EVIDENCE_MISSING:" + ",".join(missing),
            promotion_target=None,
        )
        return repaired
    if not hits:
        repaired.update(
            route=original_route,
            blocking=False,
            route_reason="UNCHANGED_NO_REPAIR_TOPIC",
            promotion_target=None,
        )
        return repaired
    target = "dynamic_event" if len(hits) > 1 or any(hit["target"] == "dynamic_event" for hit in hits) else hits[0]["target"]
    if impact or original_route == "IN_POOL_NOT_PROMOTED":
        repaired.update(
            route="PROMOTED_DYNAMIC_EVENT" if target == "dynamic_event" else "PROMOTED_FIXED_VIEW",
            blocking=False,
            route_reason="MIN_PROMOTION:" + ",".join(hit["topic"] for hit in hits),
            promotion_target=target,
        )
    else:
        repaired.update(
            route="RETAINED_EVENT_POOL",
            blocking=False,
            route_reason="RETAIN_REQUIRED_TOPIC:" + ",".join(hit["topic"] for hit in hits),
            promotion_target=target,
        )
    return repaired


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
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    events = ledger.get("events")
    if not isinstance(events, list):
        raise ValueError("route ledger must contain an events list")
    repaired_events = [repair_event(event) for event in events]
    counts = Counter(event["route"] for event in repaired_events)
    original_counts = Counter(event.get("repair_original_route", "") for event in repaired_events)
    result = {
        "schema": "p11.w2.route-promotion-repair.v1",
        "policy_version": POLICY_VERSION,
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
