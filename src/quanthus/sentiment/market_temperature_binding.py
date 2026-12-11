"""Bind a sealed TDX market snapshot to the formal no-send notification path."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from quanthus.sentiment.market_temperature_facts import (
    MarketFactsError,
    parse_instant,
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
    planned_cutoff: str | None
    effective_cutoff: str | None
    member_sha256: str | None
    actual_sha256: str | None


def sealed_session_fields(sealed_receipt: Mapping[str, Any], session: Mapping[str, Any] | None) -> tuple[str, str, str, str]:
    """Return the prior complete trading session and the effective knowledge cutoff.

    The effective cutoff is the earliest of the formal decision_cutoff
    (09:25 Beijing on the result date), the planned seal cutoff recorded in
    the sealed receipt and the actual sealed_at instant, so neither a late
    seal nor a missing decision cutoff ever widens what the snapshot was
    allowed to know.
    """

    if session is None or not isinstance(session.get("previous_session"), str):
        raise MarketFactsError("PREVIOUS_SESSION_MISSING")
    previous = session["previous_session"]
    receipt_previous = sealed_receipt.get("previous_session")
    if not isinstance(receipt_previous, str) or receipt_previous != previous:
        raise MarketFactsError("PREVIOUS_SESSION_MISMATCH")
    seal_at = sealed_receipt.get("sealed_at")
    if not isinstance(seal_at, str) or not seal_at:
        raise MarketFactsError("SEALED_AT_MISSING")
    planned = sealed_receipt.get("cutoff")
    if not isinstance(planned, str) or not planned:
        raise MarketFactsError("PLANNED_CUTOFF_MISSING")
    decision = sealed_receipt.get("decision_cutoff")
    if not isinstance(decision, str) or not decision:
        raise MarketFactsError("DECISION_CUTOFF_MISSING")
    actual_instant = parse_instant(seal_at, "sealed_at")
    planned_instant = parse_instant(planned, "cutoff")
    decision_instant = parse_instant(decision, "decision_cutoff")
    effective = min(actual_instant, planned_instant, decision_instant).isoformat()
    return previous, seal_at, planned, effective


def load_bound_market_facts(
    *,
    sealed_dir: Path,
    sealed_receipt: Mapping[str, Any],
    session: Mapping[str, Any] | None,
) -> BoundMarketFacts:
    """Load one digest-bound market snapshot or degrade with one reason.

    Every failure mode degrades the market temperature alone inside this one
    call; nothing is raised to the notification build, so the news chain is
    never interrupted by missing or unbound session metadata, a missing
    member, a corrupt file, a digest mismatch, or a stale or late snapshot.
    The member bytes are read exactly once and both the digest check and the
    JSON parse consume that same single read.
    """

    try:
        market_date, seal_at, planned, effective = sealed_session_fields(sealed_receipt, session)
    except Exception as exc:  # noqa: BLE001 - degrade-only contract
        reason = str(exc) or exc.__class__.__name__
        return BoundMarketFacts(None, "UNAVAILABLE", reason, "", "", None, None, None, None)
    members = sealed_receipt.get("members")
    member_sha = members.get(MEMBER_NAME) if isinstance(members, dict) else None
    path = sealed_dir / MEMBER_NAME
    if not member_sha:
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_MISSING", market_date, seal_at, planned, effective, None, None)
    if not isinstance(member_sha, str) or len(member_sha) != 64:
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_DIGEST_INVALID", market_date, seal_at, planned, effective, str(member_sha), None)
    if not path.is_file():
        return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_FILE_MISSING", market_date, seal_at, planned, effective, member_sha, None)
    try:
        raw = path.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != member_sha:
            return BoundMarketFacts(None, "UNAVAILABLE", "MARKET_FACTS_MEMBER_DIGEST_MISMATCH", market_date, seal_at, planned, effective, member_sha, actual_sha)
        facts = json.loads(raw)
        if not isinstance(facts, dict):
            raise MarketFactsError("MARKET_FACTS_JSON_OBJECT_REQUIRED")
        validate_facts_snapshot(
            facts,
            seal_at=effective,
            expected_market_date=market_date,
            expected_sha256=member_sha,
            actual_sha256=actual_sha,
        )
    except Exception as exc:  # noqa: BLE001 - degrade-only contract
        reason = str(exc) or exc.__class__.__name__
        return BoundMarketFacts(None, "UNAVAILABLE", reason, market_date, seal_at, planned, effective, member_sha, None)
    return BoundMarketFacts(facts, "READY", None, market_date, seal_at, planned, effective, member_sha, actual_sha)
