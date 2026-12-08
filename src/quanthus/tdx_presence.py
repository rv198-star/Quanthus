"""Read-only validation and retry decisions for the 0.9.12 TDX evidence cache."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


CLASSIFICATIONS = {"PRESENT_PRICED", "PRESENT_ZERO", "ABSENT", "UNKNOWN"}


@dataclass(frozen=True)
class TdxEvidence:
    market_date: str
    raw_sha256: str
    raw_bytes: int
    entries: Mapping[str, str]

    @property
    def has_priced(self) -> bool:
        return "PRESENT_PRICED" in self.entries.values()


def load(path: Path, package: Path, market_date: str, codes: tuple[str, ...]) -> TdxEvidence | None:
    """Load one verified evidence file and its immutable package."""

    try:
        document = json.loads(path.read_bytes())
        if (
            document.get("schema") != "tdx-presence-evidence.v1"
            or document.get("provider") != "tdx"
            or document.get("market_date") != market_date
            or document.get("status") != "SUCCESS"
            or not isinstance(document.get("raw_sha256"), str)
            or len(document["raw_sha256"]) != 64
            or not isinstance(document.get("raw_bytes"), int)
            or document["raw_bytes"] <= 0
            or not package.is_file()
        ):
            return None
        raw = package.read_bytes()
        if len(raw) != document["raw_bytes"]:
            return None
        if hashlib.sha256(raw).hexdigest() != document["raw_sha256"]:
            return None
        raw_entries = document.get("entries")
        if not isinstance(raw_entries, dict):
            return None
        entries = {}
        for code in codes:
            item = raw_entries.get(code)
            if not isinstance(item, dict) or item.get("classification") not in CLASSIFICATIONS:
                return None
            entries[code] = item["classification"]
        return TdxEvidence(market_date, document["raw_sha256"], len(raw), entries)
    except (OSError, TypeError, ValueError, KeyError, json.JSONDecodeError):
        return None


def should_retry(
    code: str, frequency: str, status: str | None, evidence: TdxEvidence | None,
    *, round_number: int = 1, normal_rounds: int = 11,
) -> bool:
    """Return whether an unresolved BaoStock row should enter another round.

    A row absent from the verified results (status None) is unresolved. Rounds
    beyond the normal budget amplify only TDX-positive daily rows; ABSENT rows
    and every 5m row keep the ordinary budget.
    """

    if status == "SUCCESS":
        return False
    classification = evidence.entries.get(code) if evidence is not None else None
    if not in_round_budget(code, frequency, classification, round_number, normal_rounds):
        return False
    if status is None:
        return True
    if frequency == "1d" and status == "EMPTY" and classification != "PRESENT_PRICED":
        # An answered EMPTY is terminal for suspended (PRESENT_ZERO), absent
        # and unknown rows alike; a FAILED row instead means no per-request
        # answer was ever received, so even PRESENT_ZERO rows keep retrying
        # inside the ordinary budget - BaoStock can still return a zeroed
        # success row or an EMPTY answer for a suspended symbol.
        return False
    return status in {"FAILED", "EMPTY"}


def in_round_budget(
    code: str, frequency: str, classification: str | None, round_number: int, normal_rounds: int,
) -> bool:
    """Rounds past the normal budget are reserved for TDX-positive daily rows."""

    return (round_number <= normal_rounds
            or (frequency == "1d" and classification == "PRESENT_PRICED"))
