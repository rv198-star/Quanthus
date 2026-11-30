from datetime import date, datetime
from decimal import Decimal

from quanthus.decision_api import ChoiceAnswer, DecisionResponse, ScoreAnswer, TokenUsage
from quanthus.sentiment.decisions import PublicCase, batch_request
from quanthus.sentiment.evaluation_market import BJT
from quanthus.sentiment.evaluation_r1b import (
    after_entry,
    collapse_matter_rows,
    from_joint,
    from_split,
    receipt_window,
    select_brief,
)


def test_two_stages_keep_context_and_declared_answer_paths():
    base = batch_request("model", (PublicCase("news", "qualified text", known_material=()),))

    def entry(probs):
        return DecisionResponse(
            model="model",
            answers=(
                ScoreAnswer(
                    0,
                    0.8,
                    tuple(zip(("无", "低", "中", "高"), range(4), probs, strict=True)),
                    "c000.market_materiality_level",
                ),
            ),
            usage=TokenUsage(),
            raw={},
        )

    assert after_entry(base, entry((0.1, 0.4, 0.4, 0.1))) is None
    split = after_entry(base, entry((0.1, 0.1, 0.7, 0.1)))
    revised = after_entry(base, entry((0.1, 0.1, 0.7, 0.1)), revised=True)
    assert split and revised and split.input == revised.input == base.input
    assert {q.name for q in split.questions} - {q.name for q in revised.questions} == {
        "c000.primary_target",
        "c000.direction",
    }
    assert {q.name for q in revised.questions} - {q.name for q in split.questions} == {
        "c000.target_direction"
    }
    assert {o.value for o in revised.questions[-1].choices} >= {
        "CHAIN_SPLIT",
        "NO_CLEAR_A_SHARE_DIRECTION",
        "OTHER_SECTOR__HEADWIND",
    }


def test_probabilities_preserve_joint_denominator_and_split():
    result = from_joint(
        ChoiceAnswer(
            "SOLAR__HEADWIND",
            0.4,
            (("SOLAR__HEADWIND", 0.4), ("SOLAR__TAILWIND", 0.1)),
        )
    )
    assert (result.object_probability, result.direction_confidence, result.joint_probability) == (
        Decimal(".5"),
        Decimal(".8"),
        Decimal(".4"),
    )
    result = from_split(
        ChoiceAnswer("SOLAR", 0.3, (("SOLAR", 0.3),)),
        ChoiceAnswer("HEADWIND", 0.7, (("HEADWIND", 0.7),)),
    )
    assert result.joint_probability == Decimal(".21")
    neutral = from_split(
        ChoiceAnswer("SOLAR", 0.3, (("SOLAR", 0.3),)),
        ChoiceAnswer("NEUTRAL_OR_UNCLEAR", 0.7, (("NEUTRAL_OR_UNCLEAR", 0.7),)),
    )
    assert (neutral.instrument, neutral.direction, neutral.joint_probability) == (
        "515790",
        "NEUTRAL_OR_UNCLEAR",
        None,
    )
    assert from_joint(ChoiceAnswer("CHAIN_SPLIT", 0.6, ())).direction == "CHAIN_SPLIT"
    assert from_joint(ChoiceAnswer("SOLAR__HEADWIND", 0.6, ())).direction_confidence is None


def test_preopen_late_news_waits_for_close_window():
    calendar = [date(2026, 11, d) for d in (26, 27, 30)]
    fri = date(2026, 11, 27)
    clock = datetime(2026, 11, 27, 8, 1, tzinfo=BJT)
    assert receipt_window(clock, calendar) == (
        fri,
        date(2026, 11, 30),
        datetime(2026, 11, 27, 22, 30, tzinfo=BJT),
    )
    assert receipt_window(clock.replace(minute=0), calendar)[1] == fri


def test_same_object_opposition_and_joint_probability_brief_order():
    def card(matter, instrument, direction, joint, ordinal=2, day="2026-11-27"):
        return dict(
            id=f"{matter}-{instrument}",
            matter=matter,
            instrument=instrument,
            business_direction=direction,
            joint_probability=joint,
            ordinal=ordinal,
            cutoff=day + "T08:00:00+08:00",
            result_date=day,
        )

    rows = [
        card("M7", "512480", "HEADWIND", ".3"),
        card("M7", "515790", "TAILWIND", ".4"),
        card("C", "512480", "TAILWIND", ".6"),
        card("C", "512480", "HEADWIND", ".2"),
        card("A", "000300.SH", "HEADWIND", ".4"),
        card("B", "000300.SH", "TAILWIND", ".4"),
        card("H", "000300.SH", "HEADWIND", ".1", 3),
        card("D", "000300.SH", "HEADWIND", ".8"),
    ]
    collapsed = collapse_matter_rows(rows)
    assert [
        (r["matter"], r["instrument"]) for r in collapsed if r["business_direction"] == "CONFLICT"
    ] == [("C", "512480")]
    assert [r["matter"] for r in select_brief(collapsed)] == ["H", "D", "A", "B", "M7"]
