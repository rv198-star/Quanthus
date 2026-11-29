from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from test_dag import clock, cutoff, trigger_input, view
from test_runtime import package, row, v26

from quanthus.sentiment.contracts import (
    AccountState,
    AnchorBar,
    AnchorSession,
    ClusterBinding,
    Disclosure,
    NewsItem,
    ScanCandidate,
    TimedMetric,
    build_watch_envelope,
)
from quanthus.sentiment.dag import Trigger, run_trigger
from quanthus.sentiment.decisions import DecisionResult, Opinion
from quanthus.sentiment.experts import project_facts
from quanthus.sentiment.runtime import ACTUAL, run, sha256_text
from quanthus.sentiment.trees import EventFinding, Gauge, price_tree


@pytest.mark.parametrize(("cluster", "symbol"), [("semiconductor", "SOX"), ("gold", "GC")])
@pytest.mark.parametrize(
    ("prices", "status", "ordinary_regime", "return_"),
    [
        (("102", "108", "101", "107"), "GENUINE_OVERNIGHT_BID", "TAILWIND", ".07"),
        (("104", "105", "96", "97"), "GAP_AND_FADE_TRAP", "CONTESTED", "-.03"),
        (("100", "101", "99", "100"), "PRICE_IGNORES_NEWS", "NEUTRAL", "0"),
        (("99", "101", "91", "92"), "PRICE_IGNORES_NEWS", "NEUTRAL", "-.08"),
        (None, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None),
    ],
)
def test_temperature_preserves_observed_price_shape(
    batch, policy, cluster, symbol, prices, status, ordinary_regime, return_
):
    now = cutoff(batch, Trigger.OVERNIGHT)
    release, open_at, close_at = (now - timedelta(hours=h) for h in (8, 7, 1))
    event = EventFinding(
        "event", "confirmed event", clock(release), "", (cluster,), "ACCEPTED", "TAILWIND"
    )
    session = AnchorSession(symbol, open_at, close_at, release)
    bars = (
        (AnchorBar(symbol, open_at, close_at, now, *map(Decimal, (*prices, "100")), "bars"),)
        if prices is not None
        else ()
    )
    normal = price_tree(
        event,
        cluster,
        bars,
        now,
        Gauge("INT_NEUTRAL", "COMPLETE", (), ()),
        policy,
        sessions=(session,),
    )
    heated = price_tree(
        event,
        cluster,
        bars,
        now,
        Gauge("INT_OVERHEATED_DAMPING", "COMPLETE", (), ()),
        policy,
        sessions=(session,),
    )
    assert normal.status == heated.status == status
    assert normal.regime == ordinary_regime
    assert heated.regime == ("CONTESTED" if bars else ordinary_regime)
    assert (
        normal.close_return
        == heated.close_return
        == (Decimal(return_) if return_ is not None else None)
    )
    assert normal.entry_risk == ("GAP_AND_FADE_TRAP" if status == "GAP_AND_FADE_TRAP" else None)
    assert heated.entry_risk == ((normal.entry_risk or "INT_OVERHEATED_DAMPING") if bars else None)


class LocalAnswers:
    primary = "local"
    replay = online = None

    def classify(self, cases, *_args, **_kwargs):
        return tuple(
            DecisionResult(
                Opinion(
                    Decimal(".92" if case.tree == "news" else ".40"),
                    "OFFICIAL_CONFIRMED" if case.tree == "news" else "BINDING",
                    "TAILWIND" if case.tree == "news" else None,
                    Decimal(".95"),
                    2,
                    case.tree,
                ),
                "MODEL_OK",
            )
            for case in cases
        )


