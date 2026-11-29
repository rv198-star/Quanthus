"""Assign archived B2 receipts and evaluate the three frozen entry rules."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from fractions import Fraction
from typing import Any

from .evaluation_market import decision_cutoffs

_RULES = ("keyword", "binary", "ordinal")
_CLASSES = ("MUST_JUDGE", "OPTIONAL", "SHOULD_FILTER")


def receipt_window(received: datetime, sessions: Iterable[date]) -> tuple[date, date, datetime]:
    """Return the preceding session, first eligible result session and its first cutoff."""
    calendar = tuple(sessions)
    if received.utcoffset() is None or sorted(set(calendar)) != list(calendar):
        raise ValueError("B2_CLOCK_OR_CALENDAR_INVALID")
    for signal, result in zip(calendar[:-1], calendar[1:], strict=True):
        for cutoff in decision_cutoffs(signal, result):
            if received <= cutoff:
                return signal, result, cutoff
    raise ValueError("B2_RESULT_SESSION_UNAVAILABLE")


def entry_membership(row: Mapping[str, Any]) -> dict[str, bool | None]:
    probability, level = row["binary"], row["ordinal"]
    return {
        "keyword": row["keyword"],
        "binary": None if probability is None else probability >= 0.50,
        "ordinal": None if level is None else level >= 2,
    }


def _counts(rows: Sequence[Mapping[str, Any]], rule: str) -> dict[str, Any]:
    passed = [r for r in rows if entry_membership(r)[rule] is True]
    answered = [r for r in rows if entry_membership(r)[rule] is not None]
    return {
        "total": len(rows),
        "answered": len(answered),
        "passed": len(passed),
        "missing": len(rows) - len(answered),
        "pass_rate_all": len(passed) / len(rows) if rows else None,
        "pass_rate_answered": len(passed) / len(answered) if answered else None,
        "matters": len({r["matter"] for r in rows}),
        "answered_matters": len({r["matter"] for r in answered}),
        "passed_matters": len({r["matter"] for r in passed}),
    }


def evaluate_entries(
    rows: Iterable[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Use enrichment for recall and the frozen stratified base sample for false pass."""
    pool = tuple(rows)
    by_id = {r["id"]: r for r in pool}
    if len(by_id) != len(pool) or not set(labels) <= set(by_id):
        raise ValueError("B2_ENTRY_LABEL_IDS_INVALID")
    marked = [dict(by_id[item], **label) for item, label in labels.items()]
    per_class = defaultdict(list)
    for row in marked:
        per_class[row["label"]].append(row)
    must = per_class["MUST_JUDGE"]
    unseen = [r for r in must if r["matter"] not in {"M4", "M5"}]
    base = [r for r in marked if r["set"] == "base"]
    filters = [r for r in base if r["label"] == "SHOULD_FILTER"]
    population = Counter(r["layer"] for r in pool)
    samples = Counter(r["layer"] for r in base)
    if population.keys() != samples.keys():
        raise ValueError("B2_ENTRY_BASE_MISSING_LAYER")
    weights = {layer: Fraction(count, samples[layer]) for layer, count in population.items()}
    output = {}
    for rule in _RULES:
        weighted_passes = sum(
            (weights[r["layer"]] for r in filters if entry_membership(r)[rule] is True), Fraction()
        )
        weighted_filters = sum((weights[r["layer"]] for r in filters), Fraction())
        weighted_answered = sum(
            (weights[r["layer"]] for r in filters if entry_membership(r)[rule] is not None),
            Fraction(),
        )
        output[rule] = {
            **{name: _counts(per_class[name], rule) for name in _CLASSES},
            "must_excluding_r2_M4_M5": _counts(unseen, rule),
            "base_should_filter": _counts(filters, rule),
            "weighted_false_pass_full_package_share": float(weighted_passes / len(pool)),
            "weighted_false_pass_among_filters": (
                float(weighted_passes / weighted_filters) if weighted_filters else None
            ),
            "weighted_false_pass_among_answered_filters": (
                float(weighted_passes / weighted_answered) if weighted_answered else None
            ),
        }
    return {
        "rules": output,
        "population": len(pool),
        "labelled": len(marked),
        "weights": {
            layer: {
                "population": population[layer],
                "sample": samples[layer],
                "weight": str(weight),
            }
            for layer, weight in weights.items()
        },
    }
