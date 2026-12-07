"""Build the P11 global five-card projection from sealed event cards."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from quanthus.sentiment.market_temperature_facts import validate_facts_snapshot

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


def _percent_ratio(value: Any) -> str:
    ratio = Decimal(str(value)) * Decimal(100)
    return f"{ratio.quantize(Decimal('0.01'))}%"


def _amount_yi(value: Any) -> str:
    amount = Decimal(str(value)) / Decimal(100000000)
    return f"{amount.quantize(Decimal('0.01'))}亿元"


def _market_temperature_card(result_date: str, facts: dict[str, Any] | None, *, seal_at: str) -> dict[str, Any]:
    base = {
        "card_id": f"{result_date}:market_temperature",
        "perspective": "market_temperature",
        "title": "市场温度与宽基表现",
    }
    if facts is None:
        return {
            **base,
            "status": "UNAVAILABLE",
            "fact_summary": "资料不足：封存前没有同日合格 TDX 日包快照，缺少沪深主要宽基、成交额和涨跌广度。",
            "missing_items": ["沪深主要宽基指数", "成交额", "涨跌广度"],
            "event_ids": [],
            "events": [],
        }
    validate_facts_snapshot(facts, seal_at=seal_at)
    breadth = facts["breadth"]
    turnover = facts["turnover"]
    market_date = facts["market_date"]
    received = facts["knowledge_cutoff"].replace("T", " ")[:16]
    index_parts = []
    for row in facts["broad_indexes"]:
        ratio = row.get("change_ratio")
        direction = "平"
        if ratio is not None and Decimal(str(ratio)) > 0:
            direction = "涨"
        elif ratio is not None and Decimal(str(ratio)) < 0:
            direction = "跌"
        percent = _percent_ratio(ratio).lstrip("-") if ratio is not None else "未知"
        index_parts.append(f"{row['name']}收{row['close']}点，{direction}{percent}")
    fact_summary = (
        f"TDX 日包显示，{market_date} 沪深市场上涨 {breadth['advancing']} 家、"
        f"下跌 {breadth['declining']} 家、平盘 {breadth['unchanged']} 家；"
        f"成交额约 {_amount_yi(turnover['amount_cny'])}。"
        + "；".join(index_parts)
        + f"。数据时点：{market_date} 收盘，整包实际收到 {received}。"
    )
    return {
        **base,
        "status": "READY",
        "fact_summary": fact_summary,
        "missing_items": [],
        "event_ids": [],
        "events": [],
        "market_facts": {
            "schema": facts["schema"],
            "source_used": facts["source_used"],
            "market_date": market_date,
            "knowledge_cutoff": facts["knowledge_cutoff"],
            "breadth": breadth,
            "turnover": turnover,
            "broad_indexes": facts["broad_indexes"],
            "provenance": facts.get("provenance", {}),
        },
    }


def build_global_projection(
    event_cards: list[dict[str, Any]],
    *,
    result_date: str,
    market_facts: dict[str, Any] | None = None,
    seal_at: str | None = None,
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
            if market_facts is not None and seal_at is None:
                raise ValueError("MARKET_FACTS_SEAL_AT_REQUIRED")
            fixed.append(_market_temperature_card(result_date, market_facts, seal_at=seal_at or ""))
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
    market_card = next(card for card in fixed if card["perspective"] == "market_temperature")
    overall = {
        "text": (
            f"市场背景：{market_card['fact_summary']}"
            if market_card["status"] == "READY"
            else "市场背景资料不足：没有合格的 TDX 日包事实，其他新闻输入不因行情缺口受影响。"
        ),
        "market_background_status": market_card["status"],
    }
    return {
        "schema": "quanthus.sentiment.global-projection.v1",
        "result_date": result_date,
        "fixed_global_cards": fixed,
        "dynamic_lead_card": dynamic,
        "hard_risk_alerts": [],
        "event_card_count": len(event_cards),
        "overall_assessment": overall,
    }
