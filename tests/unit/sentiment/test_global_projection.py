from quanthus.sentiment.global_projection import build_global_projection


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
