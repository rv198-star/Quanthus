"""Offline contracts for the model-generated explanation layer."""

import json

from quanthus.sentiment.explanations import (
    EXPLANATION_FIELDS,
    PLACEHOLDER,
    apply_explanations,
    parse_generated_json,
    validate_explanation,
)


def _projection():
    event = {
        "event_id": "matter-1",
        "title": "央行开展5000亿元MLF操作，维护流动性合理充裕",
        "direction_label": "偏利好",
        "impact": "全市场（沪深 300）",
        "reliability": "官方或一手披露；三个版本方向一致；证据时点 2026-12-01 08:00",
        "evidence_time": ["2026-12-01T08:00:00+08:00"],
        "explanation_sentence": PLACEHOLDER,
        "why_matters": PLACEHOLDER,
        "watch": PLACEHOLDER,
    }
    return {
        "fixed_global_cards": [{"title": "宏观与政策", "events": [event]}],
        "dynamic_lead_card": None,
        "hard_risk_alerts": [],
    }


def _valid_values():
    return {
        "explanation_sentence": "央行开展5000亿元MLF操作直接补充银行体系流动性，事实指向流动性投放加码。",
        "why_matters": "央行MLF操作影响全市场（沪深 300）的资金预期，投放规模关系短端流动性和风险偏好。",
        "watch": "接下来看央行后续MLF续作规模、利率和公开市场净投放是否延续本次5000亿元投放方向。",
    }


def test_generator_output_replaces_all_three_fields_without_template():
    projection = _projection()
    values = _valid_values()

    def generator(messages):
        return json.dumps({"items": [{"id": "0", **values}]}, ensure_ascii=False)

    result = apply_explanations(projection, generator=generator, update_cache={})
    event = result["fixed_global_cards"][0]["events"][0]
    assert event["explanation_status"] == "MODEL_GENERATED"
    for field in EXPLANATION_FIELDS:
        assert event[field] == values[field]
        assert "这条事件属于" not in event[field]
    assert result["explanation_layer"]["missing_count"] == 0


def test_failed_generator_leaves_explicit_placeholder():
    def generator(messages):
        raise RuntimeError("offline")

    result = apply_explanations(_projection(), generator=generator, update_cache={})
    event = result["fixed_global_cards"][0]["events"][0]
    assert event["explanation_status"] == "MISSING"
    for field in EXPLANATION_FIELDS:
        assert event[field] == PLACEHOLDER
    assert result["explanation_layer"]["missing_count"] == 1


def test_invalid_model_output_is_not_cached_or_displayed():
    invalid = {
        "explanation_sentence": "建议买入相关资产。",
        "why_matters": "这与事实无关。",
        "watch": "看市场。",
    }
    cache = {}

    def generator(messages):
        return json.dumps({"items": [{"id": "0", **invalid}]}, ensure_ascii=False)

    result = apply_explanations(_projection(), generator=generator, update_cache=cache)
    event = result["fixed_global_cards"][0]["events"][0]
    assert event["explanation_status"] == "MISSING"
    assert cache == {}
    assert result["explanation_layer"]["missing_count"] == 1


def test_cache_hit_needs_no_generator():
    projection = _projection()
    probe = apply_explanations(projection, generator=lambda messages: json.dumps({"items": [{"id": "0", **_valid_values()}]}, ensure_ascii=False), update_cache={})
    # Recreate key through a first generated cache by calling with mutable cache.
    cache = {}
    apply_explanations(projection, generator=lambda messages: json.dumps({"items": [{"id": "0", **_valid_values()}]}, ensure_ascii=False), update_cache=cache)
    assert len(cache) == 1
    result = apply_explanations(projection, cache=cache, generator=None)
    event = result["fixed_global_cards"][0]["events"][0]
    assert event["explanation_status"] == "MODEL_GENERATED"
    assert result["explanation_layer"]["cache_used"] is True


def test_validation_rejects_unsupported_ascii_numbers():
    row = {
        "title": "央行开展5000亿元MLF操作",
        "direction_label": "偏利好",
        "impact": "全市场",
        "reliability": "官方",
        "perspective": "宏观与政策",
    }
    values = _valid_values()
    values["watch"] = "接下来看2027年1月15日是否继续操作。"
    errors = validate_explanation(row, values)
    assert any(error.endswith("UNSUPPORTED_ASCII") for error in errors)


def test_parse_generated_json_accepts_object_and_rejects_missing_items():
    parsed = parse_generated_json('{"items":[{"id":"0","explanation_sentence":"x","why_matters":"y","watch":"z"}]}')
    assert parsed["0"]["explanation_sentence"] == "x"
    try:
        parse_generated_json("{}")
    except ValueError as error:
        assert "ITEMS" in str(error)
    else:
        raise AssertionError("missing items must fail")


def test_corrupt_cache_is_bounded_miss(tmp_path):
    from quanthus.sentiment.explanations import load_cache

    path = tmp_path / "broken.json"
    path.write_text("{not json")
    rows, error = load_cache(path)
    assert rows == {}
    assert error and error.startswith("EXPLANATION_CACHE_CORRUPT")


def test_zero_deadline_leaves_rows_missing_without_generator_effect():
    import time

    def generator(messages):
        raise AssertionError("generator should not be called after deadline")

    result = apply_explanations(
        _projection(),
        generator=generator,
        update_cache={},
        deadline_monotonic=time.monotonic() - 0.01,
    )
    assert result["explanation_layer"]["deadline_exceeded"] is True
    assert result["fixed_global_cards"][0]["events"][0]["explanation_sentence"] == PLACEHOLDER
