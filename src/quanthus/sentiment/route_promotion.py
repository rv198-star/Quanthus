"""Production routing and promotion repair for the P11 daily operator entry.

The repair layer consumes rows already bound inside SEALED/FORECASTS.json. It
is deterministic, versioned and free of case-derived keywords: it reclassifies
route/promotion disposition for evidence-complete rows using generic topic
families, then the renderer decides fixed-view ownership through the separate
versioned topic-family configuration. Missing link evidence blocks the row.
"""

from __future__ import annotations

from typing import Any

POLICY_VERSION = "p11-route-promotion-repair.v2"

GENERIC_TOPICS: tuple[tuple[str, tuple[str, ...], str], ...] = (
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


def _text(event: dict[str, Any]) -> str:
    return " ".join(str(event.get(key, "")) for key in ("title", "summary", "content")).lower()


def _matches(text: str, terms: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(term for term in terms if term.lower() in text)


def _link_missing(event: dict[str, Any]) -> tuple[str, ...]:
    required = ("event_id", "source", "source_published_at", "content_sha256")
    return tuple(key for key in required if not str(event.get(key, "")).strip())


def _topic_hits(text: str) -> tuple[dict[str, str], ...]:
    hits: list[dict[str, str]] = []
    for topic, terms, target in GENERIC_TOPICS:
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
    """Classify one evidence row into the production route/promotion contract."""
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


def repair_merged_card(card: dict[str, Any], title: str) -> dict[str, Any]:
    """Apply the repair contract to one merged sealed forecast card."""
    ordinals = [v for v in (card.get("ordinal") or {}).values() if isinstance(v, int)]
    evidence_times = sorted(str(t) for t in card.get("evidence_time", []) if t)
    content_hashes = card.get("content_sha256") or []
    content_hash = str(content_hashes[0]) if isinstance(content_hashes, list) and content_hashes else str(content_hashes or "")
    event = {
        "event_id": str(card.get("event", "")),
        "source": "sealed-forecast",
        "source_published_at": evidence_times[0] if evidence_times else "",
        "content_sha256": content_hash,
        "title": title,
        "route": "IN_POOL_NOT_PROMOTED" if max(ordinals or [0]) >= 2 else "FILTERED_LOW_VALUE",
    }
    return repair_event(event)


def repair_promotion_pool(cards: list[dict[str, Any]], titles: dict[str, Any]) -> dict[str, Any]:
    """Return repaired rows and counts for the merged promotion pool."""
    rows = []
    counts: dict[str, int] = {}
    for card in cards:
        record = titles.get(str(card.get("event", "")))
        title = record.get("title", "") if isinstance(record, dict) else str(record or "")
        repaired = repair_merged_card(card, title)
        route = str(repaired["route"])
        counts[route] = counts.get(route, 0) + 1
        rows.append({"card": card, "repair": repaired})
    return {
        "schema": "p11.route-promotion-repair-result.v2",
        "policy_version": POLICY_VERSION,
        "candidate_count": len(cards),
        "route_counts": dict(sorted(counts.items())),
        "rows": rows,
    }
