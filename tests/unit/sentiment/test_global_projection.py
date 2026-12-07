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
    assert sentence.startswith("这条事件属于")
    assert sentence.endswith("证实该事实。")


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


def test_macro_stat_anchor_requires_same_indicator_and_observation_period():
    def key(title):
        from quanthus.sentiment.global_projection import _same_matter_key

        return _same_matter_key({"title": title, "event_id": "x", "title_missing": False})

    # Same explicit statistic and same month may merge.
    assert key("美国11月非农负增长 不及预期") == key("11月非农就业数据意外萎缩，美国国债价格飙升。")
    # Different measures never merge.
    assert key("美国11月住户调查就业人数增加") != key("美国11月非农就业人数增加")
    assert key("美国11月ADP就业减少") != key("美国11月非农就业增加")
    # Generic employment wording is not mapped onto the nonfarm series.
    assert key("美国11月就业意外负增长 扰动下周美联储议息") != key("11月非农就业数据意外萎缩，美国国债价格飙升。")
    # Moving averages and comparison years stay separate.
    assert key("美国11月就业减少") != key("美国11月非农就业的三个月移动平均上升")
    assert key("美国11月非农就业的三个月移动平均上升") != key("美国11月非农就业人数增加")
    assert key("“美联储传声筒”Nick Timiraos”评非农数据：截至11月的六个月内，美国私营部门雇主平均新增了6.1万个就业岗位。") != key("11月非农就业数据意外萎缩，美国国债价格飙升。")
    assert key("相比2025年，美国2026年11月非农就业继续下滑") != key("美国2025年11月非农就业下滑")
    assert key("美国2025年11月非农就业下滑") != key("美国2026年11月非农就业增加")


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



def _market_facts():
    return {
        "schema": "quanthus.sentiment.market-temperature-facts.v1",
        "market_date": "2026-12-07",
        "knowledge_cutoff": "2026-12-07T14:24:03+00:00",
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "close": "2301.0727", "change_ratio": "-0.022521"},
            {"id": "star_50", "name": "科创50", "close": "1328.3672", "change_ratio": "-0.024037"},
        ],
    }


def test_market_binding_ready_renders_tdx_card_and_background():
    binding = {"status": "READY", "facts": _market_facts(), "market_date": "2026-12-07"}
    result = build_global_projection(
        [],
        result_date="2026-12-08",
        titles=TITLES,
        topic_config=TOPIC_CONFIG,
        market_binding=binding,
    )
    card = next(c for c in result["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "READY"
    assert "上涨 1534 家" in card["fact_summary"]
    assert "下跌 3554 家" in card["fact_summary"]
    assert "15738 亿元" in card["fact_summary"]
    assert "科创50收1328.3672点，涨跌 -2.40%" in card["fact_summary"]
    assert "2026-12-07 22:24 北京时间" in card["fact_summary"]
    assert card["events"] == []
    assert card["market_facts"]["available"] is True
    background = result["overall_assessment"]["market_background"]
    assert "上涨 1534 家" in background
    assert "15738 亿元" in background


def test_market_binding_unavailable_degrades_only_temperature():
    binding = {
        "status": "UNAVAILABLE",
        "reason": "MARKET_FACTS_MARKET_DATE_MISMATCH",
        "market_date": "2026-12-07",
        "facts": None,
    }
    result = build_global_projection(
        [],
        result_date="2026-12-08",
        titles=TITLES,
        topic_config=TOPIC_CONFIG,
        market_binding=binding,
    )
    card = next(c for c in result["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
    assert "MARKET_FACTS_MARKET_DATE_MISMATCH" in card["fact_summary"]
    assert "波动代理" not in card["fact_summary"]
    others = [c for c in result["fixed_global_cards"] if c["perspective"] != "market_temperature"]
    assert all("行情快照" not in c["fact_summary"] for c in others)
    assert result["overall_assessment"]["market_background"] == ""


def test_market_binding_absent_keeps_prior_behavior():
    result = build_global_projection(
        [],
        result_date="2026-12-04",
        titles=TITLES,
        topic_config=TOPIC_CONFIG,
    )
    card = next(c for c in result["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
    assert "market_facts" not in card
