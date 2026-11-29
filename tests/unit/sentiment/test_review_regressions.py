"""Regressions from the independent review of #759."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from test_dag import clock, cutoff, trigger_input, view

from quanthus.decision_api import DecisionTimeoutError
from quanthus.sentiment.contracts import (
    AccountState,
    AnchorBar,
    AnchorSession,
    Disclosure,
    NewsItem,
    ScanCandidate,
    TimedMetric,
    build_watch_envelope,
)
from quanthus.sentiment.dag import Trigger, run_trigger
from quanthus.sentiment.decisions import (
    DecisionLane,
    DecisionResult,
    OnlineBudget,
    Opinion,
    Reservation,
)
from quanthus.sentiment.experts import project_facts
from quanthus.sentiment.trees import EventFinding, Gauge, price_tree


class OfflineLane:
    def __init__(self, *results):
        self.results = iter(results)

    def classify(self, cases, *_args, **_kwargs):
        return tuple(next(self.results) for _ in cases)


def opinion(p, evidence, *, confidence=".95"):
    return DecisionResult(
        Opinion(Decimal(p), "NOT_AN_AGREEMENT", None, Decimal(confidence), 2, evidence),
        "MODEL_OK",
    )


def warm_hazard(batch, env, key, policy):
    disclosed = batch.signal_close + timedelta(hours=1)
    row = Disclosure(
        "hazard",
        key,
        "债务进展",
        "尚存未入表的担保。",
        clock(disclosed),
    )
    warm = run_trigger(
        trigger_input(batch, env, Trigger.WARMUP, disclosures=(row,)),
        policy,
        lane=OfflineLane(opinion(".95", "old-evidence")),
    )
    assert warm.disclosures[0].status == "HIDDEN_HARD_HAZARD"
    return row, warm


def revised(row, cut, *, title=None):
    return replace(
        row,
        clock=replace(row.clock, revision="r2", received_at=cut - timedelta(minutes=1)),
        title=title or row.title,
        public_text=row.public_text + "更正附录。",
    )


@pytest.mark.parametrize("held", [False, True])
def test_d05_preopen_preserves_prior_hard_hazard_and_exposes_pending_review(
    batch,
    keys,
    bridges,
    policy,
    held,
):
    security = keys[0]
    env = build_watch_envelope(
        batch,
        (ScanCandidate(security, "scan"),),
        (AccountState(security, "held"),) if held else (),
        bridges,
    )
    prior_row, warm = warm_hazard(batch, env, security, policy)
    night = run_trigger(trigger_input(batch, env, Trigger.OVERNIGHT), policy, prior=warm)
    updated = revised(prior_row, cutoff(batch, Trigger.PREOPEN))

    # The preopen trigger cannot use a decision lane, even when passed one.
    pre = run_trigger(
        trigger_input(batch, env, Trigger.PREOPEN, disclosures=(updated,)),
        policy,
        prior=night,
        lane=object(),
    )
    carry = pre.disclosures[0]
    assert replace(carry, pending_review=None) == warm.disclosures[0]
    assert carry.evaluated_at == cutoff(batch, Trigger.WARMUP)
    assert carry.pending_review.clock == updated.clock
    assert carry.pending_review.checked_at == pre.cutoff
    assert carry.pending_review.reason == "PREOPEN_HARD_CHECK_ONLY"
    assert carry.alert and carry.proposed_entry_veto is (not held)
    assert pre.coverage == "PARTIAL_COVERAGE" and pre.delta_disclosures == (carry,)
    assert project_facts(pre, env)[0].veto_reason == (None if held else "HIDDEN_HARD_HAZARD")
    card = view(pre, env)["event_cards"][0]
    assert card["revision"] == "r1" and card["pending_review"]["revision"] == "r2"
    assert card["evaluated_at"] == warm.cutoff.isoformat()

    statutory = replace(updated, title="收到立案告知书")
    confirmed = run_trigger(
        trigger_input(batch, env, Trigger.PREOPEN, disclosures=(statutory,)),
        policy,
        prior=night,
        lane=object(),
    ).disclosures[0]
    assert confirmed.status == "STATUTORY_HARD_HAZARD" and confirmed.clock == updated.clock
    assert confirmed.evaluated_at == pre.cutoff and confirmed.pending_review is None


@pytest.mark.parametrize(
    "reason",
    [
        "ONLINE_DECISION_TIMEOUT",
        "BUDGET_SKIPPED",
        "MODEL_REPLAY_UNAVAILABLE",
        "BUDGET_LEDGER_UNAVAILABLE",
        "MODEL_ANSWER_UNAVAILABLE",
    ],
)
@pytest.mark.parametrize("during_review", [False, True])
def test_d06_incomplete_primary_or_review_keeps_effective_veto(
    batch,
    envelope,
    keys,
    policy,
    reason,
    during_review,
):
    original, warm = warm_hazard(batch, envelope, keys[0], policy)
    update = revised(original, cutoff(batch, Trigger.OVERNIGHT))
    primary = (opinion(".70", "new-primary"),) if during_review else ()
    night = run_trigger(
        trigger_input(batch, envelope, Trigger.OVERNIGHT, disclosures=(update,)),
        policy,
        prior=warm,
        lane=OfflineLane(*primary, DecisionResult(None, reason)),
    )
    carry = night.disclosures[0]
    assert replace(carry, pending_review=None) == warm.disclosures[0]
    assert carry.pending_review.reason == reason
    assert carry.pending_review.clock == update.clock
    assert carry.pending_review.decision_digests == (("new-primary",) if during_review else ())
    assert (keys[0].security_id, reason) in night.issues
    assert night.coverage == "PARTIAL_COVERAGE"
    assert project_facts(night, envelope)[0].veto_reason == "HIDDEN_HARD_HAZARD"

    # The same update seen again at 09:05 was already checked at 06:30.
    pre = run_trigger(
        trigger_input(batch, envelope, Trigger.PREOPEN, disclosures=(update,)),
        policy,
        prior=night,
        lane=object(),
    )
    assert pre.disclosures == night.disclosures and not pre.delta_disclosures


def test_d06_complete_fresh_opinion_replaces_old_hazard(batch, envelope, keys, policy):
    original, warm = warm_hazard(batch, envelope, keys[0], policy)
    update = revised(original, cutoff(batch, Trigger.OVERNIGHT))
    inp = trigger_input(batch, envelope, Trigger.OVERNIGHT, disclosures=(update,))
    ambiguous = run_trigger(
        inp,
        policy,
        prior=warm,
        lane=OfflineLane(opinion(".67", "p"), opinion(".66", "r")),
    )
    assert ambiguous.disclosures[0].pending_review.reason == "HAZARD_NOT_RESOLVED"
    assert ambiguous.disclosures[0].proposed_entry_veto
    fresh = run_trigger(inp, policy, prior=warm, lane=OfflineLane(opinion(".12", "fresh")))
    effective = fresh.disclosures[0]
    assert effective.status == "NO_DISCLOSURE_ALERT" and effective.clock == update.clock
    assert effective.decision_digests == ("fresh",) and effective.evaluated_at == fresh.cutoff
    assert effective.pending_review is None and fresh.coverage == "COMPLETE"
    assert project_facts(fresh, envelope)[0].veto_reason is None


def test_n1_n2_preopen_reconciles_by_record_and_marks_unchecked(batch, envelope, keys, policy):
    night = run_trigger(trigger_input(batch, envelope, Trigger.OVERNIGHT), policy)
    before = night.cutoff - timedelta(minutes=10)
    hard = Disclosure("missed", keys[0], "收到立案告知书", "", clock(before))
    unchecked = Disclosure(
        "unchecked", keys[1], "担保公告", "", clock(night.cutoff + timedelta(hours=1))
    )
    pre = run_trigger(
        trigger_input(batch, envelope, Trigger.PREOPEN, disclosures=(hard, unchecked)),
        policy,
        prior=night,
        lane=object(),
    )
    findings = {d.item_id: d for d in pre.disclosures}
    assert findings["missed"].proposed_entry_veto
    assert pre.delta_disclosures == (findings["missed"],)
    assert (keys[0].security_id, "PREOPEN_MISSING_FROM_OVERNIGHT") in pre.issues
    assert findings["unchecked"].pending_review.reason == "PREOPEN_HARD_CHECK_ONLY"
    assert findings["unchecked"].evaluated_at is None
    assert pre.coverage == "PARTIAL_COVERAGE"
    assert len(view(pre, envelope)["event_cards"]) == 1


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (ValueError, "MODEL_REQUEST_FAILED"),
        (OSError, "MODEL_REQUEST_FAILED"),
        (KeyError, "MODEL_REQUEST_FAILED"),
        (RuntimeError, "MODEL_REQUEST_FAILED"),
        (DecisionTimeoutError, "ONLINE_DECISION_TIMEOUT"),
        (None, "MODEL_REQUEST_FAILED"),
    ],
)
def test_d09_transport_failure_keeps_reservation_and_local_outputs(
    tmp_path,
    batch,
    envelope,
    keys,
    policy,
    exc,
    reason,
):
    invoked = []

    def failed(request, deadline):
        invoked.append((request.model, deadline))
        if exc:
            raise exc("injected detail")
        return {"invalid": "wrong response type"}

    ledger = tmp_path / "used.sqlite"
    budget = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal(".20"), 10),
        failed,
        lambda: 1.0,
        ledger_path=ledger,
    )
    at = batch.signal_close + timedelta(minutes=1)
    inp = trigger_input(
        batch,
        envelope,
        Trigger.WARMUP,
        news=(NewsItem("news", "美联储利率", "", clock(at, "feed")),),
        disclosures=(Disclosure("hard", keys[0], "收到立案告知书", "", clock(at)),),
        metrics=(
            TimedMetric("vix_level", Decimal(20), at, at, "metrics"),
            TimedMetric("turnover_p20", Decimal(".95"), at, at, "metrics"),
        ),
    )
    control = run_trigger(inp, policy)
    receipt = run_trigger(inp, policy, lane=DecisionLane("p", "s", online=budget))
    assert (receipt.external, receipt.internal) == (control.external, control.internal)
    assert receipt.internal.metrics and receipt.disclosures[0].proposed_entry_veto
    assert ("DECISION", reason) in receipt.issues and receipt.coverage == "PARTIAL_COVERAGE"
    assert invoked == [("p", 61.0)]
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT usd, seconds, primaries FROM use_by_day").fetchone() == (
            "0.20",
            10.0,
            1,
        )


@pytest.mark.parametrize(
    "quote",
    [
        None,
        RuntimeError,
        OSError,
        KeyError,
        {},
        Reservation(0.05, 10),
        Reservation(True, 10),
        Reservation("0.05", 10),
        Reservation(Decimal("-0.05"), 10),
        Reservation(Decimal("NaN"), 10),
        Reservation(Decimal("Infinity"), 10),
        Reservation(Decimal(".05"), float("nan")),
        Reservation(Decimal(".05"), "10"),
        Reservation(Decimal(".05"), True),
        Reservation(Decimal(".05"), None),
        Reservation(Decimal(".05"), float("inf")),
    ],
)
def test_d09_quote_failures_create_no_reservation(
    tmp_path,
    batch,
    envelope,
    keys,
    policy,
    quote,
):
    def get_quote(_):
        if isinstance(quote, type) and issubclass(quote, Exception):
            raise quote("injected detail")
        return quote

    def unexpected(_request, _deadline):
        pytest.fail("invalid quotes must never invoke the transport")

    ledger = tmp_path / "unused.sqlite"
    budget = OnlineBudget(policy, get_quote, unexpected, ledger_path=ledger)
    at = batch.signal_close + timedelta(minutes=10)
    inp = trigger_input(
        batch,
        envelope,
        Trigger.WARMUP,
        news=(NewsItem("news", "美联储利率", "", clock(at, "feed")),),
        disclosures=(Disclosure("hard", keys[0], "收到立案告知书", "", clock(at)),),
    )
    receipt = run_trigger(inp, policy, lane=DecisionLane("p", "s", online=budget))
    assert ("DECISION", "BUDGET_SKIPPED") in receipt.issues
    assert receipt.disclosures[0].proposed_entry_veto and not ledger.exists()


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("item_id", None),
        ("item_id", 42),
        ("source_id", None),
        ("source_id", 43),
        ("revision", None),
        ("revision", 44),
    ],
)
def test_n4_bad_identifier_isolated_with_qualified_neighbor(
    batch,
    envelope,
    keys,
    policy,
    field,
    bad,
):
    at = batch.signal_close + timedelta(minutes=30)
    poor = Disclosure("bad", keys[0], "收到立案告知书", "", clock(at))
    malformed = (
        replace(poor, item_id=bad)
        if field == "item_id"
        else replace(poor, clock=replace(poor.clock, **{field: bad}))
    )
    hard = replace(poor, security=keys[1], item_id="valid")
    receipt = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(malformed, hard)),
        policy,
    )
    assert [item.item_id for item in receipt.disclosures] == ["valid"]
    assert receipt.coverage == "PARTIAL_COVERAGE"
    assert receipt.issues[0][0] == keys[0].security_id


def test_n3_first_scheduled_session_required_even_when_only_later_bar_received(batch, policy):
    at = batch.signal_close + timedelta(minutes=10)
    event = EventFinding(
        "e",
        "消息",
        clock(at),
        "",
        ("semiconductor",),
        "ACCEPTED",
        "TAILWIND",
        "OFFICIAL_CONFIRMED",
        Decimal(".95"),
        2,
    )
    opened = at + timedelta(hours=7)
    closed = opened + timedelta(hours=6)
    first = AnchorSession("SOX", opened, closed, at)
    second = replace(
        first, session_open=opened + timedelta(days=1), session_close=closed + timedelta(days=1)
    )
    bar = AnchorBar(
        "SOX",
        opened,
        closed,
        closed + timedelta(minutes=1),
        *map(Decimal, ("102", "104", "101", "104", "100")),
        "bars",
    )
    later = replace(
        bar,
        session_open=second.session_open,
        session_close=second.session_close,
        received_at=second.session_close + timedelta(minutes=1),
    )
    gauge = Gauge("INT_NEUTRAL", "COMPLETE", (), ())
    checked_at = later.received_at
    both = (first, second)
    assert (
        price_tree(event, "semiconductor", (later,), checked_at, gauge, policy).status
        == "ANCHOR_UNAVAILABLE"
    )
    assert (
        price_tree(
            event,
            "semiconductor",
            (later,),
            checked_at,
            gauge,
            policy,
            sessions=both,
        ).status
        == "ANCHOR_UNAVAILABLE"
    )
    assert (
        price_tree(
            event,
            "semiconductor",
            (later, bar),
            checked_at,
            gauge,
            policy,
            sessions=both,
        ).status
        == "GENUINE_OVERNIGHT_BID"
    )

    intraday = replace(event, clock=clock(opened + timedelta(minutes=30)))
    pre_event_gap = replace(bar, low=Decimal("99"), close=Decimal("100"))
    before_full_session = price_tree(
        intraday,
        "semiconductor",
        (pre_event_gap,),
        bar.received_at,
        gauge,
        policy,
        sessions=both,
    )
    assert before_full_session.status == "ANCHOR_UNAVAILABLE"

    after_full_session = price_tree(
        intraday,
        "semiconductor",
        (pre_event_gap, later),
        checked_at,
        gauge,
        policy,
        sessions=both,
    )
    assert after_full_session.status == "GENUINE_OVERNIGHT_BID"
    assert after_full_session.anchor == later


@pytest.mark.parametrize(
    "topic,anchor,direction,prices,expected",
    [
        ("半导体", "SOX", "TAILWIND", ("102", "105", "101", "104", "100"), "GENUINE_OVERNIGHT_BID"),
        ("原油", "CL", "HEADWIND", ("99", "101", "90", "91", "100"), "CONFIRMED_HEADWIND"),
    ],
)
@pytest.mark.parametrize("older_version", [False, True])
def test_overnight_replayed_news_keeps_effective_event_and_price_check(
    batch, envelope, policy, topic, anchor, direction, prices, expected, older_version
):
    warm_cutoff = cutoff(batch, Trigger.WARMUP)
    night_cutoff = cutoff(batch, Trigger.OVERNIGHT)
    published = warm_cutoff - timedelta(hours=2)
    original = NewsItem(
        "flash",
        f"{topic}供应变化",
        f"官方公布{topic}供应政策调整。",
        replace(clock(published, "feed"), revision="r2"),
    )
    model_answer = DecisionResult(
        Opinion(Decimal(".95"), "OFFICIAL_CONFIRMED", direction, Decimal(".95"), 2, "initial"),
        "MODEL_OK",
    )
    prior = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, news=(original,)),
        policy,
        lane=OfflineLane(model_answer),
    )
    assert prior.events[0].status == "ACCEPTED"

    delayed = replace(
        original,
        clock=replace(
            original.clock,
            revision="r1" if older_version else "r2",
            published_at=published - timedelta(hours=1) if older_version else published,
            received_at=night_cutoff - timedelta(hours=1),
        ),
    )
    closed = night_cutoff - timedelta(hours=1, minutes=30)
    session = AnchorSession(anchor, warm_cutoff, closed, published)
    bar = AnchorBar(
        anchor,
        warm_cutoff,
        closed,
        closed + timedelta(minutes=5),
        *map(Decimal, prices),
        "bars",
        Decimal("1.4"),
    )
    overnight = run_trigger(
        trigger_input(
            batch,
            envelope,
            Trigger.OVERNIGHT,
            news=(delayed,),
            anchors=(bar,),
            anchor_sessions=(session,),
        ),
        policy,
        prior=prior,
    )
    assert overnight.events == prior.events
    assert [item.status for item in overnight.sectors] == [expected]
    assert overnight.sectors[0].event.decision_digests == ("initial",)


@pytest.mark.parametrize("mode", ["new_source_order", "ambiguous", "retry"])
def test_overnight_news_revision_distinguishes_new_conflict_and_retry(
    batch, envelope, policy, mode
):
    warm_cutoff = cutoff(batch, Trigger.WARMUP)
    night_cutoff = cutoff(batch, Trigger.OVERNIGHT)
    published = warm_cutoff - timedelta(hours=2)
    row = NewsItem("item", "半导体供应调整", "官方公布半导体供应政策。", clock(published, "feed"))
    if mode == "new_source_order":
        row = replace(row, clock=replace(row.clock, revision_order=10))
    initial = DecisionResult(
        Opinion(Decimal(".95"), "OFFICIAL_CONFIRMED", "TAILWIND", Decimal(".95"), 2, "previous"),
        "MODEL_OK",
    )
    followup = DecisionResult(
        Opinion(Decimal(".96"), "OFFICIAL_CONFIRMED", "HEADWIND", Decimal(".95"), 2, "followup"),
        "MODEL_OK",
    )
    previous = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, news=(row,)),
        policy,
        lane=None if mode == "retry" else OfflineLane(initial),
    )
    late = replace(row, clock=replace(row.clock, received_at=night_cutoff - timedelta(hours=1)))
    if mode != "retry":
        late = replace(
            late,
            public_text="官方公布修订后的半导体供应限制。",
            clock=replace(
                late.clock, revision="r2", revision_order=11 if mode == "new_source_order" else None
            ),
        )
    closed = night_cutoff - timedelta(hours=1, minutes=30)
    session = AnchorSession("SOX", warm_cutoff, closed, published)
    bar = AnchorBar(
        "SOX",
        warm_cutoff,
        closed,
        closed + timedelta(minutes=5),
        *map(Decimal, ("99", "101", "90", "91", "100")),
        "bars",
        Decimal("1.4"),
    )
    receipt = run_trigger(
        trigger_input(
            batch,
            envelope,
            Trigger.OVERNIGHT,
            news=(late,),
            anchor_sessions=(session,),
            anchors=(bar,),
        ),
        policy,
        prior=previous,
        lane=OfflineLane() if mode == "ambiguous" else OfflineLane(followup),
    )
    if mode == "ambiguous":
        assert receipt.events == previous.events
        assert ("item", "NEWS_VERSION_CONFLICT") in receipt.issues
        assert receipt.coverage == "PARTIAL_COVERAGE"
        assert receipt.sectors == ()
    else:
        event = receipt.events[0]
        assert event.status == "ACCEPTED" and event.decision_digests == ("followup",)
        assert event.clock == (row.clock if mode == "retry" else late.clock)
        assert [sector.status for sector in receipt.sectors] == ["CONFIRMED_HEADWIND"]
