"""Prove the sidecar leaves the held seam byte-identical."""

import runpy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from test_dag import clock, trigger_input, view

from quanthus.expert_protocols import RequiredAction, run_veto_expert
from quanthus.sentiment.contracts import (
    AccountState,
    Disclosure,
    ListingBridge,
    SecurityKey,
    build_watch_envelope,
    canonical,
)
from quanthus.sentiment.dag import Trigger, run_trigger
from quanthus.sentiment.experts import SentimentTailVetoExpert, project_facts

UNIT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("case", "expected"),
    [("base_stop", "full_exit"), ("reduce", "reduce"), ("exit", "full_exit")],
)
def test_formal_held_decision_unchanged(batch, policy, case, expected):
    fixtures = runpy.run_path(str(UNIT / "test_formal_expert_strategy.py"))
    runner = fixtures["runner"].__wrapped__()
    facts = fixtures["_held_facts"](
        marked_return=Decimal("0") if case == "exit" else Decimal("-.05"),
    )
    inputs = dict(position_state="held", position_evidence=facts.evidence)
    if case == "exit":
        inputs.update(volatility=Decimal(".71"), rsi=Decimal("86"))
    context = fixtures["_context"](**inputs)
    kwargs = dict(
        event_id=fixtures["EVENT_ID"],
        context=context,
        position_facts=facts,
        base_required_action=RequiredAction.FORCE_LIQUIDATE
        if case == "base_stop"
        else RequiredAction.NONE,
    )
    first = runner.evaluate_held(**kwargs)
    key = SecurityKey("XSHE", "000001", context.security_code)
    env = build_watch_envelope(
        batch,
        (),
        (AccountState(key, "held"),),
        (ListingBridge(key, "v1", batch.trade_date, None, batch.signal_close),),
    )
    notice = Disclosure(
        "notice",
        key,
        "收到立案告知书",
        "",
        clock(batch.signal_close + timedelta(minutes=30)),
    )
    receipt = run_trigger(trigger_input(batch, env, Trigger.WARMUP, disclosures=(notice,)), policy)
    assert view(receipt, env)["event_cards"][0]["label"] == "资讯提醒"
    shadow = run_veto_expert(SentimentTailVetoExpert(project_facts(receipt, env)[0]), context)
    assert shadow.required_action is None and shadow.reason_code == "position_protected"
    again = runner.evaluate_held(**kwargs)
    assert first.action.final_action.value == expected
    assert canonical(again.to_dict()) == canonical(first.to_dict())
    assert again.digest == first.digest


def test_missing_held_facts_still_hold_alert(batch, policy):
    fixtures = runpy.run_path(str(UNIT / "test_product_daily_rule_seam.py"))
    kwargs = dict(
        runner=fixtures["runner"].__wrapped__(),
        resources=fixtures["resources"].__wrapped__(),
        rows=fixtures["_series"]("600000", 100, trigger=True),
        trading_dates=fixtures["TRADING_DATES"],
        snapshot_id=fixtures["SNAPSHOT_ID"],
        snapshot_manifest_digest=fixtures["SNAPSHOT_MANIFEST"],
        card=fixtures["CARD"],
        split_policy=fixtures["SPLIT"],
        source_policy=fixtures["SOURCE"],
        features_by_security={
            "600000": fixtures["_features"]("600000", Decimal("60"), Decimal(".2"))
        },
        knowledge_cutoff=fixtures["CUTOFF"],
        held_facts_by_security={"600000": None},
    )
    before = fixtures["evaluate_day"](**kwargs)
    key = SecurityKey("XSHG", "600000", "security-held")
    env = build_watch_envelope(
        batch,
        (),
        (AccountState(key, "held"),),
        (ListingBridge(key, "v1", batch.trade_date, None, batch.signal_close),),
    )
    notice = Disclosure(
        "notice",
        key,
        "收到立案告知书",
        "",
        clock(batch.signal_close + timedelta(minutes=30)),
    )
    receipt = run_trigger(trigger_input(batch, env, Trigger.WARMUP, disclosures=(notice,)), policy)
    assert view(receipt, env)["event_cards"][0]["label"] == "资讯提醒"
    after = fixtures["evaluate_day"](**kwargs)
    assert before.held_decisions[0].action == "hold_alert"
    assert before.held_decisions[0].decision is None
    assert before == after
