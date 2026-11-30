"""Score T+1 sentiment after independent facts and references have been sealed."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from .evaluation import _read, freeze_json
from .evaluation_market import BJT, OBJECTS, decision_cutoffs

DIRECTIONAL = frozenset({"TAILWIND", "HEADWIND"})
VALID = DIRECTIONAL | {"NEUTRAL", "NEUTRAL_OR_UNCLEAR", "ABSTAINED", "CHAIN_SPLIT", "CONFLICT"}
REFERENCES = ("always_tailwind", "last_own_session", "last_market_session")


@dataclass(frozen=True)
class Prediction:
    signal_date: date
    matter: str
    instrument: str
    cutoff: datetime
    available_at: datetime
    direction: str
    strength: int | None = None
    in_brief: bool = False


def _latest(
    rows: Iterable[Prediction], windows: dict[date, tuple[datetime, ...]]
) -> list[Prediction]:
    best: dict[tuple[date, str], datetime] = {}
    valid = []
    for row in rows:
        if (
            row.direction not in VALID
            or row.cutoff.utcoffset() is None
            or (row.available_at.utcoffset() is None)
        ):
            raise ValueError("EVALUATION_PREDICTION_INVALID")
        if row.signal_date not in windows or row.cutoff not in windows[row.signal_date]:
            raise ValueError("EVALUATION_PREDICTION_SCOPE")
        if row.available_at > row.cutoff:
            continue
        key = row.signal_date, row.matter
        best[key] = max(best.get(key, row.cutoff), row.cutoff)
        valid.append(row)
    latest = defaultdict(list)
    for row in valid:
        if row.cutoff == best[row.signal_date, row.matter]:
            latest[row.signal_date, row.matter, row.instrument].append(row)
    resolved = []
    for group in latest.values():
        first = group[0]
        sides = {row.direction for row in group}
        strengths = {row.strength for row in group}
        # One matter has one vote for an object. Unresolved same-cutoff differences
        # contribute no directional vote.
        resolved.append(
            Prediction(
                first.signal_date,
                first.matter,
                first.instrument,
                first.cutoff,
                max(row.available_at for row in group),
                first.direction if len(sides) == 1 else "CONFLICT",
                first.strength if len(strengths) == 1 else None,
                any(row.in_brief for row in group),
            )
        )
    return resolved


def _vote(rows: list[Prediction]) -> str:
    sides = Counter(row.direction for row in rows)
    up, down = sides["TAILWIND"], sides["HEADWIND"]
    if up or down:
        if up == down:
            return "CHAIN_SPLIT"
        return "TAILWIND" if up > down else "HEADWIND"
    for status in ("CONFLICT", "CHAIN_SPLIT", "NEUTRAL", "NEUTRAL_OR_UNCLEAR", "ABSTAINED"):
        if sides[status]:
            return status
    return "NO_PREDICTION"


def _metric(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    comparable = [row for row in rows if row["actual"] is not None]
    outcomes: Counter[str] = Counter()
    by_direction: dict[str, Counter[str]] = defaultdict(Counter)
    for row in comparable:
        predicted, actual = row[field], row["actual"]
        if predicted not in DIRECTIONAL:
            outcome = predicted or "UNAVAILABLE"
        elif actual == "NEUTRAL":
            outcome = "FLAT"
        else:
            outcome = "HIT" if predicted == actual else "OPPOSITE"
        outcomes[outcome] += 1
        by_direction[str(predicted)][outcome] += 1
    eligible = len(comparable)
    decided = sum(row[field] in DIRECTIONAL for row in comparable)
    resolved = outcomes["HIT"] + outcomes["OPPOSITE"]
    return {
        "eligible_object_days": eligible,
        "decided_object_days": decided,
        "independent_trading_days": len({row["result_date"] for row in comparable}),
        "coverage": decided / eligible if eligible else None,
        "directional_hit_rate": outcomes["HIT"] / resolved if resolved else None,
        "hits_per_100_eligible_object_days": 100 * outcomes["HIT"] / eligible if eligible else None,
        "outcomes": dict(outcomes),
        "by_predicted_direction": {name: dict(counts) for name, counts in by_direction.items()},
        "actual_direction": dict(Counter(row["actual"] for row in comparable)),
    }


def _layer(
    predictions: list[Prediction],
    facts: dict[tuple[date, str], dict[str, Any]],
    refs: dict[tuple[date, datetime, str], dict[str, Any]],
    windows: dict[date, tuple[datetime, ...]],
    final_reference_cutoff: bool,
) -> dict[str, Any]:
    grouped: dict[tuple[date, str], list[Prediction]] = defaultdict(list)
    for prediction in predictions:
        grouped[prediction.signal_date, prediction.instrument].append(prediction)
    rows = []
    ranks, random_ranks = [], []
    strength_differences = []
    for (signal, target), row in sorted(facts.items()):
        votes = grouped.get((signal, target), [])
        cutoff = windows[signal][-1]
        if not final_reference_cutoff:
            cutoff = max((vote.cutoff for vote in votes), default=cutoff)
        reference = refs.get((signal, cutoff, target))
        if reference is None:
            raise ValueError("EVALUATION_CUTOFF_REFERENCE_UNAVAILABLE")
        actual = row["direction"]
        direction = _vote(votes)
        if votes and row["rank"] is not None:
            ranks.append(row["rank"])
            random_ranks.append((row["rank_candidate_count"] + 1) / 2)
        strengths = {vote.strength for vote in votes if vote.direction == direction}
        if row["strength"] is not None and len(strengths) == 1:
            (strength,) = strengths
            if strength is not None:
                strength_differences.append(abs(row["strength"] - strength))
        rows.append(
            {
                "signal_date": signal.isoformat(),
                "result_date": row["result_date"],
                "object": target,
                "cutoff": cutoff.isoformat(),
                "actual": actual,
                "prediction": direction,
                "matter_votes": dict(Counter(vote.direction for vote in votes)),
                **{name: reference[name] for name in REFERENCES},
            }
        )
    return {
        "matters": len({(row.signal_date, row.matter) for row in predictions}),
        "outside_candidate_matter_objects": sum(
            row.instrument not in OBJECTS for row in predictions
        ),
        "prediction": _metric(rows, "prediction"),
        "references": {name: _metric(rows, name) for name in REFERENCES},
        "strength": {
            "evaluated": len(strength_differences),
            "same": strength_differences.count(0),
            "within_one": sum(value <= 1 for value in strength_differences),
        },
        "rank": {
            "evaluated": len(ranks),
            "mean_rank": sum(ranks) / len(ranks) if ranks else None,
            "mean_random_rank": sum(random_ranks) / len(random_ranks) if random_ranks else None,
        },
        "object_days": rows,
    }


def freeze_predictions(path: Path, predictions: Iterable[Prediction]) -> str:
    rows = []
    for prediction in predictions:
        row = asdict(prediction)
        row.update(
            signal_date=prediction.signal_date.isoformat(),
            cutoff=prediction.cutoff.isoformat(),
            available_at=prediction.available_at.isoformat(),
        )
        rows.append(row)
    return freeze_json(
        path,
        {
            "schema": "quanthus.sentiment.predictions.v1",
            "sealed_at": datetime.now(timezone.utc).isoformat(),
            "rows": rows,
        },
    )


def score_t1(
    path: Path,
    *,
    predictions: Path,
    prediction_sha256: str,
    fact_cards: Path,
    fact_sha256: str,
    references: Path,
    reference_sha256: str,
    final_reference_cutoff: bool = False,
) -> str:
    prediction_input = _read(predictions, prediction_sha256)
    if prediction_input["schema"] != "quanthus.sentiment.predictions.v1":
        raise ValueError("EVALUATION_PREDICTION_SCHEMA")
    frozen = datetime.fromisoformat(prediction_input["sealed_at"])
    facts_input = _read(fact_cards, fact_sha256)
    reference_input = _read(references, reference_sha256)
    if facts_input["schema"] != "quanthus.sentiment.t1-fact-cards.v1" or (
        reference_input["schema"] != "quanthus.sentiment.references.v1"
    ):
        raise ValueError("EVALUATION_SCORE_INPUT_SCHEMA")
    baseline_sealed = datetime.fromisoformat(reference_input["sealed_at"])
    if frozen.utcoffset() is None or baseline_sealed.utcoffset() is None:
        raise ValueError("EVALUATION_CLOCK_REQUIRES_ZONE")
    facts, windows = {}, {}
    for day in facts_input["days"]:
        signal, result = (date.fromisoformat(day[key]) for key in ("signal_date", "result_date"))
        if set(card["object"] for card in day["cards"]) != set(OBJECTS):
            raise ValueError("EVALUATION_FACT_COVERAGE_MISMATCH")
        opens = datetime.combine(result, time(9, 30), BJT)
        if not facts_input["diagnostic"] and max(frozen, baseline_sealed) >= opens:
            raise ValueError("EVALUATION_FORECAST_FROZEN_AFTER_OPEN")
        windows[signal] = decision_cutoffs(signal, result)
        for card in day["cards"]:
            facts[signal, card["object"]] = dict(card, result_date=result.isoformat())
    refs = {
        (
            date.fromisoformat(row["signal_date"]),
            datetime.fromisoformat(row["cutoff"]),
            row["object"],
        ): row
        for row in reference_input["rows"]
    }
    forecast = (
        Prediction(
            **dict(
                row,
                signal_date=date.fromisoformat(row["signal_date"]),
                cutoff=datetime.fromisoformat(row["cutoff"]),
                available_at=datetime.fromisoformat(row["available_at"]),
            )
        )
        for row in prediction_input["rows"]
    )
    latest = _latest(forecast, windows)
    selected = [row for row in latest if row.in_brief]
    if any(count > 5 for count in Counter(row.signal_date for row in selected).values()):
        raise ValueError("EVALUATION_BRIEF_EXCEEDS_FIVE_CARDS")
    return freeze_json(
        path,
        {
            "schema": "quanthus.sentiment.t1-score.v1",
            "prediction_sha256": prediction_sha256,
            "fact_sha256": fact_sha256,
            "reference_sha256": reference_sha256,
            "status": "EVALUATED"
            if any(row["direction"] is not None for row in facts.values())
            else "NOT_EVALUATED",
            "all": _layer(latest, facts, refs, windows, final_reference_cutoff),
            "brief": _layer(selected, facts, refs, windows, final_reference_cutoff),
        },
    )
