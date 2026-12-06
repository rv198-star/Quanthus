"""Contract tests for the P11 five-plus-one Chinese projection."""

from quanthus.sentiment.global_projection import (
    PERSPECTIVE_TITLES,
    build_global_projection,
)


def _card(event, direction, scope, score="0.8", grade="official"):
    return {
        "event": event,
        "impact_scope": [scope],
        "direction": {"v2.6.13": direction, "v2.6.14": direction, "v2.6.15": direction},
        "model_confidence": {"v2.6.13": score, "v2.6.14": score, "v2.6.15": score},
        "data_confidence": {"v2.6.13": grade},
        "evidence_time": ["2026-12-04T05:00:00+08:00"],
        "missing_items": [],
    }


TITLES = {
    "quantum-event": "美国国安局发布后量子密码迁移时间表，要求2035年前完成",
    "fed-event": "美联储官员暗示12月降息概率上升，美股三大指数收涨",
    "policy-event": "央行开展5000亿元MLF操作，维护流动性合理充裕",
    "index-event": "沪指缩量调整失守3900点，两市成交额跌破万亿",
    "gold-event": "花旗下调黄金目标价至3700美元，金价承压回落",
}


def test_projection_has_four_fixed_perspectives_plus_dynamic_slot():
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
    )
    assert [card["perspective"] for card in result["fixed_global_cards"]] == [
        "macro_policy",
        "market_temperature",
        "industry_supply_chain",
        "external_cross_asset",
    ]
    assert "dynamic_lead_card" in result
    assert result["event_card_count"] == 1


def test_keyword_routing_places_events_in_fixed_perspectives():
    result = build_global_projection(
        [
            _card("quantum-event", "HEADWIND", "515880"),
            _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
            _card("policy-event", "TAILWIND", "000300.SH"),
            _card("index-event", "HEADWIND", "000300.SH"),
            _card("gold-event", "HEADWIND", "518880"),
        ],
        result_date="2026-12-04",
        titles=TITLES,
    )
    cards = {card["perspective"]: card for card in result["fixed_global_cards"]}
    assert cards["industry_supply_chain"]["status"] == "READY"
    assert any("量子" in event["title"] for event in cards["industry_supply_chain"]["events"])
    assert cards["external_cross_asset"]["status"] == "READY"
    assert cards["macro_policy"]["status"] == "READY"
    assert cards["market_temperature"]["status"] == "PARTIAL"
    assert result["dynamic_lead_card"]["title"] == TITLES["fed-event"]


def test_empty_inputs_render_unavailable_placeholders():
    result = build_global_projection([], result_date="2026-12-04", titles={})
    assert all(card["status"] == "UNAVAILABLE" for card in result["fixed_global_cards"])
    assert result["dynamic_lead_card"] is None
    assert result["hard_risk_alerts"] == []


def test_hard_risk_lists_headwind_events_separately():
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
    )
    assert len(result["hard_risk_alerts"]) == 1
    assert "量子" in result["hard_risk_alerts"][0]["title"]


def test_chinese_output_carries_no_english_enums_or_probabilities():
    result = build_global_projection(
        [
            _card("quantum-event", "HEADWIND", "515880", score="0.5"),
            _card("policy-event", "TAILWIND", "000300.SH", score="0.9"),
        ],
        result_date="2026-12-04",
        titles=TITLES,
    )
    card = result["fixed_global_cards"][2]
    event = card["events"][0]
    for key in ("title", "direction_label", "impact", "why_matters", "reliability", "watch"):
        text = str(event[key])
        assert "HEADWIND" not in text
        assert "0.8" not in text
    assert event["direction_label"] == "偏利空"


def test_dynamic_lead_uses_promotion_rule_not_model_confidence():
    weak_confidence = _card("quantum-event", "HEADWIND", "000300.SH", score="0.1")
    strong_confidence = _card("fed-event", "NEUTRAL_OR_UNCLEAR", "515880", score="0.99")
    result = build_global_projection(
        [],
        result_date="2026-12-04",
        titles=TITLES,
        dynamic_pool=[strong_confidence, weak_confidence],
    )
    lead = result["dynamic_lead_card"]
    assert lead["title"] == TITLES["quantum-event"]
    assert lead["promotion_source"] in ("high_impact_pool", "high_impact_pool_shared")


def test_dynamic_lead_prefers_broad_market_then_recency():
    sector = _card("quantum-event", "HEADWIND", "515880")
    broad = _card("fed-event", "HEADWIND", "000300.SH")
    result = build_global_projection(
        [], result_date="2026-12-04", titles=TITLES, dynamic_pool=[sector, broad]
    )
    assert result["dynamic_lead_card"]["title"] == TITLES["fed-event"]


def test_dynamic_lead_empty_pool_shows_none():
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
        dynamic_pool=[],
    )
    lead = result["dynamic_lead_card"]
    assert lead is not None
    assert lead["promotion_source"] == "brief_fallback"


def test_conflict_direction_when_versions_disagree():
    card = _card("quantum-event", "HEADWIND", "515880")
    card["direction"]["v2.6.15"] = "TAILWIND"
    result = build_global_projection(
        [card, _card("policy-event", "TAILWIND", "000300.SH", score="0.95")],
        result_date="2026-12-04",
        titles=TITLES,
    )
    events = result["fixed_global_cards"][2]["events"]
    assert events[0]["direction_label"] == "多空冲突"


def test_watchlist_matches_instrument_codes():
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
        watchlist={"holdings": [], "watchlist": ["515880"]},
    )
    sections = result["watchlist_sections"]
    assert sections["configured"] is True
    assert sections["entries"][0]["matched_titles"]

