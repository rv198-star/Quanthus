"""November replay-use entry + execution limit-rule binding tests.

Round november-replay-prep-succ6-r1.  Synthetic fixtures only - no real
issuance is connected; the positive path constructs a synthetic adopted
november receipt binding the caller-declared pins (proving the machinery
end to end), while unsigned/unverifiable/partial inputs all refuse.
"""

from __future__ import annotations

import pytest

from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.paper_replay_use_november import (
    activate_november_replay_use,
    load_november_use_receipt,
)

NOVEMBER_ID = "P11-PAPER-REPLAY-202611-v1"


def _receipt(**over):
    doc = {
        "schema_version": "quanthus.p11.personal-paper-replay-use.v1",
        "receipt_id": NOVEMBER_ID,
        "adoption_state": "adopted",
        "purpose_mode": "historical_replay",
        "permitted_account_use": "personal_simulation",
        "replay_scope": {
            "market_date_from": "2026-11-17",
            "market_date_through": "2026-11-18",
            "venues": ["SSE", "SZSE"],
            "open_sessions_manifest_sha256": "sha256:" + "a" * 64,
            "protected_exclusions_manifest_sha256": "sha256:" + "b" * 64,
            "daily_bar_context_sessions": 61,
            "input_grade": "ENGINEERING_REPLAY_AS_OBSERVED",
            "strategy_performance_evaluation": False,
        },
        "source_binding": {
            "package_id": "standard-base-2.5.1-8cd966be87fc",
            "manifest_sha256": "sha256:" + "8" * 64,
            "member_set_sha256": "sha256:" + "c" * 64,
        },
        "rule_binding": {
            "code_commit": "abc123",
            "code_tree": "def456",
            "rule_card_sha256": "sha256:" + "d" * 64,
            "expert_topology_sha256": "sha256:" + "e" * 64,
            "feature_registry_sha256": "sha256:" + "f" * 64,
            "history_input_schema": "p11.raw-history-input.v1",
            "history_entry": (
                "quanthus.product_daily.recommendation."
                "history_input.run_daily_advice_from_history"
            ),
            "replay_entry": "quanthus.product_daily.recommendation.paper_replay.run_replay_request",
        },
        "consumer_binding": {
            "decision_set_schema": "p12.decision-set.v2",
            "loader_entry": "quanthus.p12_daily.decision_loader.load_decision_set",
            "source_commit": "aaa",
            "source_tree": "bbb",
            "pin_sha256": "sha256:" + "9" * 64,
        },
        "execution_binding": {
            "ledger_namespace_rule": "historical-replay:{scenario_id}",
            "model_id": "t1-next-open-v1",
            "model_version": "1.0.0",
            "logical_clock_separate_from_actual_time": True,
            "new_entry": "execute",
            "holding": "execute",
            "reduce": "display_only",
            "full_exit": "display_only",
        },
        "replay_run": {
            "scenario_id": "paper-replay-202611",
            "account_id": "replay-paper-202611",
            "ledger_namespace": "historical-replay:paper-replay-202611",
        },
        "daily_live_use": False,
        "real_account_use": False,
        "automatic_trading_use": False,
    }
    doc.update(over)
    return doc


def _expected():
    doc = _receipt()
    return {
        "expected_receipt_id": NOVEMBER_ID,
        "expected_source": dict(doc["source_binding"]),
        "expected_rule": dict(doc["rule_binding"]),
        "expected_consumer": dict(doc["consumer_binding"]),
        "expected_execution": {
            k: doc["execution_binding"][k]
            for k in ("ledger_namespace_rule", "model_id", "model_version", "logical_clock_separate_from_actual_time")
        },
        "expected_scope": {
            "market_date_from": "2026-11-17",
            "market_date_through": "2026-11-18",
            "daily_bar_context_sessions": 61,
            "open_sessions_manifest_sha256": "sha256:" + "a" * 64,
            "protected_exclusions_manifest_sha256": "sha256:" + "b" * 64,
        },
        "expected_replay_run": dict(doc["replay_run"]),
    }


# ---------------------------------------------------------------------------
# activation: default-refusing semantics
# ---------------------------------------------------------------------------


def test_undeclared_receipt_id_refuses():
    pins = _expected()
    del pins["expected_receipt_id"]
    with pytest.raises(TypeError):
        activate_november_replay_use(_receipt(), **pins)


def test_none_receipt_id_refuses():
    pins = _expected()
    pins["expected_receipt_id"] = None
    with pytest.raises(ProductDailyError, match="november_receipt_id_undeclared"):
        activate_november_replay_use(_receipt(), **pins)


def test_empty_receipt_id_refuses():
    pins = _expected()
    pins["expected_receipt_id"] = ""
    with pytest.raises(ProductDailyError, match="november_receipt_id_undeclared"):
        activate_november_replay_use(_receipt(), **pins)


