from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from quanthus.decision_api import request_digest
from quanthus.sentiment.contracts import AnchorBar, AnchorSession, NewsItem, SourceClock
from quanthus.sentiment.dag import Trigger, TriggerInput, run_trigger
from quanthus.sentiment.decisions import DecisionResult, Opinion, PublicCase, batch_request
from quanthus.sentiment.runtime import ACTUAL, PUBLIC, SCHEMA, _clock, run, sha256_text
from quanthus.sentiment.trees import Policy

ROOT = Path(__file__).resolve().parents[3]


def v26():
    return Policy.load(ROOT / "config/sentiment/dag.v2.6.json")


def row(item, published, *, received=None, precision="EXACT", kind="disclosure", grade="official"):
    text = "实际控制人被留置"
    return {
        "id": item,
        "revision": "v1",
        "source_id": "issuer",
        "url": "https://example.com/filing",
        "title": text,
        "content": text,
        "content_sha256": sha256_text(text),
        "kind": kind,
        "grade": grade,
        "precision": precision,
        "basis": "synthetic",
        "published_at": published,
        "received_at": received,
        "evidence": [{"ref": "fixture", "sha256": "a" * 64}],
        "uses": ["stage1_public_text_or_market", "stage1_actual_shadow"],
    }


def package(*rows):
    return {
        "schema": SCHEMA,
        "input_version": "fixture-v1",
        "case": "fixture",
        "signal_date": "2026-03-20",
        "target_date": "2026-03-23",
        "records": list(rows),
    }


def test_public_and_actual_clocks_keep_late_input_out_of_0800():
    now = "2026-03-23T07:31:00+08:00"
    later = "2026-03-23T08:01:00+08:00"
    payload = package(row("known", now, received=later), row("unknown", now, grade="attributed"))
    public = run(payload, v26(), PUBLIC)
    actual = run(payload, v26(), ACTUAL)
    assert [len(stage["cards"]) for stage in public["stages"]] == [0, 2, 0]
    assert public["stages"][1]["cards"][1]["received_at"] is None
    assert [len(stage["cards"]) for stage in actual["stages"]] == [0, 0, 1]
    assert actual["stages"][2]["parent_sha256"] == actual["stages"][1]["sha256"]
    assert actual["rejected"] == [{"id": "unknown", "reason": "ACTUAL_RECEIPT_UNAVAILABLE"}]


def test_unclassified_news_delegated_for_single_security_observation_is_retained():
    at = "2026-03-23T07:30:00+08:00"
    target = {"security_code": "300207", "venue": "XSHE"}
    text = "控股股东补充质押部分股份。"
    valid = {
        **row("watch", at, received=at, kind="news", grade="attributed"),
        "title": text,
        "content": text,
        "content_sha256": sha256_text(text),
        "observation_target": target,
    }

    def first_card(payload, mode=ACTUAL):
        return run(payload, v26(), mode)["stages"][1]["cards"][0]

    shadow = {**package(valid), "use": "RAW_TRIAL_ONLY"}
    card = first_card(shadow)
    assert card["status"] == "OBSERVATION_NEWS"
    assert card["observation_target"] == target
    assert card["action"] == "READ_ONLY"
    assert not {"request_sha256", "public_excerpt", "event_direction"} & card.keys()

    assert first_card(package(valid))["status"] == "NO_EVENT_SHORT_CIRCUIT"
    assert first_card(shadow, PUBLIC)["status"] == "NO_EVENT_SHORT_CIRCUIT"
    invalid = {**valid, "observation_target": {**target, "security_code": "bad"}}
    assert first_card({**package(invalid), "use": "RAW_TRIAL_ONLY"})["status"] == (
        "NO_EVENT_SHORT_CIRCUIT"
    )
    low = {**valid, "grade": "unconfirmed"}
    assert first_card({**package(low), "use": "RAW_TRIAL_ONLY"})["status"] == "UNCONFIRMED_LEAD"
    price = "公司股价上涨2%，分析师看涨后市。"
    market = {**valid, "title": price, "content": price, "content_sha256": sha256_text(price)}
    assert first_card({**package(market), "use": "RAW_TRIAL_ONLY"})["status"] == "MARKET_BACKGROUND"


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ("公司未收到结案通知。公司已被立案调查。", "DISCLOSURE_FACT_ALERT"),
        ("尚未收到结案通知；收到立案告知书。", "DISCLOSURE_FACT_ALERT"),
        ("公司尚未收到立案告知书。", "DISCLOSURE_FACT"),
        ("公司尚未收到证监会出具的《行政处罚事先告知书》。", "DISCLOSURE_FACT"),
    ],
)
def test_disclosure_negation_respects_statement_boundary(body, status):
    at = "2026-03-23T07:30:00+08:00"
    notice = {
        **row("investigation", at, received=at),
        "title": "关于监管事项的提示",
        "content": body,
        "content_sha256": sha256_text(body),
    }
    replay = run(package(notice), v26(), ACTUAL)
    (card,) = replay["stages"][1]["cards"]
    assert card["status"] == status
    assert card["action"] == "READ_ONLY"
    assert replay["stages"][1]["network_calls"] == 0


