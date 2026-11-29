import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from quanthus.decision_api import DecisionResponse, ReplayBackend, TokenUsage
from quanthus.sentiment.decisions import PublicCase, batch_request
from quanthus.sentiment.evaluation import EvaluationItem, freeze_batch, read_frozen_batch
from quanthus.sentiment.evaluation_market import (
    BENCHMARK,
    BJT,
    OBJECTS,
    DailyClose,
    decision_cutoffs,
    freeze_fact_cards,
    freeze_references,
)
from quanthus.sentiment.evaluation_score import Prediction, freeze_predictions, score_t1


def test_replay_batch_is_single_item_and_preserves_frozen_response(tmp_path):
    class LocalReplay(ReplayBackend):
        def __init__(self):
            self.requests = []

        def decide(self, request):
            self.requests.append(request)
            return DecisionResponse((), "actual", TokenUsage(), raw={"model_version": "v-next"})

    req = batch_request("requested", (PublicCase("news", "本机回放"),))
    frozen = tmp_path / "responses"
    backend = LocalReplay()
    checksum = freeze_batch(
        (EvaluationItem("one", req), EvaluationItem("two", req)),
        frozen,
        replay=backend,
    )
    rows = read_frozen_batch(frozen / "FROZEN.json", checksum)
    assert backend.requests == [req, req]
    assert [(r["actual_model"], r["actual_model_version"]) for r in rows] == [
        ("actual", "v-next"),
        ("actual", "v-next"),
    ]
    (frozen / "0001.json").write_text("{}")
    with pytest.raises(ValueError, match="EVALUATION_DIGEST_MISMATCH"):
        read_frozen_batch(frozen / "FROZEN.json", checksum)
    with pytest.raises(ValueError, match="EVALUATION_REQUIRES_ONE_ITEM_PER_REQUEST"):
        freeze_batch(
            (
                EvaluationItem(
                    "multi",
                    batch_request(
                        "requested", (PublicCase("news", "一"), PublicCase("news", "二"))
                    ),
                ),
            ),
            tmp_path / "multi",
            replay=backend,
        )


def close_time(day):
    return datetime.combine(day, datetime.min.time(), BJT) + timedelta(hours=15)


