"""Bind a sealed TDX market snapshot to the formal no-send notification path."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from quanthus.sentiment.market_temperature_facts import (
    MarketFactsError,
    validate_facts_snapshot,
)

MEMBER_NAME = "MARKET-FACTS.json"


@dataclass(frozen=True)
class BoundMarketFacts:
    facts: dict[str, Any] | None
    status: str
    reason: str | None
    market_date: str
    seal_at: str
    member_sha256: str | None
    actual_sha256: str | None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("JSON_OBJECT_REQUIRED")
    return value


def sealed_session_fields(sealed_receipt: Mapping[str, Any], session: Mapping[str, Any] | None) -> tuple[str, str]:
    """Return the exact prior complete trading session and seal cutoff."""

    if session is None or not isinstance(session.get("previous_session"), str):
        raise MarketFactsError("PREVIOUS_SESSION_MISSING")
    previous = session["previous_session"]
    receipt_previous = sealed_receipt.get("previous_session")
    if receipt_previous not in (None, previous):
        raise MarketFactsError("PREVIOUS_SESSION_MISMATCH")
    seal_at = sealed_receipt.get("sealed_at")
    if not isinstance(seal_at, str) or not seal_at:
        raise MarketFactsError("SEALED_AT_MISSING")
    return previous, seal_at


def load_bound_market_facts(
    *,
    sealed_dir: Path,
    sealed_receipt: Mapping[str, Any],
    session: Mapping[str, Any] | None,
) -> BoundMarketFacts:
    """Load one digest-bound market snapshot or degrade with one reason."""

    market_date, seal_at = sealed_session_fields(sealed_receipt, session)
    members = sealed_receipt.get("members")
    member_sha = members.get(MEMBER_NAME) if isinstance(members, dict) else None
    path = sealed_dir / MEMBER_NAME
    if not member_sha:
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_MISSING", market_date, seal_at, None, None)
    if not isinstance(member_sha, str) or len(member_sha) != 64:
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_DIGEST_INVALID", market_date, seal_at, str(member_sha), None)
    if not path.is_file():
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_FILE_MISSING", market_date, seal_at, member_sha, None)
    try:
        actual_sha = _sha256(path)
        if actual_sha != member_sha:
            return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_DIGEST_MISMATCH", market_date, seal_at, member_sha, actual_sha)
        facts = _json(path)
        validate_facts_snapshot(
            facts,
            seal_at=seal_at,
            expected_market_date=market_date,
            expected_sha256=member_sha,
            actual_sha256=actual_sha,
        )
    except (OSError, json.JSONDecodeError, MarketFactsError, ValueError) as exc:
        reason = str(exc) or exc.__class__.__name__
        return BoundMarketFacts(None, "UNAVAILABLE", reason, market_date, seal_at, member_sha, None)
    return BoundMarketFacts(facts, "READY", None, market_date, seal_at, member_sha, actual_sha)