def test_public_date_and_revision_late_window_and_low_confidence():
    target = package(
        row("date-bound", "2026-03-23", precision="DATE"),
        row("low", "2026-03-23T07:00:00+08:00", grade="unconfirmed"),
        row("am-news", "2026-03-23T08:30:00+08:00", kind="news"),
        row("revision", "2026-03-23T09:29:25+08:00", kind="news"),
    )
    target["target_session_close"] = True
    stages = run(target, v26(), PUBLIC)["stages"]
    assert [len(stage["cards"]) for stage in stages] == [0, 1, 0, 2]
    assert stages[1]["cards"][0]["status"] == "UNCONFIRMED_LEAD"
    assert stages[2]["network_calls"] == 0
    assert {card["id"] for card in stages[3]["cards"]} == {"am-news", "revision"}


def test_existing_account_path_binds_0800_policy_and_parent(batch, envelope, policy):
    at_8 = _clock(f"{batch.next_trade_date}T08:00:00+08:00")
    at_9 = at_8.replace(hour=9, minute=5)
    overnight = TriggerInput(batch, envelope, Trigger.OVERNIGHT, at_8, "COMPLETE")
    pre = TriggerInput(batch, envelope, Trigger.PREOPEN, at_9, "COMPLETE")
    with pytest.raises(ValueError, match="TRIGGER_CLOCK_MISMATCH"):
        run_trigger(overnight, policy)
    parent = run_trigger(overnight, v26())
    assert run_trigger(pre, v26(), prior=parent).parent_digest == parent.sha256
    with pytest.raises(ValueError, match="TRIGGER_PARENT_MISMATCH"):
        run_trigger(pre, v26(), prior=replace(parent, envelope_digest="wrong"))


def test_news_question_only_changes_for_new_contract():
    item = PublicCase("news", "tariff", ("macro",))
    original = batch_request("p", (item,))
    contextual = batch_request("p", (replace(item, known_material=("earlier statement",)),))
    assert original.questions[1:] == contextual.questions[1:]
    assert original.questions[0].name == contextual.questions[0].name
    assert "相对给定的已知材料" in contextual.questions[0].instructions
    assert "earlier statement" in contextual.input and "earlier statement" not in original.input


def test_late_market_values_wait_for_market_window_and_do_not_form_price_shape():
    session = {
        "instrument": "SOX",
        "session_open": "2026-03-20T22:30:00+08:00",
        "session_close": "2026-03-21T04:00:00+08:00",
    }
    schedule = row("sox-schedule", "2026-03-23T07:30:00+08:00", kind="schedule")
    schedule["market"] = {**session, "session_proof": True}
    close = row("sox-close", "2026-03-23T08:01:00+08:00", kind="market")
    close["market"] = {**session, "close": "102", "return": "0.02", "complete": True}
    event = row("sox-event", "2026-03-20T21:00:00+08:00", kind="news")
    event["topics"] = ["semiconductor"]
    inputs = package(schedule, close, event)
    inputs["target_session_close"] = True
    warm, overnight, preopen, after_close = run(inputs, v26(), PUBLIC)["stages"]
    assert warm["market"]["observations"] == []
    assert overnight["market"]["observations"][0]["status"] == "SCHEDULE_REFERENCE_ONLY"
    assert overnight["price"][0]["status"] == "ANCHOR_UNAVAILABLE"
    assert preopen["market"]["status"] == "INHERITED_NO_RECHECK"
    assert after_close["price"][0]["status"] == "ANCHOR_UNAVAILABLE"
    assert after_close["market"]["observations"][1]["direction"] == "UP"


