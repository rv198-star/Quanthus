from dataclasses import replace
from decimal import Decimal

import pytest

from quanthus.aggregator import (
    AggregationError,
    ScoreActionPolicy,
    aggregate_governance,
    aggregate_score_and_map_action,
)
from quanthus.expert_protocols import (
    ConstraintOutput,
    ConstraintScope,
    EvidenceKind,
    ExpertApplicability,
    ExpertContext,
    ExpertEvidenceRef,
    ExpertProtocolError,
    RequiredAction,
    ScoringOutput,
    VetoAuthority,
    VetoOutput,
    run_constraint_expert,
    run_scoring_expert,
    run_veto_expert,
)
from quanthus.feature_registry import FeatureCutoffRule, FeatureLineage, FeatureSourceEvidence
from quanthus.label_registry import FeatureFact
from quanthus.sentiment.experts import (
    EntryBounds,
    OpinionFact,
    SectorRegimeConstraintExpert,
    SentimentCatalystScoringExpert,
    SentimentTailVetoExpert,
)

APPLY = ExpertApplicability.APPLICABLE
ABSTAIN = ExpertApplicability.ABSTAINED


def context_for(batch, opinion, position_state="empty"):
    feature_id = "sentiment.admitted_receipt"
    lineage = FeatureLineage(
        feature_id,
        "1.0.0",
        "sha256:" + "d" * 64,
        batch.snapshot_id,
        batch.trade_date,
        batch.knowledge_cutoff,
        opinion.receipt_sha256,
        "universe.v1",
        (
            FeatureSourceEvidence(
                "sentiment", "receipt", "v1", "manifest", opinion.available_through
            ),
        ),
        1,
        None,
        FeatureCutoffRule.SNAPSHOT_OR_EARLIER,
    )
    fact = FeatureFact(opinion.security_id, feature_id, "1.0.0", lineage, opinion.fingerprint)
    return ExpertContext(
        opinion.security_id,
        batch.snapshot_id,
        batch.knowledge_cutoff,
        position_state,
        (fact,),
        (),
    )


@pytest.fixture
def opinion(batch, keys):
    return OpinionFact(
        keys[0].security_id,
        batch.snapshot_id,
        batch.knowledge_cutoff,
        "sha256:" + "a" * 64,
        "STATUTORY_HARD_HAZARD",
        "GAP_AND_FADE_TRAP",
        None,
    )


def system_allowed(context):
    return VetoOutput(
        "system.base",
        "1.0.0",
        APPLY,
        "applicable",
        "policy_allow",
        context.evidence_refs,
        VetoAuthority.SYSTEM,
        True,
        RequiredAction.NONE,
    )


@pytest.mark.parametrize("state", ["held", "pending_buy", "pending_sell", "unresolved_unknown"])
def test_veto_protects_all_nonempty_states(batch, opinion, state):
    expert = SentimentTailVetoExpert(opinion)
    active = run_veto_expert(expert, context_for(batch, opinion))
    assert active.required_action is RequiredAction.BLOCK_NEW and active.allow is False
    ctx = context_for(batch, opinion, state)
    protected = run_veto_expert(expert, ctx)
    assert protected.applicability is ABSTAIN
    assert protected.allow is None and protected.required_action is None
    stale = replace(opinion, receipt_sha256="sha256:" + "b" * 64)
    assert (
        run_veto_expert(SentimentTailVetoExpert(stale), context_for(batch, opinion)).applicability
        is ABSTAIN
    )


def test_score_does_not_change_denominator_and_exact_codes(batch, opinion):
    ctx = context_for(batch, opinion)
    sentiment = run_scoring_expert(SentimentCatalystScoringExpert(opinion), ctx)
    trend = ScoringOutput(
        "trend.base",
        "1.0.0",
        APPLY,
        "applicable",
        "trend_up",
        ctx.evidence_refs,
        Decimal(".6"),
        Decimal(".8"),
    )
    guard = system_allowed(ctx)
    baseline_bounds = ConstraintOutput(
        "existing.base",
        "1.0.0",
        APPLY,
        "applicable",
        "bounds",
        ctx.evidence_refs,
        Decimal(".1"),
        Decimal(".3"),
        "existing_stop",
        "existing_hold",
        ConstraintScope.SECURITY,
    )
    governance = aggregate_governance(ctx, (guard,), (baseline_bounds,))
    policy = ScoreActionPolicy("test.v1", Decimal(".3"))
    baseline = aggregate_score_and_map_action(ctx, governance, (trend,), policy)
    with_sentiment = aggregate_score_and_map_action(ctx, governance, (trend, sentiment), policy)
    assert sentiment.signal is sentiment.confidence is None
    assert baseline.aggregate_score == with_sentiment.aggregate_score == Decimal(".48")
    with pytest.raises(AggregationError) as failure:
        aggregate_score_and_map_action(ctx, governance, (sentiment,), policy)
    assert failure.value.reason_code == "no_applicable_scores"
    with pytest.raises(AggregationError) as failure:
        aggregate_governance(ctx, (guard, guard), ())
    assert failure.value.reason_code == "duplicate_expert_output"

    foreign = ExpertEvidenceRef(EvidenceKind.SNAPSHOT, "foreign", "v1", "sha256:" + "f" * 64)
    forged = replace(guard, evidence=(foreign,))

    class BadVeto:
        expert_id = guard.expert_id
        expert_version = guard.expert_version

        def evaluate(self, _context):
            return forged

    with pytest.raises(ExpertProtocolError) as failure:
        run_veto_expert(BadVeto(), ctx)
    assert failure.value.reason_code == "unknown_expert_evidence"
    with pytest.raises(AggregationError) as failure:
        aggregate_governance(ctx, (forged,), ())
    assert failure.value.reason_code == "context_evidence_mismatch"

    strong = replace(opinion, catalyst_strength=Decimal(".91"), regime_status=None)
    with_bid = run_scoring_expert(
        SentimentCatalystScoringExpert(strong), context_for(batch, strong)
    )
    assert with_bid.applicability is APPLY and with_bid.signal == Decimal(".91")


def test_constraint_below_floor_abstains_and_public_conflict_is_explicit(batch, opinion):
    ctx = context_for(batch, opinion)
    declared = EntryBounds(
        Decimal(".1"), Decimal(".3"), "existing_stop", "existing_hold", ctx.evidence_refs
    )
    subfloor = SectorRegimeConstraintExpert(opinion, declared, Decimal(".09"))
    rejected = run_constraint_expert(subfloor, ctx)
    assert rejected.reason_code == "is_sub_floor" and rejected.applicability is ABSTAIN
    base = ConstraintOutput(
        "existing.base",
        "1.0.0",
        APPLY,
        "applicable",
        "bounds",
        ctx.evidence_refs,
        declared.minimum_position,
        declared.maximum_position,
        declared.stop_rule,
        declared.hold_rule,
        ConstraintScope.SECURITY,
    )
    guard = (system_allowed(ctx),)
    assert aggregate_governance(
        ctx, guard, (base, rejected)
    ).merged_constraints.maximum_position == Decimal(".3")
    equal_floor = run_constraint_expert(replace(subfloor, proposed_cap=Decimal(".1")), ctx)
    assert aggregate_governance(
        ctx, guard, (base, equal_floor)
    ).merged_constraints.maximum_position == Decimal(".1")
    conflict = replace(
        base,
        expert_id="invalid.other",
        minimum_position=Decimal(0),
        maximum_position=Decimal(".09"),
    )
    with pytest.raises(AggregationError) as failure:
        aggregate_governance(ctx, guard, (base, conflict))
    assert failure.value.reason_code == "constraint_conflict"
