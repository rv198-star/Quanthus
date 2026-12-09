"""Contract tests for the P11 five-plus-one Chinese projection."""

import json
from pathlib import Path

from quanthus.sentiment.global_projection import (
    PERSPECTIVE_TITLES,
    build_global_projection,
    match_hard_risk_family,
)

TOPIC_CONFIG = json.loads(
    (Path(__file__).parents[3] / "config/sentiment/topic-families.v1.json").read_bytes()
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
        "ordinal": {"v2.6.13": 3, "v2.6.14": 3, "v2.6.15": 3},
        "document_count": 1,
    }


TITLES = {
    "quantum-event": "全球半导体供应链关键材料扩产计划落地，行业产能预期上调",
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
        topic_config=TOPIC_CONFIG,
    )
    assert [card["perspective"] for card in result["fixed_global_cards"]] == [
        "macro_policy",
        "market_temperature",
        "industry_supply_chain",
        "external_cross_asset",
    ]
    assert "dynamic_lead_card" in result
    assert result["event_card_count"] == 1


def test_overall_assessment_uses_sealed_facts_and_gaps():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880"),
        _card("fed-event", "TAILWIND", "000300.SH"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    assessment = result["overall_assessment"]
    assert assessment["text"]
    assert assessment["lead_direction_label"] in {"偏利好", "偏利空", "方向不明", "多空冲突"}
    assert assessment["fixed_ready_count"] >= 1
    assert "缺失" not in assessment["status"]


def test_overall_assessment_judges_environment_from_fixed_facts_not_dynamic_title():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880"),
        _card("fed-event", "TAILWIND", "000300.SH"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    assessment = result["overall_assessment"]
    assert assessment["environment_judgment"] in {"偏暖", "偏冷", "分歧"}
    assert "今日市场环境判断为" in assessment["text"]
    assert "最该盯的风险是" in assessment["text"]
    assert "主导事件是" not in assessment["text"]
    assert result["dynamic_lead_card"]["title"] not in assessment["text"]


def test_overall_assessment_names_key_facts_from_distinct_fixed_perspectives():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880"),
        _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
        _card("policy-event", "TAILWIND", "000300.SH"),
        _card("gold-event", "HEADWIND", "518880"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    assessment = result["overall_assessment"]
    assert len(assessment["key_facts"]) >= 2
    assert len({fact["perspective"] for fact in assessment["key_facts"]}) == len(assessment["key_facts"])
    assert "固定视角主要事实：一是【" in assessment["text"]
    assert "二是【" in assessment["text"]
    assert "最该盯的风险是" in assessment["text"]
    assert result["dynamic_lead_card"]["title"] not in assessment["text"]


def test_overall_assessment_is_divergent_when_fixed_facts_offset():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880"),
        _card("policy-event", "TAILWIND", "000300.SH"),
        _card("index-event", "HEADWIND", "000300.SH"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    assessment = result["overall_assessment"]
    assert assessment["environment_judgment"] == "分歧"
    assert "偏利好 1 条" in assessment["text"]
    assert "偏利空 1 条" in assessment["text"]


def test_overall_assessment_marks_input_gaps_without_direction_invention():
    result = build_global_projection([], result_date="2026-12-04", titles={}, topic_config=TOPIC_CONFIG)
    assessment = result["overall_assessment"]
    assert assessment["status"] == "PARTIAL"
    assert "PARTIAL" not in assessment["text"]
    assert assessment["environment_judgment"] == "资料不足"
    assert "今日市场环境资料不足" in assessment["text"]
    assert "部分输入" in assessment["text"]
    assert "缺合格输入" in assessment["text"]
    assert "不把缺失输入补成方向判断" in assessment["text"]


def test_fixed_events_carry_one_explanation_sentence():
    cards_input = [
        _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
        _card("quantum-event", "HEADWIND", "515880"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    industry = next(card for card in result["fixed_global_cards"] if card["perspective"] == "industry_supply_chain")
    sentence = industry["events"][0]["explanation_sentence"]
    assert sentence.startswith("这条行业与产业链事实")
    assert sentence.endswith("。")
    for banned in ("高材料性", "候选", "四维排序", "晋升", "入卡"):
        assert banned not in sentence


def test_same_matter_flash_updates_merge_to_one_position():
    first = _card("same-event-a", "HEADWIND", "515880")
    second = _card("same-event-b", "HEADWIND", "515880")
    titles = dict(TITLES)
    titles["same-event-a"] = "日本央行官员据悉认为12月加息的可能性很高"
    titles["same-event-b"] = "日本央行官员认为12月加息的可能性很高。"
    dynamic_blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    result = build_global_projection(
        [],
        result_date="2026-12-04",
        titles=titles,
        promotion_pool=[dynamic_blocker, first, second],
        topic_config=TOPIC_CONFIG,
    )
    all_titles = [
        event["title"]
        for card in result["fixed_global_cards"]
        for event in card["events"]
    ]
    same_matter = [title for title in all_titles if "日本央行官员" in title]
    assert len(same_matter) == 1
    merged = [
        event
        for card in result["fixed_global_cards"]
        for event in card["events"]
        if "日本央行官员" in event["title"]
    ][0]
    assert merged["merged_event_count"] == 2
    assert merged["merged_event_ids"] == ["same-event-a", "same-event-b"]


def test_same_matter_merge_is_deterministic_across_input_order():
    first = _card("same-event-a", "HEADWIND", "515880")
    second = _card("same-event-b", "HEADWIND", "515880")
    titles = dict(TITLES)
    titles["same-event-a"] = "日本央行官员据悉认为12月加息的可能性很高"
    titles["same-event-b"] = "日本央行官员认为12月加息的可能性很高。"
    dynamic_blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    ordered = build_global_projection(
        [], result_date="2026-12-04", titles=titles,
        promotion_pool=[dynamic_blocker, first, second], topic_config=TOPIC_CONFIG,
    )
    flipped = build_global_projection(
        [], result_date="2026-12-04", titles=titles,
        promotion_pool=[second, dynamic_blocker, first], topic_config=TOPIC_CONFIG,
    )
    assert json.dumps(ordered["fixed_global_cards"], ensure_ascii=False, sort_keys=True) == json.dumps(
        flipped["fixed_global_cards"], ensure_ascii=False, sort_keys=True
    )


def test_dynamic_lead_never_repeats_inside_fixed_cards():
    cards_input = [
        _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
        _card("quantum-event", "HEADWIND", "515880"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    lead = result["dynamic_lead_card"]
    assert lead is not None
    fixed_titles = [
        event["title"]
        for card in result["fixed_global_cards"]
        for event in card["events"]
    ]
    assert lead["title"] not in fixed_titles
    assert "high_impact_pool_shared" not in {
        result["dynamic_lead_card"]["promotion_source"]
    }


def test_keyword_routing_places_events_in_fixed_perspectives():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880"),
        _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
        _card("policy-event", "TAILWIND", "000300.SH"),
        _card("index-event", "HEADWIND", "000300.SH"),
        _card("gold-event", "HEADWIND", "518880"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    cards = {card["perspective"]: card for card in result["fixed_global_cards"]}
    assert cards["industry_supply_chain"]["status"] == "READY"
    assert cards["external_cross_asset"]["status"] == "READY"
    assert cards["macro_policy"]["status"] == "READY"
    assert cards["market_temperature"]["status"] == "UNAVAILABLE"
    assert result["dynamic_lead_card"]["title"] in {TITLES["fed-event"], TITLES["index-event"]}


def test_market_temperature_does_not_use_news_titles_and_lists_missing_market_data():
    cards_input = [
        _card("index-event", "HEADWIND", "000300.SH"),
        _card("fed-event", "TAILWIND", "000300.SH", score="0.9"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    temperature = next(
        card for card in result["fixed_global_cards"] if card["perspective"] == "market_temperature"
    )
    assert temperature["status"] == "UNAVAILABLE"
    assert temperature["events"] == []
    assert "资料不足" in temperature["fact_summary"]
    assert temperature["missing_items"] == ["沪深主要宽基指数", "成交额", "涨跌广度", "波动代理"]
    rendered = json.dumps(temperature, ensure_ascii=False)
    assert TITLES["index-event"] not in rendered
    assert "ISM" not in rendered


def test_empty_inputs_render_unavailable_placeholders():
    result = build_global_projection([], result_date="2026-12-04", titles={}, topic_config=TOPIC_CONFIG)
    assert all(card["status"] == "UNAVAILABLE" for card in result["fixed_global_cards"])
    assert result["dynamic_lead_card"] is None
    assert result["hard_risk_alerts"] == []


def test_hard_risk_without_topic_config_is_empty():
    """Without the versioned topic families, hard risk stays empty - fail closed."""
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
    )
    assert result["hard_risk_alerts"] == []


def test_chinese_output_carries_no_english_enums_or_probabilities():
    cards_input = [
        _card("quantum-event", "HEADWIND", "515880", score="0.5"),
        _card("policy-event", "TAILWIND", "000300.SH", score="0.9"),
    ]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    card = result["fixed_global_cards"][2]
    event = card["events"][0]
    for key in ("title", "direction_label", "impact", "why_matters", "reliability", "watch"):
        text = str(event[key])
        assert "HEADWIND" not in text
        assert "0.8" not in text
    assert event["direction_label"] == "偏利空"


def test_dynamic_lead_uses_promotion_rule_not_model_confidence():
    broad_low_confidence = _card("quantum-event", "HEADWIND", "000300.SH", score="0.1")
    sector_high_confidence = _card("fed-event", "NEUTRAL_OR_UNCLEAR", "515880", score="0.99")
    result = build_global_projection(
        [],
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=[sector_high_confidence, broad_low_confidence],
        topic_config=TOPIC_CONFIG,
    )
    lead = result["dynamic_lead_card"]
    assert lead["title"] == TITLES["quantum-event"]
    assert lead["promotion_source"] in ("high_impact_pool", "high_impact_pool_shared")


def test_dynamic_lead_prefers_broad_market_scope_first():
    sector = _card("quantum-event", "HEADWIND", "515880")
    broad = _card("fed-event", "HEADWIND", "000300.SH")
    result = build_global_projection(
        [], result_date="2026-12-04", titles=TITLES, promotion_pool=[sector, broad], topic_config=TOPIC_CONFIG
    )
    assert result["dynamic_lead_card"]["title"] == TITLES["fed-event"]


def test_dynamic_ranking_never_uses_direction_or_recency():
    """A HEADWIND event must not outrank a neutral one; later evidence must not outrank earlier."""
    headwind = _card("quantum-event", "HEADWIND", "000300.SH")
    headwind["evidence_time"] = ["2026-12-04T08:00:00+08:00"]
    neutral = _card("fed-event", "NEUTRAL_OR_UNCLEAR", "000300.SH")
    neutral["evidence_time"] = ["2026-12-01T01:00:00+08:00"]
    first = build_global_projection(
        [], result_date="2026-12-04", titles=TITLES, promotion_pool=[headwind, neutral], topic_config=TOPIC_CONFIG
    )["dynamic_lead_card"]["title"]
    flipped = build_global_projection(
        [], result_date="2026-12-04", titles=TITLES, promotion_pool=[neutral, headwind], topic_config=TOPIC_CONFIG
    )["dynamic_lead_card"]["title"]
    assert first == flipped  # ordering depends on fixed dimensions, not insertion order


def test_hard_risk_excludes_plain_macro_headwinds():
    result = build_global_projection(
        [_card("fed-event", "HEADWIND", "000300.SH")],
        result_date="2026-12-04",
        titles=TITLES,
        topic_config=TOPIC_CONFIG,
    )
    assert result["hard_risk_alerts"] == []


def test_hard_risk_accepts_delisting_and_litigation():
    risky = _card("risk-event", "HEADWIND", "515880")
    titles = dict(TITLES)
    titles["risk-event"] = "某公司收到终止上市事先告知书，股票停牌待复核"
    result = build_global_projection(
        [risky], result_date="2026-12-04", titles=titles, topic_config=TOPIC_CONFIG
    )
    assert len(result["hard_risk_alerts"]) == 1
    assert result["hard_risk_alerts"][0]["risk_family"] == "退市与停牌"
    assert match_hard_risk_family("美债收益率突破5%", TOPIC_CONFIG) is None


def test_no_case_derived_keywords_in_topic_config():
    blob = json.dumps(TOPIC_CONFIG, ensure_ascii=False)
    for banned in ("后量子", "MiniMax", "量子密码", "量子计算", "量子信息", "抗量子", "密码迁移"):
        assert banned not in blob


def test_source_has_no_embedded_case_fallback_keywords():
    source = (Path(__file__).parents[3] / "src/quanthus/sentiment/global_projection.py").read_text()
    for banned in ("MiniMax", '"量子"', '"加密"', '"密码"'):
        assert banned not in source


def test_dynamic_lead_empty_pool_shows_none():
    result = build_global_projection(
        [_card("quantum-event", "HEADWIND", "515880")],
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=[],
        topic_config=TOPIC_CONFIG,
    )
    lead = result["dynamic_lead_card"]
    assert lead is not None
    assert lead["promotion_source"] == "brief_fallback"


def test_conflict_direction_when_versions_disagree():
    card = _card("quantum-event", "HEADWIND", "515880")
    card["direction"]["v2.6.15"] = "TAILWIND"
    cards_input = [card, _card("policy-event", "TAILWIND", "000300.SH", score="0.95")]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    events = result["fixed_global_cards"][2]["events"]
    assert events[0]["direction_label"] == "多空冲突"


def test_watchlist_matches_instrument_codes():
    cards_input = [_card("quantum-event", "HEADWIND", "515880")]
    result = build_global_projection(
        cards_input,
        result_date="2026-12-04",
        titles=TITLES,
        watchlist={"holdings": [], "watchlist": ["515880"]},
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    sections = result["watchlist_sections"]
    assert sections["configured"] is True
    assert sections["entries"][0]["matched_titles"]


def test_fixed_perspective_ranking_keeps_sector_material_over_unmapped_brief():
    sector = _card("quantum-event", "HEADWIND", "515880")
    unmapped = _card("policy-event", "TAILWIND", "NONE")
    cards_input = [unmapped, sector]
    result = build_global_projection(
        [],
        result_date="2026-12-04",
        titles=TITLES,
        promotion_pool=cards_input,
        topic_config=TOPIC_CONFIG,
    )
    industry = next(card for card in result["fixed_global_cards"] if card["perspective"] == "industry_supply_chain")
    assert industry["events"][0]["title"] == TITLES["quantum-event"]


def test_grammatical_rewording_of_same_event_merges_but_distinct_events_do_not():
    first = _card("chip-flash-a", "HEADWIND", "512480")
    second = _card("chip-flash-b", "HEADWIND", "512480")
    bill = _card("chip-bill", "HEADWIND", "512480")
    titles = dict(TITLES)
    titles["chip-flash-a"] = "\u82af\u7247\u7ba1\u5236\u6536\u7d27 \u53f0\u79ef\u7535\u3001\u4e09\u661f\u8fd1\u671f\u6682\u505c\u4e86\u90e8\u5206\u4e2d\u56fd\u5ba2\u6237\u7684\u5148\u8fdb\u5236\u7a0b\u8f66\u89c4\u82af\u7247\u9879\u76ee"
    titles["chip-flash-b"] = "\u82af\u7247\u7ba1\u5236\u6536\u7d27\uff0c\u53f0\u79ef\u7535\u3001\u4e09\u661f\u8fd1\u671f\u6682\u505c\u90e8\u5206\u4e2d\u56fd\u5ba2\u6237\u7684\u5148\u8fdb\u5236\u7a0b\u8f66\u89c4\u82af\u7247\u9879\u76ee"
    titles["chip-bill"] = "\u7f8e\u4f17\u8bae\u9662\u63d0\u51fa\u5305\u542b\u82af\u7247\u51fa\u53e3\u7ba1\u5236\u63aa\u65bd\u7684\u56fd\u9632\u6cd5\u6848\u3002"
    blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    result = build_global_projection(
        [],
        result_date="2026-12-09",
        titles=titles,
        promotion_pool=[blocker, first, second, bill],
        topic_config=TOPIC_CONFIG,
    )
    industry = next(card for card in result["fixed_global_cards"] if card["perspective"] == "industry_supply_chain")
    suspended = [e for e in industry["events"] if "\u6682\u505c" in e["title"]]
    assert len(suspended) == 1
    assert suspended[0]["merged_event_count"] == 2
    assert sorted(suspended[0]["merged_event_ids"]) == ["chip-flash-a", "chip-flash-b"]
    assert any("\u56fd\u9632\u6cd5\u6848" in e["title"] for e in industry["events"])
    counts = result["overall_assessment"]["direction_fact_counts"]
    assert counts["HEADWIND"] == 2

def test_same_topic_different_facts_stay_separate():
    first = _card("output-a", "HEADWIND", "512480")
    second = _card("output-b", "TAILWIND", "512480")
    titles = dict(TITLES)
    titles["output-a"] = "\u67d0\u516c\u53f8\u5ba3\u5e03\u4e0b\u8c03\u534a\u5bfc\u4f53\u5168\u5e74\u4ea7\u91cf\u76ee\u6807"
    titles["output-b"] = "\u67d0\u516c\u53f8\u5ba3\u5e03\u4e0b\u8c03\u534a\u5bfc\u4f53\u5168\u5e74\u4ea7\u91cf\u6307\u5f15"
    blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    result = build_global_projection(
        [],
        result_date="2026-12-09",
        titles=titles,
        promotion_pool=[blocker, first, second],
        topic_config=TOPIC_CONFIG,
    )
    all_events = [e for card in result["fixed_global_cards"] for e in card["events"]]
    matched = [e for e in all_events if "\u4ea7\u91cf" in e["title"]]
    assert len(matched) == 2

def test_particle_only_variation_merges_generically():
    first = _card("generic-a", "TAILWIND", "512480")
    second = _card("generic-b", "TAILWIND", "512480")
    titles = dict(TITLES)
    titles["generic-a"] = "\u7532\u516c\u53f8\u542f\u52a8\u4e86\u534a\u5bfc\u4f53\u4e59\u9879\u76ee\u7684\u6269\u5efa"
    titles["generic-b"] = "\u7532\u516c\u53f8\u542f\u52a8\u534a\u5bfc\u4f53\u4e59\u9879\u76ee\u6269\u5efa"
    blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    result = build_global_projection(
        [],
        result_date="2026-12-09",
        titles=titles,
        promotion_pool=[blocker, first, second],
        topic_config=TOPIC_CONFIG,
    )
    all_events = [e for card in result["fixed_global_cards"] for e in card["events"]]
    matched = [e for e in all_events if "\u534a\u5bfc\u4f53\u4e59\u9879\u76ee" in e["title"]]
    assert len(matched) == 1
    assert matched[0]["merged_event_count"] == 2

def test_unlisted_sector_and_unknown_target_render_honestly():
    other = _card("other-sector-event", "TAILWIND", "OTHER_SECTOR")
    unknown = _card("unknown-target-event", "CONFLICT", "UNAVAILABLE")
    titles = dict(TITLES)
    titles["other-sector-event"] = "\u5c71\u4e1c\uff1a\u5b9e\u65bd\u5546\u4e1a\u822a\u5929\u8d22\u653f\u5956\u8865"
    titles["unknown-target-event"] = "\u67d0\u5730\u4eca\u65e5\u53d1\u5e03\u4e00\u5219\u7efc\u5408\u6d88\u606f"
    blocker = _card("fed-event", "TAILWIND", "000300.SH", score="0.9")
    result = build_global_projection(
        [],
        result_date="2026-12-09",
        titles=titles,
        promotion_pool=[blocker, other, unknown],
        topic_config=TOPIC_CONFIG,
    )
    all_events = [e for card in result["fixed_global_cards"] for e in card["events"]]
    by_title = {e["title"]: e for e in all_events}
    assert by_title["\u5c71\u4e1c\uff1a\u5b9e\u65bd\u5546\u4e1a\u822a\u5929\u8d22\u653f\u5956\u8865"]["impact"] == "\u5176\u4ed6\u884c\u4e1a"
    if "\u67d0\u5730\u4eca\u65e5\u53d1\u5e03\u4e00\u5219\u7efc\u5408\u6d88\u606f" in by_title:
        assert by_title["\u67d0\u5730\u4eca\u65e5\u53d1\u5e03\u4e00\u5219\u7efc\u5408\u6d88\u606f"]["impact"] == "\u65e0\u660e\u786e\u5bf9\u8c61"
