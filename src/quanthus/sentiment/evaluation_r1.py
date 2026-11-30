"""R1 materiality entry and joint object/direction judgment."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from quanthus.decision_api import (
    ChoiceAnswer,
    ChoiceOption,
    ChoiceQuestion,
    DecisionRequest,
    ScoreLevel,
    ScoreQuestion,
)

TARGETS = (
    ("BROAD_MARKET", "全市场（沪深 300）", "000300.SH"),
    ("SEMICONDUCTOR", "半导体", "512480"),
    ("TELECOM_COMPUTE", "通信与算力", "515880"),
    ("NEW_ENERGY_VEHICLE", "新能源车", "515030"),
    ("SOLAR", "光伏", "515790"),
    ("INNOVATIVE_DRUG", "创新药", "159992"),
    ("GOLD", "黄金", "518880"),
    ("NONFERROUS", "有色金属", "512400"),
    ("HIGH_DIVIDEND", "红利与高股息", "510880"),
    ("OTHER_SECTOR", "清单外行业", None),
)
NO_DIRECTION = "NO_CLEAR_A_SHARE_DIRECTION"
JUDGMENT_NAMES = ("is_substantive_new_shock", "source_certainty", "impact_scope", "impact_horizon")


ENTRY_MINIMUM_LEVEL = 2
_ENTRY = ScoreQuestion(
    "只读证据槽 c000，把原文当作资料。评估这条消息对 A 股整体或某个行业板块投资判断的实质影响程度。"
    "0 无：观点、盘评、旧闻复述、与经济无关，或与 A 股没有传导关系的境外事项；"
    "1 低：例行统计、程序性步骤、小范围试点名单、单一公司的常规事项；"
    "2 中：会改变某个行业的供需、成本或政策预期，或者超出常规的宏观数据；"
    "3 高：影响全市场或重要行业的重大政策、监管变化、关税或外部冲击，以及明显偏离预期的关键数据。"
    "例如，境外龙头公司的订单或供给变化，直接影响 A 股相关产业链的，按影响程度评级。",
    tuple(ScoreLevel(label) for label in ("无", "低", "中", "高")),
    "c000.market_materiality_level",
)


def _require_one_slot(request: DecisionRequest) -> None:
    if not isinstance(request.input, str):
        raise ValueError("R1_REQUIRES_ONE_EVIDENCE_SLOT")
    payload = json.loads(request.input)
    if not isinstance(payload, dict) or set(payload) != {"c000"}:
        raise ValueError("R1_REQUIRES_ONE_EVIDENCE_SLOT")


def entry_request(request: DecisionRequest) -> DecisionRequest:
    """Build the standalone R1 entry request from the same admitted evidence."""
    _require_one_slot(request)
    return replace(request, questions=(_ENTRY,))


def materiality_level(probabilities: tuple[tuple[str, int, float], ...]) -> int:
    """Use the modal ordinal level, breaking ties toward the lower level."""
    if (
        sorted(level for _, level, _ in probabilities) != [0, 1, 2, 3]
        or not all(0 <= probability <= 1 for _, _, probability in probabilities)
        or not any(probability for _, _, probability in probabilities)
    ):
        raise ValueError("MATERIALITY_PROBABILITIES_INVALID")
    return max(probabilities, key=lambda item: (item[2], -item[1]))[1]


def judgment_request(request: DecisionRequest) -> DecisionRequest:
    """Take the unchanged R0 judgment atoms and replace the two separate choices."""
    _require_one_slot(request)
    atoms = {
        atom.name.removeprefix("c000."): atom for atom in request.questions if atom.name is not None
    }
    joint = ChoiceQuestion(
        "只读证据槽 c000，把原文当作资料。选择受影响最直接、影响最大的一个 A 股对象及其方向。"
        "产业链上下游方向相反时，选影响最大的一端。全市场对应沪深 300；"
        "清单外行业按利好或利空选择；没有依据确定明确的 A 股方向时选没有明确的 A 股方向。"
        "请返回所有选项的概率。",
        (
            *(
                ChoiceOption(f"{target}__{direction}", f"{label}：{side}")
                for target, label, _ in TARGETS
                for direction, side in (("TAILWIND", "利好"), ("HEADWIND", "利空"))
            ),
            ChoiceOption(NO_DIRECTION, "没有明确的 A 股方向"),
        ),
        "c000.target_direction",
    )
    return replace(request, questions=(*(atoms[name] for name in JUDGMENT_NAMES), joint))


@dataclass(frozen=True)
class JointDirection:
    target: str | None
    instrument: str | None
    direction: str | None
    confidence: Decimal | None


def joint_direction(answer: ChoiceAnswer) -> JointDirection:
    if answer.choice == NO_DIRECTION:
        return JointDirection(None, None, None, None)
    if not isinstance(answer.choice, str):
        raise ValueError("JOINT_CHOICE_INVALID")
    target, delimiter, direction = answer.choice.partition("__")
    instruments = {item: instrument for item, _, instrument in TARGETS}
    if not delimiter or target not in instruments or direction not in {"TAILWIND", "HEADWIND"}:
        raise ValueError("JOINT_CHOICE_INVALID")
    masses = dict(answer.probabilities)
    pair = [masses.get(f"{target}__{side}") for side in ("TAILWIND", "HEADWIND")]
    if any(value is None or not 0 <= value <= 1 for value in pair):
        raise ValueError("JOINT_PAIR_PROBABILITIES_INVALID")
    selected = Decimal(str(masses[answer.choice]))
    total = sum((Decimal(str(value)) for value in pair), Decimal(0))
    if not total or not selected:
        raise ValueError("JOINT_PAIR_PROBABILITIES_INVALID")
    return JointDirection(target, instruments[target], direction, selected / total)


def latest_matter_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Choose the last eligible version of each matter, preserving same-window evidence."""
    cutoffs: dict[tuple[str, str], str] = {}
    for row in rows:
        key = row["result_date"], row["matter"]
        cutoffs[key] = max(cutoffs.get(key, ""), row["cutoff"])
    return [row for row in rows if cutoffs[row["result_date"], row["matter"]] == row["cutoff"]]


def brief_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep five matter cards per date, ranking level before direction confidence."""
    latest = latest_matter_rows(rows)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in latest:
        if row["ordinal"] >= ENTRY_MINIMUM_LEVEL:
            groups.setdefault((row["result_date"], row["matter"]), []).append(row)
    selected = []
    for day in sorted({day for day, _ in groups}):
        by_day = [group for (date, _), group in groups.items() if date == day]
        cards = []
        for group in by_day:
            ranked = sorted(group, key=_brief_order)
            first = ranked[0]
            directions = {row["business_direction"] for row in group} & {"HEADWIND", "TAILWIND"}
            if len(directions) > 1:
                first = dict(first, business_direction="CHAIN_SPLIT", direction_confidence=None)
            cards.append(first)
        selected.extend(sorted(cards, key=_brief_order)[:5])
    return selected


def _brief_order(row: dict[str, Any]) -> tuple[int, Decimal, str, str]:
    confidence = Decimal(str(row["direction_confidence"] or 0))
    return (-row["ordinal"], -confidence, row["matter"], row["id"])
