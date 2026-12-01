from datetime import date, datetime, timedelta
from pathlib import Path

from quanthus.decision_api import ChoiceAnswer, DecisionResponse, ScoreAnswer, TokenUsage
from quanthus.sentiment.daily_contract import verified_publication
from quanthus.sentiment.daily_eval import (
    VERSIONS,
    Day,
    digest,
    evaluate,
    read,
    request_for,
    seal,
    verify_versions,
    wire,
)
from quanthus.sentiment.evaluation_market import BJT

CONFIG = Path(__file__).resolve().parents[3] / "config/sentiment"


def test_daily_evaluation_runs_three_frozen_paths_with_shared_entry(tmp_path):
    calls = []

    class GeminiDouble:
        def request(self, req, _directory):
            request = wire(req)
            calls.append(request)
            score = ScoreAnswer(
                2,
                0.8,
                (("无", 0, 0.05), ("低", 1, 0.05), ("中", 2, 0.8), ("高", 3, 0.1)),
                "c000_market_materiality_level",
            )
            joint = ChoiceAnswer(
                "BROAD_MARKET__HEADWIND",
                0.8,
                (("BROAD_MARKET__HEADWIND", 0.8), ("BROAD_MARKET__TAILWIND", 0.1)),
                "c000_target_direction",
            )
            target = ChoiceAnswer(
                "BROAD_MARKET", 0.8, (("BROAD_MARKET", 0.8),), "c000_primary_target"
            )
            side = ChoiceAnswer("HEADWIND", 0.8, (("HEADWIND", 0.8),), "c000_direction")
            by_name = {a.name: a for a in (score, joint, target, side)}
            answers = tuple(by_name[q.name] for q in request.questions if q.name in by_name)
            return DecisionResponse(
                model=request.model, answers=answers, usage=TokenUsage(), raw={}
            )

    assert set(verify_versions(CONFIG)) == set(VERSIONS)
    base = request_for("某行业龙头下调产能，股价涨 12%。", CONFIG)
    assert "12%" not in base.input
    d = Day(date(2026, 11, 27), date(2026, 11, 30))
    assert d.bounds("night")[0] == datetime(2026, 11, 27, 22, 30, tzinfo=BJT)
    assert d.bounds("night")[1] == datetime(2026, 11, 30, 8, tzinfo=BJT)
    row = {
        "id": "A",
        "received_at": "2026-11-27T11:00:00+08:00",
        "body_available_at": "2026-11-27T11:01:00+08:00",
        "content_sha256": "a" * 64,
    }
    cards = evaluate(row, "MODEL_PENDING_756", base, GeminiDouble(), tmp_path, d, "day")
    assert [len(req.questions) for req in calls] == [1, 6, 5, 8]
    assert all(card["business_direction"] == "HEADWIND" for card in cards.values())
    assert cards[VERSIONS[2]]["joint_probability"] == "0.8"
    assert all(req.input == base.input for req in calls)


def test_seal_counts_missing_versions_and_distinguishes_missing_slot(tmp_path):
    now = datetime.now(BJT)
    d = Day(now.date(), now.date() + timedelta(days=1))
    slots = {"day": {"items": [{"id": "not_finished", "key": "absent"}]}}
    receipt = seal(tmp_path, d, dict.fromkeys(VERSIONS, "frozen"), slots, "prereg")
    assert receipt["missing_slots"] == ["night"]
    assert all(x == {"JUDGED": 0, "FILTERED": 0, "MISSING": 1} for x in receipt["counts"].values())
    assert read(tmp_path / "SEALED.json") == receipt
    assert receipt["sealed_at"]
    assert verified_publication(tmp_path)["status"] == "ON_TIME"
    assert all(digest(tmp_path / file) == sha for file, sha in receipt["members"].items())