@pytest.mark.parametrize(
    ("anchor", "text", "primary_side", "opposite_side", "prices", "confirmation"),
    [
        (
            "SOX",
            "芯片企业宣布收购一家设备供应商。",
            "TAILWIND",
            "HEADWIND",
            ("101", "110", "100", "109", "100"),
            "GENUINE_OVERNIGHT_BID",
        ),
        (
            "CL",
            "OPEC 批准提前恢复原油产量。",
            "HEADWIND",
            "TAILWIND",
            ("99", "100", "91", "92", "100"),
            "CONFIRMED_HEADWIND",
        ),
    ],
)
@pytest.mark.parametrize(
    (
        "disagrees",
        "horizon",
        "review_confidence",
        "bars_available",
        "precision",
        "release_hour",
        "event_status",
        "price_status",
    ),
    [
        (False, 2, "0.95", True, "EXACT", "22", "ACCEPTED", None),
        (False, 2, "0.65", True, "EXACT", "22", "ACCEPTED", None),
        (False, 2, "0.55", True, "EXACT", "22", "MODEL_LOW_CONFIDENCE", "EVENT_NOT_QUALIFIED"),
        (True, 2, "0.95", True, "EXACT", "22", "EVENT_CONTESTED_BY_MODELS", "EVENT_NOT_QUALIFIED"),
        (False, 1, "0.95", True, "EXACT", "22", "MODEL_LOW_CONFIDENCE", "EVENT_NOT_QUALIFIED"),
        (False, 2, "0.95", False, "EXACT", "22", "ACCEPTED", "ANCHOR_UNAVAILABLE"),
        (False, 2, "0.95", True, "MINUTE", "22", "ACCEPTED", None),
        (False, 2, "0.95", True, "HOUR", "21", "ACCEPTED", None),
        (False, 2, "0.95", True, "HOUR", "22", "ACCEPTED", "ANCHOR_UNAVAILABLE"),
    ],
)
def test_shadow_price_uses_dag_event_verdict_and_publication_clock(
    batch,
    envelope,
    anchor,
    text,
    primary_side,
    opposite_side,
    prices,
    confirmation,
    disagrees,
    horizon,
    review_confidence,
    bars_available,
    precision,
    release_hour,
    event_status,
    price_status,
):
    class LocalAnswers:
        primary = "primary"
        online = None
        replay = None

        def classify(self, cases, *_args, review=False, **_kwargs):
            opinion = Opinion(
                Decimal("0.75"),
                "OFFICIAL_CONFIRMED",
                opposite_side if review and disagrees else primary_side,
                Decimal(review_confidence if review else "0.55" if horizon == 1 else "0.75"),
                horizon,
                "review" if review else "initial",
            )
            return tuple(DecisionResult(opinion, "OK") for _ in cases)

    signal, target = batch.trade_date.isoformat(), batch.next_trade_date.isoformat()
    release = f"{signal}T{release_hour}:00:00+08:00"
    receipt = f"{signal}T23:00:00+08:00"
    session_open = f"{signal}T22:30:00+08:00"
    session_close = f"{target}T05:00:00+08:00"
    bar_arrival = f"{target}T07:30:00+08:00"
    policy = v26()
    event = {
        **row("event", release, received=receipt, precision=precision, kind="news"),
        "title": text,
        "content": text,
        "content_sha256": sha256_text(text),
    }
    session = {
        "instrument": anchor,
        "session_open": session_open,
        "session_close": session_close,
    }
    schedule = {
        **row("schedule", bar_arrival, received=bar_arrival, kind="schedule"),
        "market": {**session, "session_proof": True},
    }
    market = {
        **row("bar", bar_arrival, received=bar_arrival, kind="market"),
        "market": {
            **session,
            **dict(zip(("open", "high", "low", "close", "previous_close"), prices, strict=True)),
            "volume_ratio": "1.5",
            "previous_close_same_series": True,
            "complete": True,
        },
    }
    records = (event, schedule, market) if bars_available else (event, schedule)
    inputs = {**package(*records), "signal_date": signal, "target_date": target}
    warm, overnight, preopen = run(inputs, policy, ACTUAL, lane=LocalAnswers())["stages"]
    assert not warm["cards"] and preopen["network_calls"] == 0
    card = overnight["cards"][0]
    price_status = price_status or confirmation
    assert card["event_status"] == event_status
    assert overnight["price"][0]["anchor"] == anchor
    assert overnight["price"][0]["status"] == price_status
    assert card["published_at"] == release and card["received_at"] == receipt

    if precision == "EXACT":
        open_at, close_at, received_at = map(_clock, (session_open, session_close, bar_arrival))
        bars = (
            (
                AnchorBar(
                    anchor,
                    open_at,
                    close_at,
                    received_at,
                    *map(Decimal, prices),
                    "bars",
                    volume_ratio=Decimal("1.5"),
                ),
            )
            if bars_available
            else ()
        )
        formal = run_trigger(
            TriggerInput(
                batch,
                envelope,
                Trigger.OVERNIGHT,
                _clock(overnight["cutoff"]),
                "COMPLETE",
                news=(
                    NewsItem(
                        "event",
                        text,
                        text,
                        SourceClock("issuer", "v1", _clock(release), _clock(receipt)),
                        event["url"],
                    ),
                ),
                anchors=bars,
                anchor_sessions=(AnchorSession(anchor, open_at, close_at, received_at),),
            ),
            policy,
            lane=LocalAnswers(),
        )
        assert formal.events[0].status == event_status
        assert list(formal.events[0].decision_digests) == list(card["decision_digests"])
        assert [sector.status for sector in formal.sectors] == (
            [price_status] if event_status == "ACCEPTED" else []
        )


