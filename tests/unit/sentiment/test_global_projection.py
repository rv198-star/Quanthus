from quanthus.sentiment.global_projection import build_global_projection


def facts_fixture():
    return {
        "schema": "quanthus.sentiment.market-temperature-facts.v1",
        "market_date": "2026-12-07",
        "knowledge_cutoff": "2026-12-07T14:24:03+00:00",
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "security_id": "sh.000001", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "security_id": "sz.399001", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "security_id": "sh.000300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "security_id": "sz.399006", "close": "2301.0727", "change_ratio": "-0.022521"},
        ],
        "provenance": {"endpoint": "https://example.test/tdx.zip"},
    }


def test_projection_keeps_four_fixed_views_when_facts_are_missing():
    result = build_global_projection(
        [
            {
                "event": "event-a",
                "impact_scope": ["000300.SH"],
                "direction": {"v2.6.13": "HEADWIND"},
                "model_confidence": {"v2.6.13": "0.8"},
                "evidence_time": ["2026-12-04T05:00:00+08:00"],
            }
        ],
        result_date="2026-12-04",
    )
    assert [card["perspective"] for card in result["fixed_global_cards"]] == [
        "macro_policy",
        "market_temperature",
        "industry_supply_chain",
        "external_cross_asset",
    ]
    assert result["dynamic_lead_card"]["event_id"] == "event-a"


def test_market_temperature_uses_tdx_background_without_event_creation():
    result = build_global_projection(
        [],
        result_date="2026-12-08",
        market_facts=facts_fixture(),
        seal_at="2026-12-08T09:29:00+08:00",
    )
    card = next(item for item in result["fixed_global_cards"] if item["perspective"] == "market_temperature")
    assert card["status"] == "READY"
    assert "上涨 1534 家" in card["fact_summary"]
    assert "下跌 3554 家" in card["fact_summary"]
    assert "15738.84亿元" in card["fact_summary"]
    assert "上证指数收3600.6209点" in card["fact_summary"]
    assert card["events"] == []
    assert result["overall_assessment"]["market_background_status"] == "READY"
    assert "市场背景：TDX 日包" in result["overall_assessment"]["text"]


def test_late_market_facts_fail_closed_before_rendering():
    facts = facts_fixture()
    facts["knowledge_cutoff"] = "2026-12-08T09:30:00+08:00"
    try:
        build_global_projection(
            [],
            result_date="2026-12-08",
            market_facts=facts,
            seal_at="2026-12-08T09:29:00+08:00",
        )
    except ValueError as exc:
        assert "KNOWLEDGE_AFTER_SEAL" in str(exc)
    else:
        raise AssertionError("late facts rendered")


def test_missing_market_facts_leave_only_temperature_unavailable():
    result = build_global_projection([], result_date="2026-12-08")
    card = next(item for item in result["fixed_global_cards"] if item["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
    assert "TDX 日包" in card["fact_summary"]
    assert result["overall_assessment"]["market_background_status"] == "UNAVAILABLE"
