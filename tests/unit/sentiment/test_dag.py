import json
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from quanthus.decision_api import (
    DECISIONS_DIALECT_OPENAI_GA,
    REPLAY_SCHEMA_VERSION,
    ChoiceQuestion,
    DecisionTimeoutError,
    PredicateQuestion,
    ReplayBackend,
    dialect_parser,
    request_digest,
)
from quanthus.sentiment.contracts import (
    AccountState,
    AnchorBar,
    AnchorSession,
    Disclosure,
    NewsItem,
    ScanCandidate,
    SecurityMeasurements,
    SentimentError,
    SourceClock,
    TimedMetric,
    build_watch_envelope,
    fixed,
)
from quanthus.sentiment.dag import Trigger, TriggerInput, run_trigger
from quanthus.sentiment.decisions import DecisionLane, OnlineBudget, PublicCase, Reservation
from quanthus.sentiment.trees import (
    EventFinding,
    Gauge,
    external_gauge,
    internal_gauge,
    preopen_gauge,
    price_tree,
)
from quanthus.sentiment.workbench import workbench_view


def cutoff(batch, trigger):
    day, h, m = {
        Trigger.WARMUP: (batch.trade_date, 22, 30),
        Trigger.OVERNIGHT: (batch.next_trade_date, 6, 30),
        Trigger.PREOPEN: (batch.next_trade_date, 9, 5),
    }[trigger]
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo("Asia/Shanghai"))


def clock(at, source="exchange"):
    return SourceClock(source, "r1", at, at + timedelta(seconds=10))


def trigger_input(batch, envelope, trigger, **parts):
    return TriggerInput(batch, envelope, trigger, cutoff(batch, trigger), "COMPLETE", **parts)


def view(receipt, envelope, **kw):
    batch = envelope.batch
    fields = (
        dict(
            stage=1,
            package_sha256=batch.package_sha256,
            decision_set_digest=batch.decision_set_digest,
            account_snapshot_digest=batch.account_snapshot_digest,
            qualified_source_ids=frozenset({"exchange", "feed", "metrics", "bars"}),
        )
        | kw
    )
    return workbench_view(receipt, envelope, **fields)


def test_wrong_batch_stale_listing_and_zero_scan_holdings(batch, keys, bridges, policy):
    wrong = replace(keys[1], listing_code="former-code")
    envelope = build_watch_envelope(
        batch,
        (),
        (
            AccountState(keys[0], "held"),
            AccountState(keys[0], "pending_buy"),
            AccountState(wrong, "pending_sell"),
        ),
        bridges,
    )
    assert envelope.scan_status == "ZERO_CANDIDATES"
    assert len(envelope.rows) == 1
    row = envelope.rows[0]
    assert row.scan_event_id is None and row.position_states == ("held", "pending_buy")
    assert envelope.rejected == ((keys[1].security_id, "WATCH_SECURITY_BRIDGE_MISMATCH"),)
    for bad in (
        replace(batch, snapshot_id="other"),
        replace(
            batch,
            knowledge_cutoff=batch.knowledge_cutoff + timedelta(seconds=1),
            decision_at=batch.decision_at + timedelta(seconds=1),
        ),
    ):
        with pytest.raises(SentimentError, match="WATCH_ENVELOPE_BATCH_MISMATCH"):
            run_trigger(trigger_input(bad, envelope, Trigger.WARMUP), policy)
    not_scanned = build_watch_envelope(batch, None, (AccountState(keys[0], "held"),), bridges)
    assert not_scanned.scan_status == "NOT_EVALUATED" and not_scanned.screen_count is None
    missing_account = build_watch_envelope(
        batch,
        (ScanCandidate(keys[0], "candidate"),),
        None,
        bridges,
    )
    assert missing_account.rows[0].position_states == ("unresolved_unknown",)


@pytest.mark.parametrize("state", ["held", "pending_buy", "pending_sell", "unresolved_unknown"])
def test_bad_security_isolated_and_nonempty_hard_risk_is_display_only(
    batch,
    keys,
    bridges,
    policy,
    state,
):
    env = build_watch_envelope(
        batch,
        (ScanCandidate(keys[1], "scan"),),
        (AccountState(keys[0], state),),
        bridges,
    )
    at = batch.signal_close + timedelta(hours=2)
    broken = Disclosure("bad", keys[0], "坏文档", "", clock(at), truncated=True)
    notices = (
        broken,
        Disclosure("held-hard", keys[0], "收到立案告知书", "公司生产经营正常。", clock(at)),
        Disclosure("empty-hard", keys[1], "实施退市风险警示", "", clock(at)),
    )
    receipt = run_trigger(trigger_input(batch, env, Trigger.WARMUP, disclosures=notices), policy)
    assert (keys[0].security_id, "DISCLOSURE_MALFORMED") in receipt.issues
    assert {item.item_id: item.proposed_entry_veto for item in receipt.disclosures} == {
        "held-hard": False,
        "empty-hard": True,
    }
    assert view(receipt, env, stage=0)["visible"] is False
    rendered = view(receipt, env)
    assert rendered["state"] == "ANOMALY"
    assert {item["label"] for item in rendered["event_cards"]} == {"观望提示", "资讯提醒"}
    assert view(receipt, env, qualified_source_ids=frozenset())["event_cards"] == []
    stale = view(receipt, env, account_snapshot_digest="f" * 64)
    assert stale["state"] == "PARTIAL_OR_NOT_EVALUATED" and not stale["event_cards"]