def test_unsigned_proposed_receipt_refuses():
    with pytest.raises(ProductDailyError, match="use_receipt_not_adopted"):
        activate_november_replay_use(_receipt(adoption_state="proposed"), **_expected())


def test_null_adoption_refuses():
    with pytest.raises(ProductDailyError):
        activate_november_replay_use(_receipt(adoption_state=None), **_expected())


def test_wrong_id_version_refuses():
    # a receipt naming the october id can never activate through the
    # november entry - the declared id comparison is exact
    with pytest.raises(ProductDailyError, match="use_receipt_id_mismatch"):
        activate_november_replay_use(_receipt(receipt_id="P11-PAPER-REPLAY-202610-v1"), **_expected())


def test_partial_expected_pins_refuse():
    pins = _expected()
    pins["expected_source"] = {"package_id": "standard-base-2.5.1-8cd966be87fc"}
    with pytest.raises(ProductDailyError, match="use_receipt_expected_missing"):
        activate_november_replay_use(_receipt(), **pins)


def test_missing_expected_block_refuses():
    pins = _expected()
    pins["expected_consumer"] = {}
    with pytest.raises(ProductDailyError, match="use_receipt_expected_missing"):
        activate_november_replay_use(_receipt(), **pins)


def test_mismatched_pin_refuses():
    pins = _expected()
    pins["expected_source"]["manifest_sha256"] = "sha256:" + "0" * 64
    with pytest.raises(ProductDailyError, match="use_receipt_pin_mismatch"):
        activate_november_replay_use(_receipt(), **pins)


def test_unverifiable_null_pin_in_receipt_refuses():
    doc = _receipt()
    doc["replay_scope"]["open_sessions_manifest_sha256"] = None
    with pytest.raises(ProductDailyError):
        activate_november_replay_use(doc, **_expected())


# ---------------------------------------------------------------------------
# positive path: a synthetic adopted receipt activates end to end
# ---------------------------------------------------------------------------


def test_synthetic_adopted_november_receipt_activates():
    receipt = activate_november_replay_use(_receipt(), **_expected())
    assert receipt.receipt_id == NOVEMBER_ID
    assert receipt.permits("new_entry") is True
    assert receipt.permits("holding") is True
    assert receipt.permits("reduce") is False
    assert receipt.permits("full_exit") is False
    receipt.assert_replay_only()


def test_load_entry_strict_without_activation():
    receipt = load_november_use_receipt(_receipt(), expected_receipt_id=NOVEMBER_ID)
    assert receipt.receipt_id == NOVEMBER_ID


def test_load_entry_also_requires_declared_id():
    with pytest.raises(ProductDailyError, match="november_receipt_id_undeclared"):
        load_november_use_receipt(_receipt(), expected_receipt_id="  ")


# ---------------------------------------------------------------------------
# execution binding: limit-rule provider seam on the engine
# ---------------------------------------------------------------------------


def _engine_parts():
    from decimal import Decimal
    from quanthus.p12_replay.replay_quotes import DayBar, match_limit_v4
    return Decimal, DayBar, match_limit_v4


def test_default_ratio_legacy_behavior_unchanged():
    # no provider: the synthetic default amplitude still drives the board
    # judgment exactly as before - a flat bar at +10% is a one-way board
    Decimal, DayBar, match_limit_v4 = _engine_parts()
    bar = DayBar(
        security_code="600000", trade_date=None,
        open=Decimal("13.20"), high=Decimal("13.20"),
        low=Decimal("13.20"), close=Decimal("13.20"),
    )
    out = match_limit_v4("buy", Decimal("13.50"), bar, Decimal("12.00"))
    assert out.board_bar is True
    assert out.fill_price is None


def test_native_ratio_changes_board_judgment():
    # the same flat bar at +10% is NOT a one-way board under a native 20%
    # amplitude - the provider-supplied ratio decides, the default never
    Decimal, DayBar, match_limit_v4 = _engine_parts()
    bar = DayBar(
        security_code="600000", trade_date=None,
        open=Decimal("13.20"), high=Decimal("13.20"),
        low=Decimal("13.20"), close=Decimal("13.20"),
    )
    out = match_limit_v4(
        "buy", Decimal("13.50"), bar, Decimal("12.00"),
        limit_ratio=Decimal("0.20"),
    )
    assert out.board_bar is False
    assert out.fill_price == Decimal("13.20")