def test_date_only_actual_receipt_has_no_imputed_midnight_and_bad_neighbor_isolated():
    notice = row("dated", "2026-03-22", received="2026-03-22T16:00:00+08:00", precision="DATE")
    actual = run(package(notice, None), v26(), ACTUAL)
    public = run(package(notice), v26(), PUBLIC)
    assert actual["rejected"] == [{"id": None, "reason": "SOURCE_ROW_MALFORMED"}]
    assert actual["stages"][1]["cards"][0]["visible_at"] == notice["received_at"]
    assert public["stages"][1]["cards"][0]["visible_at"] == "2026-03-23T00:00:00+08:00"


def test_resend_older_revision_and_conflict_do_not_make_false_preopen_delta():
    first = row("d", "2026-03-23T07:00:00+08:00", received="2026-03-23T07:01:00+08:00")
    resend = {**first, "received_at": "2026-03-23T08:30:00+08:00"}
    old = {**resend, "revision": "older", "published_at": "2026-03-23T06:59:00+08:00"}
    conflicting = {**resend, "revision": "different"}
    for items in ((first, resend, old), (old, resend, first)):
        _, main, preopen = run(package(*items), v26(), ACTUAL)["stages"]
        assert main["cards"][0]["visible_at"] == first["received_at"]
        assert preopen["cards"] == preopen["version_conflicts"] == []
        assert preopen["parent_sha256"] == main["sha256"]
    _, main, preopen = run(package(conflicting, first), v26(), ACTUAL)["stages"]
    assert main["cards"][0]["status"] == "DISCLOSURE_FACT_ALERT"
    assert preopen["parent_sha256"] == main["sha256"]
    assert preopen["cards"] == []
    assert preopen["version_conflicts"] == [{"source_id": "issuer", "id": "d", "track": None}]


def test_news_routing_preserves_factual_quote_and_deduplicates_same_material():
    mixed = row("mixed", "2026-03-23T07:00:00+08:00", kind="news")
    content = "分析师称，芯片公司正式签署供应协议。该公司股价上涨8%。"
    mixed.update(title="芯片股涨超8%", content=content, content_sha256=sha256_text(content))
    repeat = {**mixed, "revision": "v2", "published_at": "2026-03-23T07:10:00+08:00"}
    report = run(package(mixed, {**repeat, "id": "cross-post"}), v26(), PUBLIC)
    cards = report["stages"][1]["cards"]
    assert [item["status"] for item in cards] == ["MODEL_PENDING_756", "DUPLICATE"]
    # The next session gets a new revision with unchanged text.
    other = {**repeat, "published_at": "2026-03-23T08:15:00+08:00"}
    pkg = package(mixed, other)
    pkg["target_session_close"] = True
    stages = run(pkg, v26(), PUBLIC)["stages"]
    assert stages[3]["cards"][0]["status"] == "DUPLICATE"