class _ReplayCapture(ReplayBackend):
    """Write a fixture with deterministic fabricated test distributions, then parse it."""

    def __init__(self, path):
        self.path = path
        self.requests = []

    def decide(self, request):
        self.requests.append(request)
        answers = []
        for question in request.questions:
            name = question.name
            atom = name.split(".")[-1]
            review = request.model == "heterogeneous"
            if isinstance(question, PredicateQuestion):
                probability = (
                    (0.72 if not review else 0.95) if atom == "is_substantive_new_shock" else 0.15
                )
                answers.append({"name": name, "type": "predicate", "probability": probability})
            elif isinstance(question, ChoiceQuestion):
                selected = {
                    "source_certainty": "OFFICIAL_CONFIRMED",
                    "direction": "TAILWIND",
                    "impact_scope": "SECTOR_OR_INDUSTRY",
                    "binding_force": "BINDING",
                }[atom]
                answers.append(
                    {
                        "name": name,
                        "type": "choice",
                        "choice": selected,
                        "confidence": 0.95,
                    }
                )
            else:
                answers.append(
                    {
                        "name": name,
                        "type": "score",
                        "score": 2,
                        "confidence": 0.95,
                        "probabilities": [
                            {
                                "label": question.levels[2].label,
                                "value": 2,
                                "probability": 1,
                            }
                        ],
                    }
                )
        parser = dialect_parser(DECISIONS_DIALECT_OPENAI_GA)
        all_rows = {}
        if self.path.exists():
            all_rows = json.loads(self.path.read_text())["responses"]
        all_rows[request_digest(request)] = {
            "dialect": DECISIONS_DIALECT_OPENAI_GA,
            "body": {"model": request.model, "answers": answers},
        }
        self.path.write_text(
            json.dumps(
                {
                    "schema_version": REPLAY_SCHEMA_VERSION,
                    "responses": all_rows,
                }
            )
        )
        return ReplayBackend(self.path, parser).decide(request)


def test_replay_tree2_tree4_and_preopen_diff(tmp_path, batch, envelope, keys, policy):
    feed = _ReplayCapture(tmp_path / "responses.json")
    lane = DecisionLane("primary", "heterogeneous", replay=feed)
    at = batch.signal_close + timedelta(hours=2)
    news = NewsItem("flash", "半导体出口新规", "官方发布放宽出口。股价上涨 7%。", clock(at, "feed"))
    lot = Disclosure(
        "deal",
        keys[0],
        "签署重大采购合同",
        "公司经营正常。合同明确采购数量和期限。",
        clock(at),
    )
    measurement = SecurityMeasurements(
        keys[0],
        TimedMetric("announcement_amount_cny", Decimal("300"), at, at, "exchange"),
        TimedMetric("market_cap_cny", Decimal("10000"), batch.signal_close, at, "metrics"),
        TimedMetric(
            "excess_return_10d", Decimal(".17"), batch.signal_close, batch.signal_close, "metrics"
        ),
        disclosure_id="deal",
    )
    warm_input = trigger_input(
        batch,
        envelope,
        Trigger.WARMUP,
        news=(replace(news, item_id="copy"), news),
        disclosures=(lot,),
        measurements=(measurement,),
    )
    warm = run_trigger(warm_input, policy, lane=lane)
    assert len(feed.requests) == 3
    assert sorted(len(item.questions) for item in feed.requests) == [3, 5, 5]
    assert {event.status for event in warm.events} == {"ACCEPTED", "DUPLICATE"}
    assert warm.disclosures[0].status == "RUNUP_WARNING"
    model_payload = " ".join(request.input for request in feed.requests)
    assert all(
        term not in model_payload for term in ("17", "300", "经营正常", "上涨", "security-a")
    )
    assert "MEDIUM" in model_payload

    replay = ReplayBackend(feed.path, dialect_parser(DECISIONS_DIALECT_OPENAI_GA))
    cold = run_trigger(
        warm_input, policy, lane=DecisionLane("primary", "heterogeneous", replay=replay)
    )
    assert cold.sha256 == warm.sha256 and not replay.misses
    night = run_trigger(
        trigger_input(batch, envelope, Trigger.OVERNIGHT), policy, prior=warm, lane=lane
    )
    assert night.sectors[0].status == "ANCHOR_UNAVAILABLE"
    pre_at = cutoff(batch, Trigger.OVERNIGHT) + timedelta(minutes=3)
    morning_notice = Disclosure("new", keys[1], "收到行政处罚事先告知书", "", clock(pre_at))
    pulse = run_trigger(
        trigger_input(
            batch, envelope, Trigger.PREOPEN, news=(news,), disclosures=(morning_notice, lot)
        ),
        policy,
        prior=night,
        lane=object(),
    )
    assert [item.item_id for item in pulse.delta_disclosures] == ["new"]
    assert pulse.delta_disclosures[0].proposed_entry_veto
    assert pulse.events == night.events and pulse.sectors == night.sectors