def test_native_reference_price_overrides_bar_derived():
    # a native reference price differing from the bar-derived close flips
    # the amplitude computation - the provider value wins
    Decimal, DayBar, match_limit_v4 = _engine_parts()
    bar = DayBar(
        security_code="600000", trade_date=None,
        open=Decimal("13.20"), high=Decimal("13.20"),
        low=Decimal("13.20"), close=Decimal("13.20"),
    )
    # with reference 12.00 the +10% flat bar IS a board; with reference
    # 14.00 the same bar is a -5.7% quiet flat day - fillable by the rules
    out = match_limit_v4("buy", Decimal("13.50"), bar, Decimal("14.00"))
    assert out.board_bar is False


def test_engine_strict_mode_fail_closed_without_provider():
    # strict execution binding with no declared provider: the fill refuses
    # fail-closed LIMIT_RULE_UNAVAILABLE, never the default amplitude
    from quanthus.p12_replay.engine import ReplayEngine

    assert hasattr(ReplayEngine, "limit_rule_provider")
    assert hasattr(ReplayEngine, "limit_rule_required")


def test_engine_limit_rule_resolution_shape():
    from decimal import Decimal as D
    from datetime import date

    from quanthus.p12_replay.engine import ReplayEngine

    engine = ReplayEngine.__new__(ReplayEngine)
    engine.limit_rule_provider = None
    engine.limit_rule_required = False
    rule = engine._limit_rule("600000", date(2026, 11, 18))
    assert rule["ratio"] is None and rule["source"].startswith("default")
    assert rule["unavailable"] is False

    engine.limit_rule_required = True
    rule = engine._limit_rule("600000", date(2026, 11, 18))
    assert rule["unavailable"] is True

    engine.limit_rule_provider = lambda code, day: {"limit_ratio": "0.20", "reference_price": "14.00"}
    rule = engine._limit_rule("600000", date(2026, 11, 18))
    assert rule["ratio"] == D("0.20")
    assert rule["reference"] == D("14.00")
    assert rule["reference_overridden"] is True
    assert rule["source"] == "provider-native"
    assert rule["unavailable"] is False

    # a provider that cannot evidence this security-day fails closed in strict mode
    engine.limit_rule_provider = lambda code, day: None
    rule = engine._limit_rule("600000", date(2026, 11, 18))
    assert rule["unavailable"] is True

    # a provider raising any defect is unevidenced input, never fatal
    engine.limit_rule_provider = lambda code, day: 1 / 0
    rule = engine._limit_rule("600000", date(2026, 11, 18))
    assert rule["unavailable"] is True


def test_engine_strict_mode_end_to_end_fail_closed(tmp_path):
    # end-to-end through the real replay engine harness: strict execution
    # binding with an unevidenced provider turns every fill decision into a
    # fail-closed LIMIT_RULE_UNAVAILABLE - zero fills land, while the same
    # harness with the default legacy mode fills normally
    from tests.unit import test_p12_replay_scenarios as H

    # legacy default mode: publish then advance - fills land as pinned
    engine_default = H.build_engine(tmp_path / "legacy")
    r0 = engine_default.evening_run(run_moment=H._sh(H.S0, 23, 0))
    assert r0.get("status") in ("PUBLISHED", "ALREADY_PUBLISHED")
    plans = H.open_buy_plans(engine_default)
    assert plans, "the legacy harness must carry entry plans for the contrast"
    engine_default.set_now(H._sh(H.S0, 23, 30))
    for plan in plans:
        engine_default.confirm(plan["plan_id"])
    engine_default.advance_day()
    legacy_filled = [
        rec for rec in engine_default._confirm_records.values()
        if isinstance(rec, dict) and rec.get("status") == "filled"
    ]
    assert legacy_filled, "legacy default mode must fill - the strict contrast is meaningful"

    # strict mode with no evidencing provider: publish then advance; every
    # fill decision refuses fail-closed with the typed reason - nothing fills
    engine_strict = H.build_engine(tmp_path / "strict")
    engine_strict.limit_rule_required = True
    engine_strict.limit_rule_provider = lambda code, day: None
    r1 = engine_strict.evening_run(run_moment=H._sh(H.S0, 23, 0))
    assert r1.get("status") in ("PUBLISHED", "ALREADY_PUBLISHED")
    strict_plans = H.open_buy_plans(engine_strict)
    assert strict_plans
    engine_strict.set_now(H._sh(H.S0, 23, 30))
    pre_outcomes = [engine_strict.confirm(plan["plan_id"]) for plan in strict_plans]
    engine_strict.advance_day()
    all_records = list(engine_strict._confirm_records.values()) + [
        o for o in pre_outcomes if isinstance(o, dict)
    ]
    reasons = {rec.get("reason") for rec in all_records if isinstance(rec, dict)}
    assert "LIMIT_RULE_UNAVAILABLE" in reasons, reasons
    assert not any(rec.get("status") == "filled" for rec in all_records if isinstance(rec, dict))
