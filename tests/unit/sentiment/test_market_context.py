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
from quanthus.sentiment.runtime import ACTUAL, _clock, run, sha256_text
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


@pytest.mark.parametrize(
    ("early_hot", "late_hot", "risk"),
    [
        (True, None, "INT_OVERHEATED_DAMPING"),
        (False, True, None),
        (True, False, "INT_OVERHEATED_DAMPING"),
    ],
)
def test_shadow_and_formal_use_the_same_warmup_temperature(
    batch, envelope, early_hot, late_hot, risk
):
    signal, target = batch.trade_date.isoformat(), batch.next_trade_date.isoformat()
    release = f"{signal}T22:00:00+08:00"
    event_arrival = f"{signal}T22:35:00+08:00"
    bar_arrival = f"{target}T07:30:00+08:00"
    session = {
        "instrument": "SOX",
        "session_open": f"{signal}T22:30:00+08:00",
        "session_close": f"{target}T05:00:00+08:00",
    }
    title = "芯片设备支持政策公布"
    event = {
        **row("fact", release, received=event_arrival, kind="news"),
        "title": title,
        "content": title,
        "content_sha256": sha256_text(title),
    }
    schedule = {
        **row("schedule", bar_arrival, received=bar_arrival, kind="schedule"),
        "market": {**session, "session_proof": True},
    }
    anchor = {
        **row("bar", bar_arrival, received=bar_arrival, kind="market"),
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

    def metrics(arrival, hot):
        values = (".94", ".92", ".40") if hot else (".72", ".70", ".11")
        return tuple(
            TimedMetric(name, Decimal(value), batch.signal_close, _clock(arrival), "metrics")
            for name, value in zip(
                ("turnover_p20", "turnover_p60", "true_open_limit_fade"), values, strict=True
            )
        )

    early = metrics(f"{signal}T21:30:00+08:00", early_hot) if early_hot else ()
    late = metrics(bar_arrival, late_hot) if late_hot is not None else ()
    domestic = {
        "instrument": "market",
        "session_open": f"{signal}T09:30:00+08:00",
        "session_close": batch.signal_close.isoformat(),
    }
    market_rows = [
        {
            **row(f"{metric.name}-{i}", arrived, received=arrived, kind="market"),
            "source_id": "metrics",
            "market": {
                **domestic,
                "complete": True,
                "close": str(metric.value),
                "metric": metric.name,
            },
        }
        for i, metric in enumerate((*early, *late))
        for arrived in (metric.received_at.isoformat(),)
    ]
    shadow_warm, shadow_night, pre = run(
        {
            **package(event, schedule, anchor, *market_rows),
            "signal_date": signal,
            "target_date": target,
        },
        v26(),
        ACTUAL,
        lane=LocalAnswers(),
    )["stages"]
    (price,) = shadow_night["price"]

    policy = v26()
    warm = run_trigger(trigger_input(batch, envelope, Trigger.WARMUP, metrics=early), policy)
    open_at, close_at = (_clock(session[key]) for key in ("session_open", "session_close"))
    night_input = trigger_input(
        batch,
        envelope,
        Trigger.OVERNIGHT,
        metrics=late,
        news=(NewsItem("fact", title, title, clock(_clock(release), "issuer"), event["url"]),),
        anchors=(
            AnchorBar(
                "SOX",
                open_at,
                close_at,
                _clock(bar_arrival),
                *map(Decimal, ("102", "108", "101", "107", "100")),
                "bars",
            ),
        ),
        anchor_sessions=(AnchorSession("SOX", open_at, close_at, _clock(bar_arrival)),),
    )
    formal = run_trigger(
        replace(night_input, cutoff=_clock(shadow_night["cutoff"])),
        policy,
        prior=warm,
        lane=LocalAnswers(),
    )
    (sector,) = formal.sectors
    assert shadow_warm["market"]["internal"] == formal.internal.state
    assert shadow_night["market"]["internal"] == formal.internal.state
    assert tuple(shadow_night["market"]["internal_missing"]) == formal.internal.missing
    assert price["status"] == sector.status == "GENUINE_OVERNIGHT_BID"
    assert price["risk_reason"] == sector.entry_risk == risk
    assert price["regime"] == sector.regime
    assert Decimal(price["close_return"]) == sector.close_return == Decimal(".07")
    assert price["reason"] is None
    assert bool(late) == any(
        observation["received_at"] == bar_arrival and observation["source_id"] == "metrics"
        for observation in shadow_night["market"]["observations"]
    )
    assert pre["network_calls"] == 0


@pytest.mark.parametrize(
    ("cluster", "symbol", "direction", "prices", "confirmed"),
    [
        ("semiconductor", "SOX", "TAILWIND", ("102", "108", "101", "107"), "GENUINE_OVERNIGHT_BID"),
        ("energy", "CL", "HEADWIND", ("98", "100", "90", "91"), "CONFIRMED_HEADWIND"),
    ],
)
@pytest.mark.parametrize(
    ("variant", "qualifies"),
    [
        ("first_only", True),
        ("later_session_late_proof", True),
        ("first_session_late_duplicate_proof", True),
        ("first_session_late_bar_revision", True),
        ("first_session_on_time_bar_conflict", False),
        ("first_session_proof_too_late", False),
        ("first_session_bar_missing", False),
    ],
)
def test_only_eligible_evidence_for_the_first_session_controls_confirmation(
    batch, policy, cluster, symbol, direction, prices, confirmed, variant, qualifies
):
    published = batch.signal_close + timedelta(hours=1)
    open_at = published + timedelta(hours=7)
    close_at = open_at + timedelta(hours=6)
    arrives = close_at + timedelta(minutes=5)
    limit = arrives + timedelta(days=1)
    late = limit + timedelta(seconds=1)
    event = EventFinding("event", "event", clock(published), "", (cluster,), "ACCEPTED", direction)
    first = AnchorSession(symbol, open_at, close_at, published)
    next_session = AnchorSession(
        symbol, open_at + timedelta(days=1), close_at + timedelta(days=1), published
    )
    bar = AnchorBar(
        symbol,
        open_at,
        close_at,
        arrives,
        *map(Decimal, (*prices, "100")),
        "bars",
        volume_ratio=Decimal("1.5"),
    )
    next_bar = replace(
        bar,
        session_open=next_session.session_open,
        session_close=next_session.session_close,
        received_at=limit,
    )
    gauge = Gauge("INT_NEUTRAL", "COMPLETE", (), ())

    calendar, bars = {
        "first_only": ((first,), (bar,)),
        "later_session_late_proof": ((first, replace(next_session, available_at=late)), (bar,)),
        "first_session_late_duplicate_proof": ((replace(first, available_at=late), first), (bar,)),
        "first_session_late_bar_revision": (
            (first,),
            (bar, replace(bar, received_at=late, source_id="correction")),
        ),
        "first_session_on_time_bar_conflict": ((first,), (bar, replace(bar, source_id="conflict"))),
        "first_session_proof_too_late": (
            (replace(first, available_at=late), next_session),
            (bar, next_bar),
        ),
        "first_session_bar_missing": ((first, next_session), (next_bar,)),
    }[variant]
    for calendar_rows, price_rows in ((calendar, bars), (calendar[::-1], bars[::-1])):
        result = price_tree(
            event, cluster, price_rows, limit, gauge, policy, sessions=calendar_rows
        )
        assert result.status == (confirmed if qualifies else "ANCHOR_UNAVAILABLE")
        assert result.anchor == (bar if qualifies else None)