@pytest.mark.parametrize(
    ("content", "fact"),
    (
        ("芯片公司正式签署供应协议。该公司股价上涨8%。", "芯片公司正式签署供应协议"),
        ("芯片公司正式签署供应协议，股价上涨8%。", "芯片公司正式签署供应协议"),
        ("芯片公司正式签署供应协议后股价上涨8%。", "芯片公司正式签署供应协议"),
        ("央行公布新规后相关指数上涨2%。", "央行公布新规"),
        ("芯片公司正式签署供应协议推动股价走强。", "芯片公司正式签署供应协议"),
        ("芯片股涨超8%，分析师看涨后市。", None),
    ),
)
def test_mixed_news_builds_price_free_request(tmp_path, content, fact):
    import json
    from decimal import Decimal

    from quanthus.decision_api import DecisionTimeoutError
    from quanthus.sentiment.decisions import DecisionLane, OnlineBudget, Reservation

    when = "2026-03-23T07:00:00+08:00"
    source = row("mixed", when, received=when, kind="news")
    source.update(
        title="政策或公司事件报道",
        content=content,
        content_sha256=sha256_text(content),
        uses=[*source["uses"], "stage1_model_transport"],
    )
    calls = []

    def capture(request, _deadline):
        calls.append(json.loads(request.input)["c000"]["text"])
        raise DecisionTimeoutError("local capture only")

    policy = v26()
    budget = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal(".01"), 1),
        capture,
        clock=lambda: 10.0,
        ledger_path=tmp_path / "mixed.sqlite",
    )
    lane = DecisionLane("primary", "secondary", online=budget)
    report = run(package(source), policy, ACTUAL, lane=lane, window_deadline=11.0)
    (card,) = report["stages"][1]["cards"]
    if fact is None:
        assert card["status"] == "MARKET_BACKGROUND"
        assert calls == []
    else:
        assert card["status"] == "ONLINE_DECISION_TIMEOUT"
        assert len(calls) == 1
        assert calls[0].rstrip("。") == fact


@pytest.mark.parametrize(
    ("body", "expected_fact"),
    (
        (
            "3月23日，国务院常务会议审议资本市场投融资改革草案。券商预计芯片股仍有反弹空间。",
            "3月23日,国务院常务会议审议资本市场投融资改革草案",
        ),
        (
            "券商预计3月23日，国务院常务会议将审议资本市场投融资改革草案。芯片股仍有反弹空间。",
            None,
        ),
        ("国务院常务会议研究春季校餐保障。券商看涨后市。", None),
    ),
)
def test_policy_meeting_fact_survives_outlook_headline(body, expected_fact):
    when = "2026-03-23T07:00:00+08:00"
    source = row("briefing", when, received=when, kind="news", grade="attributed")
    source.update(title="券商：短期可关注芯片板块", content=body, content_sha256=sha256_text(body))
    (card,) = run(package(source), v26(), ACTUAL)["stages"][1]["cards"]
    assert card["confidence"] == "MEDIUM"
    assert card["action"] == "READ_ONLY"
    if expected_fact is None:
        assert card["status"] == "MARKET_BACKGROUND"
        assert "request_sha256" not in card
    else:
        assert card["status"] == "MODEL_PENDING_756"
        assert card["topics"] == ("macro",)
        request = batch_request(
            "pending-756", (PublicCase("news", expected_fact, ("macro",), known_material=()),)
        )
        assert card["request_sha256"] == request_digest(request)


def test_news_batch_uses_existing_budget_and_never_runs_at_0905(tmp_path):
    import json
    from decimal import Decimal

    from quanthus.decision_api.backends import parse_openai_ga_response
    from quanthus.sentiment.decisions import DecisionLane, OnlineBudget, Reservation

    policy = v26()
    calls = []

    def call(request, deadline):
        calls.append((json.loads(request.input), deadline))
        answers = []
        for atom in request.questions:
            item = {"type": atom.type, "name": atom.name}
            if atom.type == "predicate":
                item["probability"] = 0.93
            elif atom.type == "choice":
                item.update(choice=atom.choices[0].value, confidence=0.98)
            else:
                item.update(
                    score=2,
                    confidence=0.96,
                    probabilities=[{"label": atom.levels[2].label, "value": 2, "probability": 1}],
                )
            answers.append(item)
        return parse_openai_ga_response({"model": request.model, "answers": answers})

    budget = OnlineBudget(
        policy,
        lambda _: Reservation(Decimal("0.01"), 2),
        call,
        clock=lambda: 10.0,
        ledger_path=tmp_path / "budget.sqlite",
    )
    lane = DecisionLane("primary", "secondary", online=budget)

    def news(item, hour, text):
        when = f"2026-03-23T{hour}:00+08:00"
        record = row(item, when, received=when, kind="news")
        return {
            **record,
            "title": text,
            "content": text,
            "content_sha256": sha256_text(text),
            "uses": [*record["uses"], "stage1_model_transport"],
        }

    payload = package(
        news("a", "07:00", "芯片公司正式签署供应协议"),
        news("b", "07:01", "央行批准试点新一轮外汇措施"),
        news("too-late", "08:59", "交易所撤回国债期货规则变更"),
    )
    stages = run(payload, policy, ACTUAL, lane=lane, window_deadline=11.0)["stages"]
    assert len(calls) == 1 and list(calls[0][0]) == ["c000", "c001"]
    assert calls[0][1] == 11.0
    assert all(card["status"] == "ACCEPTED" for card in stages[1]["cards"])
    assert stages[2]["cards"] == [] and stages[2]["network_calls"] == 0
    payload["use"] = "RAW_TRIAL_ONLY"
    local = run(payload, policy, ACTUAL, lane=lane, window_deadline=11.0)
    assert {card["status"] for card in local["stages"][1]["cards"]} == {
        "MODEL_TRANSPORT_NOT_ADMITTED"
    }
    assert len(calls) == 1