def test_anchor_dst_holiday_late_incomplete_and_price_controls(policy):
    market, tz = ZoneInfo("America/New_York"), ZoneInfo("Asia/Shanghai")
    gauge = Gauge("INT_NEUTRAL", "COMPLETE", (), ())
    for month, hour in ((1, 5), (7, 4)):
        at = datetime(2021, month, 6, 9, tzinfo=market)
        close = at.replace(hour=16)
        row = AnchorBar(
            "SOX",
            at.replace(hour=9, minute=30),
            close,
            close + timedelta(minutes=2),
            *map(Decimal, ("102", "104", "101", "104", "100")),
            "bars",
        )
        event = EventFinding(
            "flash",
            "半导体",
            clock(at, "feed"),
            "",
            ("semiconductor",),
            "ACCEPTED",
            "TAILWIND",
            "OFFICIAL_CONFIRMED",
            Decimal(".95"),
            2,
        )
        sessions = (AnchorSession("SOX", row.session_open, close, at - timedelta(days=1)),)
        assert close.astimezone(tz).hour == hour
        before = close - timedelta(hours=5)
        after = close + timedelta(minutes=3)
        for sample, limit in (
            (row, before),
            (replace(row, status="HOLIDAY"), after),
            (replace(row, received_at=after + timedelta(minutes=1)), after),
            (replace(row, status="INCOMPLETE"), after),
        ):
            assert (
                price_tree(
                    event, "semiconductor", (sample,), limit, gauge, policy, sessions=sessions
                ).status
                == "ANCHOR_UNAVAILABLE"
            )
        assert (
            price_tree(
                event, "semiconductor", (row,), after, gauge, policy, sessions=sessions
            ).status
            == "GENUINE_OVERNIGHT_BID"
        )
        fading = replace(row, low=Decimal("99"), close=Decimal("100"))
        assert (
            price_tree(
                event, "semiconductor", (fading,), after, gauge, policy, sessions=sessions
            ).status
            == "GAP_AND_FADE_TRAP"
        )
        later = replace(event, clock=clock(close))
        assert (
            price_tree(
                later, "semiconductor", (row,), after, gauge, policy, sessions=sessions
            ).status
            == "ANCHOR_UNAVAILABLE"
        )


def test_decimal_gauges_and_delayed_or_unfinished_preopen_metrics(batch, policy):
    assert str(fixed(Decimal("1.2345675"))) == "1.234568"
    with pytest.raises(SentimentError, match="INVALID_DECIMAL_10_6"):
        fixed(1.0)
    at = cutoff(batch, Trigger.PREOPEN)

    def metric(name, val):
        return TimedMetric(name, Decimal(val), at, at, "metrics")

    heat = (
        metric("turnover_p20", ".91"),
        metric("turnover_p60", ".86"),
        metric("daily_ohlc_proxy", ".26"),
    )
    assert internal_gauge(heat, at, policy).state == "INT_OVERHEATED_DAMPING"
    ext = (metric("vix_return", ".22"), metric("cnh_z", "2"), metric("a50_return", "-.02"))
    assert external_gauge(ext, at, policy).state == "EXT_RISK_OFF"
    a50 = metric("a50_preopen", "-.03")
    n225 = replace(a50, name="n225_preopen", completed=False)
    late = replace(a50, received_at=at + timedelta(seconds=2))
    assert preopen_gauge((n225, late), at, policy).state == "PREOPEN_UNVERIFIED"
    assert preopen_gauge((a50,), at, policy).state == "EXT_RISK_OFF_PREOPEN"