def test_facts_references_and_scoring_use_independent_t1_evidence(tmp_path):
    signal, result = date(2026, 11, 26), date(2026, 11, 27)
    history = tuple(signal - timedelta(days=i) for i in range(20, -1, -1))
    calendar = (*history, result)
    values = []
    for instrument in OBJECTS:
        for index, day in enumerate(history):
            price = Decimal(100 + index * 2 + index % 2)
            if instrument != BENCHMARK:
                price += Decimal(index % 5)
            values.append(DailyClose(instrument, day, price, close_time(day)))
        values.append(
            DailyClose(
                instrument,
                result,
                Decimal(146 if instrument == BENCHMARK else 145),
                close_time(result),
            )
        )
    next_day = result + timedelta(days=1)
    bogus = DailyClose(BENCHMARK, next_day, Decimal("NaN"), close_time(next_day))
    snapshot = (*values, bogus)
    facts, refs = tmp_path / "facts.json", tmp_path / "refs.json"
    fact_hash = freeze_fact_cards(facts, calendar, snapshot, (signal,), close_time(result))
    ref_hash = freeze_references(refs, calendar, snapshot, (signal,))
    base = json.loads(facts.read_bytes())["days"][0]
    assert len(base["cards"]) == 9 and base["cards"][0]["direction"] == "TAILWIND"
    assert base["cards"][0]["history_returns"] == 20
    assert base["cards"][0]["rank"] is not None
    assert all(card["three_day_retention"] == "NOT_EVALUATED_T1_ONLY" for card in base["cards"])
    assert all(
        row["last_market_session"] == "TAILWIND" for row in json.loads(refs.read_bytes())["rows"]
    )

    warm, night, pre = decision_cutoffs(signal, result)
    records = (
        Prediction(signal, "updated", BENCHMARK, warm, warm, "HEADWIND"),
        Prediction(signal, "updated", BENCHMARK, night, night, "TAILWIND", 2, True),
        Prediction(signal, "updated", BENCHMARK, night, night, "TAILWIND", 2, True),
        Prediction(signal, "updated", BENCHMARK, pre, pre + timedelta(seconds=1), "HEADWIND"),
        Prediction(signal, "another", BENCHMARK, night, night, "HEADWIND"),
        Prediction(signal, "split", "512480", pre, pre, "NEUTRAL"),
        Prediction(signal, "outside", "999999", warm, warm, "TAILWIND"),
    )
    frozen = tmp_path / "predictions.json"
    prediction_hash = freeze_predictions(frozen, records)
    report = tmp_path / "score.json"
    score_t1(
        report,
        predictions=frozen,
        prediction_sha256=prediction_hash,
        fact_cards=facts,
        fact_sha256=fact_hash,
        references=refs,
        reference_sha256=ref_hash,
    )
    parsed = json.loads(report.read_bytes())
    full = parsed["all"]
    assert full["matters"] == 4 and full["outside_candidate_matter_objects"] == 1
    broad = full["object_days"][0]
    assert broad["object"] == BENCHMARK and broad["prediction"] == "CHAIN_SPLIT"
    assert broad["matter_votes"] == {"HEADWIND": 1, "TAILWIND": 1}
    assert full["prediction"]["eligible_object_days"] == 9
    assert full["prediction"]["decided_object_days"] == 0
    assert parsed["brief"]["prediction"]["outcomes"]["HIT"] == 1
    assert parsed["brief"]["prediction"]["hits_per_100_eligible_object_days"] == pytest.approx(
        100 / 9
    )
    assert len(full["references"]) == 3


def test_late_t1_remains_unevaluated(tmp_path):
    signal, result = date(2026, 11, 27), date(2026, 11, 30)
    prior = DailyClose(BENCHMARK, signal, Decimal(100), close_time(signal))
    late = replace(prior, session=result, available_at=close_time(result) + timedelta(minutes=1))
    path = tmp_path / "facts.json"
    freeze_fact_cards(path, (signal, result), [prior, late], (signal,), close_time(result))
    data = json.loads(path.read_bytes())
    assert all(c["direction"] is c["rank"] is None for c in data["days"][0]["cards"])
    with pytest.raises(ValueError, match="EVALUATION_SIGNAL_DAY_OUTSIDE_PARTITION"):
        freeze_fact_cards(path, (signal, result), [], (result,), datetime.now(timezone.utc))


def test_diagnostic_history_override_and_single_object_rank(tmp_path):
    signal, result = date(2026, 11, 25), date(2026, 11, 26)
    history = tuple(signal - timedelta(days=i) for i in range(20, -1, -1))
    calendar = (*history, result)
    values = [
        DailyClose(BENCHMARK, day, Decimal(100 + index), close_time(day))
        for index, day in enumerate(calendar)
    ]
    regular, diagnostic = tmp_path / "regular.json", tmp_path / "diagnostic.json"
    freeze_fact_cards(regular, calendar, values, (signal,), close_time(result))
    freeze_fact_cards(
        diagnostic,
        calendar,
        values,
        (signal,),
        close_time(result),
        history_returns={
            (BENCHMARK, history[2]): Decimal("0.2"),
            (BENCHMARK, result): Decimal("-0.9"),
        },
    )
    standard = json.loads(regular.read_bytes())["days"][0]["cards"][0]
    alternative = json.loads(diagnostic.read_bytes())["days"][0]["cards"][0]
    assert standard["return"] == alternative["return"]
    assert standard["volatility_score"] != alternative["volatility_score"]
    assert alternative["history_returns"] == 20
    assert alternative["rank_candidate_count"] == 1
    assert alternative["rank"] is None
