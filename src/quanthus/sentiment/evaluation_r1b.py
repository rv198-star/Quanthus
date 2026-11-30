"""Matched second-stage requests and probability semantics for R1b."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from quanthus.decision_api import (
    ChoiceAnswer,
    ChoiceOption,
    ChoiceQuestion,
    DecisionRequest,
    DecisionResponse,
    ScoreAnswer,
)

from .evaluation_market import decision_cutoffs
from .evaluation_r1 import (
    ENTRY_MINIMUM_LEVEL,
    NO_DIRECTION,
    TARGETS,
    entry_request,
    judgment_request,
    latest_matter_rows,
    materiality_level,
)

SIDES = frozenset({"HEADWIND", "TAILWIND"})
SPLIT = "CHAIN_SPLIT"
INSTRUMENTS = {target: instrument for target, _, instrument in TARGETS}


_PRIMARY_TARGET = ChoiceQuestion(
    "只读证据槽 c000，把原文当作资料。选出这条消息最直接影响的一个对象。"
    "影响整体市场或宏观选全市场；行业影响在列表中选最接近的行业，"
    "列表外的行业选其他行业；没有明确对象选无。",
    (
        *(
            ChoiceOption(
                target,
                {"BROAD_MARKET": "全市场", "OTHER_SECTOR": "其他行业"}.get(target, label),
            )
            for target, label, _ in TARGETS
        ),
        ChoiceOption("NONE", "无明确对象"),
    ),
    "c000.primary_target",
)


def split_request(request: DecisionRequest) -> DecisionRequest:
    """Keep the original direction and object choices, dropping the entry atoms."""
    atoms = tuple(
        atom
        for atom in request.questions
        if atom.name not in {"c000.market_materiality", "c000.market_materiality_level"}
    )
    entry_request(request)  # Verify the caller supplied exactly one evidence slot.
    if not any(atom.name == _PRIMARY_TARGET.name for atom in atoms):
        atoms = (*atoms, _PRIMARY_TARGET)
    if {atom.name for atom in atoms} != {
        "c000.is_substantive_new_shock",
        "c000.source_certainty",
        "c000.impact_scope",
        "c000.direction",
        "c000.impact_horizon",
        "c000.primary_target",
    }:
        raise ValueError("R1B_SPLIT_QUESTIONS_INVALID")
    return replace(request, questions=atoms)


def revised_request(request: DecisionRequest) -> DecisionRequest:
    merged = judgment_request(split_request(request))
    joint = merged.questions[-1]
    assert isinstance(joint, ChoiceQuestion)
    revised = replace(
        joint,
        instructions=(
            joint.instructions + "受影响的行业不在清单内时，选清单外行业并给出方向。"
            "同一链条方向相反、难分主次时，选产业链分化。"
        ),
        choices=(*joint.choices[:-1], ChoiceOption(SPLIT, "产业链分化"), joint.choices[-1]),
    )
    return replace(merged, questions=(*merged.questions[:-1], revised))


def after_entry(
    request: DecisionRequest, entry_response: DecisionResponse, *, revised: bool = False
) -> DecisionRequest | None:
    """Return stage two only when the frozen four-level rule admits stage one."""
    answer = entry_response.require_named("c000.market_materiality_level")
    if not isinstance(answer, ScoreAnswer):
        raise ValueError("R1B_ENTRY_ANSWER_INVALID")
    if materiality_level(answer.probabilities) < ENTRY_MINIMUM_LEVEL:
        return None
    return revised_request(request) if revised else split_request(request)


@dataclass(frozen=True)
class Judgment:
    target: str | None
    instrument: str | None
    direction: str
    object_probability: Decimal | None = None
    direction_confidence: Decimal | None = None
    joint_probability: Decimal | None = None


def _probability(answer: ChoiceAnswer, option: str) -> Decimal | None:
    mass = dict(answer.probabilities).get(option)
    return Decimal(str(mass)) if mass is not None and 0 <= mass <= 1 else None


def from_split(object_answer: ChoiceAnswer, direction_answer: ChoiceAnswer) -> Judgment:
    target, direction = str(object_answer.choice), str(direction_answer.choice)
    object_mass = _probability(object_answer, target)
    direction_mass = _probability(direction_answer, direction)
    if direction not in SIDES or target not in INSTRUMENTS:
        return Judgment(
            target,
            INSTRUMENTS.get(target),
            direction if direction not in SIDES else "ABSTAINED",
            object_mass,
        )
    # The separate atoms supply marginals, so the joint for ranking is their product.
    return Judgment(
        target,
        INSTRUMENTS[target],
        direction,
        object_mass,
        direction_mass,
        object_mass * direction_mass
        if object_mass is not None and direction_mass is not None
        else None,
    )


def from_joint(answer: ChoiceAnswer) -> Judgment:
    option = str(answer.choice)
    if option in {NO_DIRECTION, SPLIT}:
        return Judgment(None, None, SPLIT if option == SPLIT else "NEUTRAL_OR_UNCLEAR")
    target, _, direction = option.partition("__")
    if target not in INSTRUMENTS or direction not in SIDES:
        raise ValueError("R1B_JOINT_CHOICE_INVALID")
    tailwind = _probability(answer, f"{target}__TAILWIND")
    headwind = _probability(answer, f"{target}__HEADWIND")
    chosen = tailwind if direction == "TAILWIND" else headwind
    object_mass = tailwind + headwind if tailwind is not None and headwind is not None else None
    if object_mass is not None and object_mass > 1:
        raise ValueError("R1B_JOINT_PROBABILITY_INVALID")
    confidence = chosen / object_mass if chosen is not None and object_mass else None
    return Judgment(target, INSTRUMENTS[target], direction, object_mass, confidence, chosen)


def receipt_window(received: datetime, calendar: list[date]) -> tuple[date, date, datetime]:
    """Use 22:30 and 08:00 only. The 09:05 window carries local state."""
    if received.utcoffset() is None or calendar != sorted(set(calendar)):
        raise ValueError("R1B_RECEIPT_CLOCK_INVALID")
    for signal, result in zip(calendar[:-1], calendar[1:], strict=True):
        for cutoff in decision_cutoffs(signal, result)[:2]:
            if received <= cutoff:
                return signal, result, cutoff
    raise ValueError("R1B_RESULT_SESSION_UNAVAILABLE")


def brief_order(row: dict[str, Any]) -> tuple[int, Decimal, str, str]:
    return (
        -row["ordinal"],
        -Decimal(row["joint_probability"] or 0),
        row["matter"],
        row["id"],
    )


def collapse_matter_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one last-window vote per matter and object with explicit sign conflicts."""
    grouped: dict[tuple[str, str, str | None], list[dict[str, Any]]] = {}
    for row in latest_matter_rows(rows):
        grouped.setdefault((row["result_date"], row["matter"], row["instrument"]), []).append(row)
    collapsed = []
    for (_, _, instrument), choices in grouped.items():
        directional = [row for row in choices if row["business_direction"] in SIDES]
        row = min(directional or choices, key=brief_order)
        if instrument and len({item["business_direction"] for item in directional}) > 1:
            row = dict(row, business_direction="CONFLICT", joint_probability=None)
        collapsed.append(row)
    return collapsed


def select_brief(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select up to five distinct matters per result session in probability order."""
    selected: list[dict[str, Any]] = []
    for result in sorted({row["result_date"] for row in rows}):
        matters: set[str] = set()
        for row in sorted(
            (r for r in rows if r["result_date"] == result and r["ordinal"] >= 2),
            key=brief_order,
        ):
            if row["matter"] in matters:
                continue
            matters.add(row["matter"])
            selected.append(row)
            if len(matters) == 5:
                break
    return selected