def test_online_budget_reserves_failure_mainline_independent(
    batch, envelope, keys, policy, tmp_path
):
    at = batch.signal_close + timedelta(hours=2)
    hard = Disclosure("hard", keys[0], "重大债务违约", "", clock(at))
    news = NewsItem("flash", "美联储政策", "美联储正式公告。", clock(at))
    trace = []

    def timed_out(request, deadline):
        trace.append((len(request.questions), deadline))
        raise DecisionTimeoutError("test")

    ledger = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal(".21"), 59),
        timed_out,
        lambda: 1,
        ledger_path=tmp_path / "budget.sqlite",
    )
    lane = DecisionLane("first", "second", online=ledger)
    trigger = trigger_input(batch, envelope, Trigger.WARMUP, news=(news,), disclosures=(hard,))
    receipt = run_trigger(trigger, policy, lane=lane)
    assert trace == [(5, 61)]
    refs = [ref for kind, ref in receipt.issues if kind == "DECISION_BATCH_RECEIPT"]
    assert len(refs) == 1
    assert ledger.receipt(refs[0])["outcome"] == "ONLINE_DECISION_TIMEOUT"
    assert {issue for issue in receipt.issues if issue[0] != "DECISION_BATCH_RECEIPT"} == {
        ("TRG-1", "WARMUP_PARTIAL"),
        ("DECISION", "ONLINE_DECISION_TIMEOUT"),
    }
    assert receipt.disclosures[0].proposed_entry_veto and receipt.coverage == "PARTIAL_COVERAGE"
    restarted_budget = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal(".10"), 1),
        timed_out,
        ledger_path=tmp_path / "budget.sqlite",
    )
    lane = DecisionLane("first", "second", online=restarted_budget)
    skipped = lane.classify((PublicCase("news", "fresh"),), policy, batch.trade_date)
    assert skipped[0].reason == "BUDGET_SKIPPED" and len(trace) == 1
    costly = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal(".31"), 1),
        timed_out,
        ledger_path=tmp_path / "costly.sqlite",
    )
    lane = DecisionLane("first", "second", online=costly)
    assert ("DECISION", "BUDGET_SKIPPED") in run_trigger(trigger, policy, lane=lane).issues


@pytest.mark.parametrize(
    ("responses", "expected", "calls"),
    [
        (((".7", "NOT_AN_AGREEMENT"), (".88", "NOT_AN_AGREEMENT")), "HIDDEN_HARD_HAZARD", 2),
        (
            ((".7", "NOT_AN_AGREEMENT"), (".2", "NOT_AN_AGREEMENT")),
            "DISCLOSURE_CONTESTED_BY_MODELS",
            2,
        ),
        (((".1", "NON_BINDING"),), "NON_BINDING_AGREEMENT", 1),
    ],
)
def test_disclosure_gray_zone_replays_and_normal_notices_stay_quiet(
    tmp_path,
    batch,
    envelope,
    keys,
    policy,
    responses,
    expected,
    calls,
):
    from quanthus.sentiment.decisions import batch_request
    from quanthus.sentiment.trees import clean_public_text, strip_reassurance

    at = batch.signal_close + timedelta(hours=1)
    row = Disclosure(
        "gray",
        keys[0],
        "业务进展情况",
        "公司生产经营正常。发行人全部银行账户进入强制执行，新增偿付负担。",
        clock(at),
    )
    quiet = Disclosure("quiet", keys[1], "公司章程修订", "更新董事会通讯地址。", clock(at))
    clean = clean_public_text(strip_reassurance(f"{row.title}\n{row.public_text}"))
    cases = (PublicCase("disclosure", clean),)
    model_names = ("main", "independent")
    dialect = DECISIONS_DIALECT_OPENAI_GA
    fixture = {}
    for model, data in zip(model_names, responses, strict=False):
        p, binding = data
        request = batch_request(model, cases)
        fixture[request_digest(request)] = {
            "dialect": dialect,
            "body": {
                "model": model,
                "answers": [
                    {"name": "c000.hidden_hazard", "type": "predicate", "probability": float(p)},
                    {
                        "name": "c000.binding_force",
                        "type": "choice",
                        "choice": binding,
                        "confidence": 0.95,
                    },
                    {
                        "name": "c000.fundamental_impact",
                        "type": "score",
                        "score": 3,
                        "confidence": 0.95,
                        "probabilities": [{"label": "SEVERE", "value": 3, "probability": 1}],
                    },
                ],
            },
        }
    path = tmp_path / "disclosure-fixture.json"
    path.write_text(json.dumps({"schema_version": REPLAY_SCHEMA_VERSION, "responses": fixture}))
    replay = ReplayBackend(path, dialect_parser(dialect))
    lane = DecisionLane(*model_names, replay=replay)
    receipt = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(row, quiet)),
        policy,
        lane=lane,
    )
    gray, regular = receipt.disclosures
    assert gray.status == expected and len(gray.decision_digests) == calls
    assert gray.proposed_entry_veto == (expected == "HIDDEN_HARD_HAZARD")
    assert regular.status == "ROUTINE_QUIET" and not regular.alert
    assert not replay.misses