@pytest.mark.parametrize(
    ("close", "risk", "warning", "shape"),
    [
        ("107", "INT_OVERHEATED_DAMPING", "MARKET_HEAT_WARNING", "GENUINE_OVERNIGHT_BID"),
        ("97", "GAP_AND_FADE_TRAP", "GAP_AND_FADE_WARNING", "GAP_AND_FADE_TRAP"),
    ],
)
def test_actual_fade_and_heat_have_distinct_reasons_through_the_dag(
    batch, keys, bridges, policy, close, risk, warning, shape
):
    cut = cutoff(batch, Trigger.OVERNIGHT)
    published, open_at, close_at = (cut - timedelta(hours=h) for h in (8, 7, 1))
    binding = ClusterBinding("semiconductor", "known", batch.trade_date, batch.signal_close)
    envelope = build_watch_envelope(
        batch,
        (ScanCandidate(keys[0], "scan", cluster=binding),),
        (AccountState(keys[1], "held", binding), AccountState(keys[1], "pending_sell", binding)),
        bridges,
    )
    metrics = tuple(
        TimedMetric(name, Decimal(value), batch.signal_close, published, "metrics")
        for name, value in (
            ("turnover_p20", ".94"),
            ("turnover_p60", ".92"),
            ("true_open_limit_fade", ".40"),
        )
    )
    document = Disclosure("notice", keys[0], "签署供货协议", "公司签署供货协议。", clock(published))
    bar = AnchorBar(
        "SOX",
        open_at,
        close_at,
        cut,
        *map(Decimal, ("102", "108", "96", close, "100")),
        "bars",
    )
    receipt = run_trigger(
        trigger_input(
            batch,
            envelope,
            Trigger.OVERNIGHT,
            metrics=metrics,
            news=(
                NewsItem("event", "芯片新政公布", "半导体设备支持政策公布。", clock(published), ""),
            ),
            disclosures=(document, replace(document, security=keys[1])),
            anchors=(bar,),
            anchor_sessions=(AnchorSession("SOX", open_at, close_at, published),),
        ),
        policy,
        lane=LocalAnswers(),
    )
    (sector,) = receipt.sectors
    assert sector.status == shape and sector.regime == "CONTESTED" and sector.entry_risk == risk
    assert {finding.status for finding in receipt.disclosures} == {warning}
    assert {finding.position_states for finding in receipt.disclosures if finding.alert} == {
        ("empty",)
    }
    assert all(not finding.proposed_entry_veto for finding in receipt.disclosures)
    display = view(receipt, envelope)["market"]["sectors"][0]
    assert display["reason"] == shape and display["risk_reason"] == risk
    assert {fact.regime_status for fact in project_facts(receipt, envelope)} == {risk}
    assert all(fact.catalyst_strength is None for fact in project_facts(receipt, envelope))


def test_shadow_shows_price_evidence_alongside_the_heat_warning():
    release = "2026-03-22T22:00:00+08:00"
    arrived = "2026-03-23T07:30:00+08:00"
    session = {
        "instrument": "SOX",
        "session_open": "2026-03-22T22:30:00+08:00",
        "session_close": "2026-03-23T05:00:00+08:00",
    }
    title = "芯片设备支持政策公布"
    event = {
        **row("fact", release, received=release, kind="news"),
        "title": title,
        "content": title,
        "content_sha256": sha256_text(title),
    }
    schedule = {
        **row("schedule", arrived, received=arrived, kind="schedule"),
        "market": {**session, "session_proof": True},
    }
    anchor = {
        **row("bar", arrived, received=arrived, kind="market"),
        "market": {
            **session,
            "complete": True,
            "previous_close_same_series": True,
            "open": "102",
            "high": "108",
            "low": "101",
            "close": "107",
            "previous_close": "100",
        },
    }
    hot = [
        {
            **row(metric, arrived, received=arrived, kind="market"),
            "market": {**session, "complete": True, "close": close, "metric": metric},
        }
        for metric, close in (
            ("turnover_p20", ".94"),
            ("turnover_p60", ".92"),
            ("true_open_limit_fade", ".40"),
        )
    ]
    _, night, pre = run(package(event, schedule, anchor, *hot), v26(), ACTUAL, lane=LocalAnswers())[
        "stages"
    ]
    (price,) = night["price"]
    assert price["status"] == "GENUINE_OVERNIGHT_BID"
    assert price["risk_reason"] == "INT_OVERHEATED_DAMPING"
    assert price["regime"] == "CONTESTED" and Decimal(price["close_return"]) == Decimal(".07")
    assert price["reason"] is None
    assert pre["network_calls"] == 0
