"""Build the P11 global five-card projection from sealed event cards."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

PERSPECTIVES = (
    ("macro_policy", "宏观与政策"),
    ("market_temperature", "市场温度与宽基表现"),
    ("industry_supply_chain", "行业与产业链"),
    ("external_cross_asset", "外部市场与跨资产"),
)


def _score(card: dict[str, Any]) -> Decimal:
    values = [
        value
        for value in card.get("model_confidence", {}).values()
        if value not in (None, "")
    ]
    return max((Decimal(str(value)) for value in values), default=Decimal("0"))


def _candidate(card: dict[str, Any]) -> dict[str, Any]:
    directions = list(card.get("direction", {}).values())
    direction = directions[0] if directions and len(set(directions)) == 1 else "NEUTRAL_OR_UNCLEAR"
    return {
        "event_id": card.get("event", "UNAVAILABLE"),
        "impact_scope": card.get("impact_scope", []),
        "direction": direction,
        "evidence_time": card.get("evidence_time", []),
        "missing_items": card.get("missing_items", []),
        "model_confidence": card.get("model_confidence", {}),
        "status": "JUDGED" if direction != "NEUTRAL_OR_UNCLEAR" else "ABSTAINED",
    }


def build_global_projection(
    event_cards: list[dict[str, Any]],
    *,
    result_date: str,
) -> dict[str, Any]:
    """Return four fixed perspectives plus one dynamic event.

    Missing qualified datasets remain explicit gaps. Event cards are eligible for the
    dynamic slot, but they cannot fill a fixed perspective without its required facts.
    """
    ranked = sorted(event_cards, key=lambda card: (-_score(card), str(card.get("event", ""))))
    dynamic = _candidate(ranked[0]) if ranked else None
    fixed = []
    for key, title in PERSPECTIVES:
        if key == "market_temperature":
            fixed.append(
                {
                    "card_id": f"{result_date}:{key}",
                    "perspective": key,
                    "title": title,
                    "status": "PARTIAL",
                    "fact_summary": "已有宽基事件输入，合格的成交、广度、波动和温度指标缺失。",
                    "missing_items": ["qualified_market_temperature_facts"],
                    "event_ids": [],
                }
            )
        else:
            missing = {
                "macro_policy": "qualified_macro_policy_facts",
                "industry_supply_chain": "industry_code_and_event_cluster_facts",
                "external_cross_asset": "qualified_external_cross_asset_facts",
            }[key]
            fixed.append(
                {
                    "card_id": f"{result_date}:{key}",
                    "perspective": key,
                    "title": title,
                    "status": "UNAVAILABLE",
                    "fact_summary": "当前合格输入不足，保留资料缺口。",
                    "missing_items": [missing],
                    "event_ids": [],
                }
            )
    return {
        "schema": "quanthus.sentiment.global-projection.v1",
        "result_date": result_date,
        "fixed_global_cards": fixed,
        "dynamic_lead_card": dynamic,
        "hard_risk_alerts": [],
        "event_card_count": len(event_cards),
    }
