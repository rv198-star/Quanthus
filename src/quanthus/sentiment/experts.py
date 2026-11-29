"""Stage 2 protocol adapters. The caller must admit receipt evidence explicitly."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from quanthus.expert_protocols import (
    ConstraintOutput,
    ConstraintScope,
    EvidenceKind,
    ExpertApplicability,
    ExpertContext,
    ExpertEvidenceRef,
    RequiredAction,
    ScoringOutput,
    VetoAuthority,
    VetoOutput,
)

from .contracts import WatchEnvelope, digest
from .dag import Receipt
from .trees import MARKET_HEAT, SECTOR_ENTRY_RISKS, SectorFinding

_APPLY = ExpertApplicability.APPLICABLE
_ABSTAIN = ExpertApplicability.ABSTAINED
_FEATURE = "sentiment.admitted_receipt"
_VERSION = "1.0.0"


@dataclass(frozen=True)
class OpinionFact:
    security_id: str
    snapshot_id: str
    available_through: datetime
    receipt_sha256: str
    veto_reason: str | None
    regime_status: str | None
    catalyst_strength: Decimal | None

    @property
    def fingerprint(self) -> str:
        return digest(self)


def project_facts(
    receipt: Receipt,
    envelope: WatchEnvelope,
    *,
    strong_probability: Decimal = Decimal("0.8"),
) -> tuple[OpinionFact, ...]:
    envelope.pair(receipt.batch)
    if digest(envelope) != receipt.envelope_digest:
        raise ValueError("RECEIPT_ENVELOPE_MISMATCH")
    hazards: dict[str, str] = {}
    for result in receipt.disclosures:
        if result.proposed_entry_veto:
            security = result.security.security_id
            if security not in hazards or result.status == "STATUTORY_HARD_HAZARD":
                hazards[security] = result.status
    sectors: dict[str, list[SectorFinding]] = {}
    for sector in receipt.sectors:
        sectors.setdefault(sector.cluster_id, []).append(sector)
    sha256 = receipt.sha256
    projected = []
    for row in envelope.rows:
        states = sectors.get(row.cluster.cluster_id, []) if row.cluster else []
        reasons = [item.entry_risk for item in states]
        risk = next(
            (reason for reason in reasons if reason is not None and reason != MARKET_HEAT),
            MARKET_HEAT if MARKET_HEAT in reasons else None,
        )
        catalyst = None
        if states and all(
            item.regime == "TAILWIND"
            and item.status == "GENUINE_OVERNIGHT_BID"
            and item.event.certainty == "OFFICIAL_CONFIRMED"
            and item.event.horizon is not None
            and item.event.horizon >= 2
            and item.event.probability is not None
            and item.event.probability >= strong_probability
            for item in states
        ):
            catalyst = min(
                item.event.probability for item in states if item.event.probability is not None
            )
        projected.append(
            OpinionFact(
                row.security.security_id,
                receipt.batch.snapshot_id,
                receipt.cutoff,
                sha256,
                hazards.get(row.security.security_id),
                risk,
                catalyst,
            )
        )
    return tuple(projected)


def _snapshot(context: ExpertContext) -> tuple[ExpertEvidenceRef, ...]:
    return tuple(ref for ref in context.evidence_refs if ref.kind is EvidenceKind.SNAPSHOT)


def _evidence(context: ExpertContext, opinion: OpinionFact | None) -> tuple[ExpertEvidenceRef, ...]:
    if (
        opinion is None
        or context.security_code != opinion.security_id
        or context.snapshot_id != opinion.snapshot_id
        or opinion.available_through > context.knowledge_cutoff
    ):
        return ()
    for fact in context.feature_facts:
        if (
            fact.key == (_FEATURE, _VERSION)
            and fact.value == opinion.fingerprint
            and fact.lineage.source_revision == opinion.receipt_sha256
        ):
            return tuple(
                ref
                for ref in context.evidence_refs
                if (ref.kind is EvidenceKind.FEATURE and (ref.evidence_id, ref.version) == fact.key)
            )
    return ()


@dataclass(frozen=True)
class SentimentTailVetoExpert:
    opinion: OpinionFact | None = None
    expert_id: ClassVar[str] = "sentiment.tail-veto"
    expert_version: ClassVar[str] = _VERSION

    def evaluate(self, context: ExpertContext) -> VetoOutput:
        evidence = _evidence(context, self.opinion)
        active = (
            context.position_state == "empty"
            and bool(evidence)
            and self.opinion is not None
            and self.opinion.veto_reason in {"STATUTORY_HARD_HAZARD", "HIDDEN_HARD_HAZARD"}
        )
        reason = (
            self.opinion.veto_reason.lower()
            if active and self.opinion and self.opinion.veto_reason
            else "position_protected"
            if context.position_state != "empty"
            else "no_qualified_hazard"
        )
        return VetoOutput(
            self.expert_id,
            self.expert_version,
            _APPLY if active else _ABSTAIN,
            reason,
            reason,
            evidence or _snapshot(context),
            VetoAuthority.STRATEGY,
            False if active else None,
            RequiredAction.BLOCK_NEW if active else None,
        )


@dataclass(frozen=True)
class EntryBounds:
    """Established applicable constraints and rule strings from the caller."""

    minimum_position: Decimal
    maximum_position: Decimal
    stop_rule: str
    hold_rule: str
    evidence: tuple[ExpertEvidenceRef, ...]

    def usable(self, context: ExpertContext) -> bool:
        return (
            all(
                isinstance(value, Decimal) and value.is_finite()
                for value in (
                    self.minimum_position,
                    self.maximum_position,
                )
            )
            and 0 <= self.minimum_position <= self.maximum_position <= 1
            and bool(self.stop_rule.strip() and self.hold_rule.strip() and self.evidence)
            and set(self.evidence) <= set(context.evidence_refs)
        )

    def is_sub_floor(self, proposed_cap: Decimal) -> bool:
        return proposed_cap < self.minimum_position


@dataclass(frozen=True)
class SectorRegimeConstraintExpert:
    opinion: OpinionFact | None = None
    entry_bounds: EntryBounds | None = None
    proposed_cap: Decimal | None = None
    expert_id: ClassVar[str] = "sentiment.sector-regime"
    expert_version: ClassVar[str] = _VERSION

    def evaluate(self, context: ExpertContext) -> ConstraintOutput:
        evidence = _evidence(context, self.opinion)
        bounds, cap = self.entry_bounds, self.proposed_cap
        reason = "no_qualified_sector_constraint"
        if context.position_state != "empty":
            reason = "position_protected"
        elif self.opinion and evidence and self.opinion.regime_status in SECTOR_ENTRY_RISKS:
            if (
                bounds is None
                or not bounds.usable(context)
                or not isinstance(cap, Decimal)
                or not cap.is_finite()
                or not 0 <= cap <= 1
            ):
                reason = "entry_bounds_unavailable"
            elif bounds.is_sub_floor(cap):
                reason = "is_sub_floor"
            elif cap >= bounds.maximum_position:
                reason = "cap_does_not_tighten"
            else:
                reason = self.opinion.regime_status.lower()
                return ConstraintOutput(
                    self.expert_id,
                    self.expert_version,
                    _APPLY,
                    reason,
                    reason,
                    tuple(sorted(set(evidence + bounds.evidence), key=lambda ref: ref.key)),
                    bounds.minimum_position,
                    cap,
                    bounds.stop_rule,
                    bounds.hold_rule,
                    ConstraintScope.SECURITY,
                )
        return ConstraintOutput(
            self.expert_id,
            self.expert_version,
            _ABSTAIN,
            reason,
            reason,
            evidence or _snapshot(context),
            None,
            None,
            None,
            None,
            None,
        )


@dataclass(frozen=True)
class SentimentCatalystScoringExpert:
    opinion: OpinionFact | None = None
    expert_id: ClassVar[str] = "sentiment.catalyst-scoring"
    expert_version: ClassVar[str] = _VERSION

    def evaluate(self, context: ExpertContext) -> ScoringOutput:
        evidence = _evidence(context, self.opinion)
        strength = self.opinion.catalyst_strength if evidence and self.opinion else None
        if (
            context.position_state != "empty"
            or strength is None
            or not strength.is_finite()
            or not 0 < strength <= 1
        ):
            return ScoringOutput(
                self.expert_id,
                self.expert_version,
                _ABSTAIN,
                "no_confirmed_strong_catalyst",
                "no_confirmed_strong_catalyst",
                evidence or _snapshot(context),
                None,
                None,
            )
        return ScoringOutput(
            self.expert_id,
            self.expert_version,
            _APPLY,
            "genuine_overnight_bid",
            "genuine_overnight_bid",
            evidence,
            strength,
            strength,
        )