def test_v2613_matches_frozen_news_question_variants():
    import hashlib
    import json

    from quanthus.decision_api.backends import request_to_openai_ga

    expected = (
        (None, "1c8efbddc766f985c2a28582221832445104cbf52782f424afc7d81b278f78c2"),
        ((), "9bf89854f94af7bc61479352a8bdc4660bd9ae37bb81d607eccb0c4b897cb864"),
    )
    for known, checksum in expected:
        req = batch_request("gpt-6-luna", (PublicCase("news", "证据", known_material=known),))
        questions = request_to_openai_ga(req)["questions"]
        frozen = json.dumps(questions, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        assert hashlib.sha256(frozen.encode()).hexdigest() == checksum


@pytest.mark.parametrize(
    ("scope", "direction", "confidence", "status", "display_direction", "label"),
    [
        ("MACRO_OR_MARKET", "HEADWIND", 0.80, "ACCEPTED", "HEADWIND", None),
        ("SECTOR_OR_INDUSTRY", "HEADWIND", 0.64, "MODEL_LOW_CONFIDENCE", "HEADWIND", "低置信倾向"),
        ("SECTOR_OR_INDUSTRY", "NEUTRAL_OR_UNCLEAR", 0.80, "ACCEPTED", None, None),
    ],
)
def test_v2613_news_cards_preserve_scope_direction_and_confidence(
    scope, direction, confidence, status, display_direction, label
):
    from quanthus.decision_api.backends import parse_openai_ga_response
    from quanthus.sentiment.decisions import DecisionLane

    class Replay:
        def decide(self, request):
            choices = {
                "source_certainty": "OFFICIAL_CONFIRMED",
                "impact_scope": scope,
                "direction": direction,
            }
            answers = []
            for question in request.questions:
                key = question.name.split(".")[-1]
                answer = {"type": question.type, "name": question.name}
                if key == "is_substantive_new_shock":
                    answer["probability"] = 0.95
                elif key == "impact_horizon":
                    answer.update(
                        score=2,
                        confidence=0.99,
                        probabilities=[
                            {
                                "label": "WEEKS_TO_QUARTER",
                                "value": 2,
                                "probability": 1.0,
                            }
                        ],
                    )
                else:
                    answer.update(
                        choice=choices[key],
                        confidence=0.90
                        if request.model == "review" or key != "direction"
                        else confidence,
                    )
                answers.append(answer)
            return parse_openai_ga_response({"model": request.model, "answers": answers})

    when = "2026-03-23T07:00:00+08:00"
    source = row("policy", when, received=when, kind="news")
    text = "半导体公司正式签署供应协议"
    source.update(title=text, content=text, content_sha256=sha256_text(text))
    stages = run(
        package(source), v26(), ACTUAL, lane=DecisionLane("primary", "review", replay=Replay())
    )["stages"]
    (card,) = stages[1]["cards"]
    assert card["opinion"]["impact_scope"] == scope
    assert card["event_direction"] == display_direction
    assert card["event_status"] == status and card.get("direction_label") == label
    assert card["action"] == "READ_ONLY"
    if scope == "MACRO_OR_MARKET":
        assert card["topics"] == ("semiconductor",)
        assert stages[1]["price"] == []
    assert stages[2]["network_calls"] == 0
