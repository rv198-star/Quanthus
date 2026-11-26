"""S04 regressions for version identity, source order and disclosure clocks."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_dag import clock, cutoff, trigger_input, view

from quanthus.sentiment.contracts import (
    AccountState,
    Disclosure,
    ScanCandidate,
    build_watch_envelope,
)
from quanthus.sentiment.dag import Trigger, run_trigger
from quanthus.sentiment.experts import project_facts


def notice_chain(batch, envelope, key, policy, *, order=None, hard=False):
    at = batch.signal_close + timedelta(hours=2)
    old = Disclosure(
        "same-id",
        key,
        "收到中国证监会立案告知书" if hard else "股东大会通知",
        "" if hard else "召开股东大会。",
        replace(clock(at), revision="old-z", revision_order=order),
    )
    warm = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(old,)),
        policy,
    )
    night = run_trigger(trigger_input(batch, envelope, Trigger.OVERNIGHT), policy, prior=warm)
    return old, night


def revision(old, *, order=None, delta=0, hard=True):
    return replace(
        old,
        title="收到中国证监会立案告知书" if hard else "股东大会通知",
        public_text="" if hard else "召开股东大会。",
        clock=replace(
            old.clock,
            revision="new-a",
            revision_order=order,
            received_at=old.clock.received_at + timedelta(seconds=delta),
        ),
    )


def check_preopen(batch, envelope, policy, night, *rows):
    return run_trigger(
        trigger_input(batch, envelope, Trigger.PREOPEN, disclosures=rows),
        policy,
        prior=night,
        lane=object(),
    )


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_s04_source_order_checks_missed_revision_despite_receipt_tie_or_reordering(
    batch,
    envelope,
    keys,
    policy,
    delta,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=10)
    update = revision(old, order=11, delta=delta)
    result = check_preopen(batch, envelope, policy, night, update)
    current = result.disclosures[0]
    assert result.coverage == "PARTIAL_COVERAGE"
    assert result.issues == ((keys[0].security_id, "PREOPEN_MISSING_FROM_OVERNIGHT"),)
    assert current.status == "STATUTORY_HARD_HAZARD" and current.proposed_entry_veto
    assert current.clock == update.clock and current.evaluated_at == result.cutoff
    assert result.delta_disclosures == (current,)
    assert not result.disclosure_version_conflicts
    assert project_facts(result, envelope)[0].veto_reason == "STATUTORY_HARD_HAZARD"


@pytest.mark.parametrize("hard", [False, True])
@pytest.mark.parametrize("order", [None, 10])
def test_s04_tied_unresolved_versions_preserve_prior_evidence(
    batch,
    envelope,
    keys,
    policy,
    hard,
    order,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=order, hard=hard)
    update = revision(old, order=order, hard=not hard)
    result = check_preopen(batch, envelope, policy, night, update)
    original = night.disclosures[0]
    assert result.disclosures == (original,) and not result.delta_disclosures
    assert original.proposed_entry_veto is hard
    assert result.coverage == "PARTIAL_COVERAGE"
    assert set(result.issues) == {
        (keys[0].security_id, "DISCLOSURE_VERSION_CONFLICT"),
        (keys[0].security_id, "PREOPEN_MISSING_FROM_OVERNIGHT"),
    }
    (conflict,) = result.disclosure_version_conflicts
    assert conflict.checked_at == result.cutoff and conflict.item_id == old.item_id
    assert conflict.security == keys[0]
    assert set(conflict.clocks) == {old.clock, update.clock}
    assert project_facts(result, envelope)[0].veto_reason == (
        "STATUTORY_HARD_HAZARD" if hard else None
    )


@pytest.mark.parametrize("offset", [0, 5, 14 * 3600])
def test_same_version_redelivery_is_idempotent(batch, envelope, keys, policy, offset):
    old, night = notice_chain(batch, envelope, keys[0], policy)
    repeated = replace(
        old,
        clock=replace(
            old.clock,
            received_at=old.clock.received_at + timedelta(seconds=offset),
        ),
    )
    result = check_preopen(batch, envelope, policy, night, repeated)
    assert result.disclosures == night.disclosures and not result.delta_disclosures
    assert (result.coverage, result.issues) == ("COMPLETE", ())


def test_later_legacy_revision_is_checked_under_existing_clock_contract(
    batch,
    envelope,
    keys,
    policy,
):
    old, night = notice_chain(batch, envelope, keys[0], policy)
    result = check_preopen(batch, envelope, policy, night, revision(old, delta=1))
    assert result.disclosures[0].proposed_entry_veto
    assert result.issues == ((keys[0].security_id, "PREOPEN_MISSING_FROM_OVERNIGHT"),)
    assert not result.disclosure_version_conflicts


def test_preopen_declaration_obeys_publication_and_receipt_cutoff(batch, envelope, keys, policy):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=10)
    update = revision(old, order=11)
    late = cutoff(batch, Trigger.PREOPEN) + timedelta(seconds=1)
    for released in (old.clock.published_at, late):
        outside = replace(
            update, clock=replace(update.clock, published_at=released, received_at=late)
        )
        result = check_preopen(batch, envelope, policy, night, outside)
        assert result.disclosures == night.disclosures and not result.issues


@pytest.mark.parametrize("position", ["held", "pending_buy", "pending_sell", "unresolved_unknown"])
def test_tied_ordered_hard_revision_remains_advisory_for_nonempty_positions(
    batch,
    keys,
    bridges,
    policy,
    position,
):
    env = build_watch_envelope(
        batch,
        (ScanCandidate(keys[0], "scan"),),
        (AccountState(keys[0], position),),
        bridges,
    )
    old, night = notice_chain(batch, env, keys[0], policy, order=10)
    result = check_preopen(batch, env, policy, night, revision(old, order=11))
    current = result.disclosures[0]
    assert current.status == "STATUTORY_HARD_HAZARD" and current.alert
    assert not current.proposed_entry_veto
    assert view(result, env)["event_cards"][0]["label"] == "资讯提醒"


def test_two_unordered_candidates_in_one_slice_stay_conflicted(batch, envelope, keys, policy):
    old, night = notice_chain(batch, envelope, keys[0], policy)
    first = revision(old, delta=1)
    second = replace(first, clock=replace(first.clock, revision="other-c"), title="股东大会通知")
    for rows in ((first, second), (second, first)):
        result = check_preopen(batch, envelope, policy, night, *rows)
        assert result.disclosures == night.disclosures
        assert set(result.disclosure_version_conflicts[0].clocks) == {
            old.clock,
            first.clock,
            second.clock,
        }
        assert (keys[0].security_id, "DISCLOSURE_VERSION_CONFLICT") in result.issues


def test_explicit_source_order_rejects_older_version_received_later(batch, envelope, keys, policy):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=10)
    result = check_preopen(batch, envelope, policy, night, revision(old, order=9, delta=5))
    assert result.disclosures == night.disclosures
    assert not result.issues and not result.disclosure_version_conflicts


@pytest.mark.parametrize("prior_order", [None, 10])
@pytest.mark.parametrize("reverse", [False, True])
def test_v06_qualified_same_version_order_enrichment_checks_new_revision(
    batch,
    envelope,
    keys,
    policy,
    prior_order,
    reverse,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=prior_order)
    updated_old = replace(old, clock=replace(old.clock, revision_order=10))
    new = revision(old, order=11)
    rows = (new, updated_old) if reverse else (updated_old, new)
    pre = check_preopen(batch, envelope, policy, night, *rows)

    (finding,) = pre.disclosures
    assert finding.status == "STATUTORY_HARD_HAZARD" and finding.clock == new.clock
    assert finding.evaluated_at == pre.cutoff
    assert finding.proposed_entry_veto and pre.delta_disclosures == (finding,)
    assert pre.issues == ((keys[0].security_id, "PREOPEN_MISSING_FROM_OVERNIGHT"),)
    assert pre.coverage == "PARTIAL_COVERAGE"
    assert not pre.disclosure_version_conflicts
    if prior_order is None:
        (evidence,) = pre.disclosure_order_evidence
        assert evidence.security == keys[0] and evidence.item_id == old.item_id
        assert evidence.observed_clock == old.clock and evidence.order_clock == updated_old.clock
        assert evidence.checked_at == pre.cutoff and evidence.order_clock.check(pre.cutoff) is None
    else:
        assert not pre.disclosure_order_evidence
    assert night.disclosures[0].clock == old.clock
    assert view(pre, envelope)["event_cards"][0]["label"] == "观望提示"


@pytest.mark.parametrize("prior_order", [None, 10])
def test_v06_order_enrichment_alone_is_idempotent(batch, envelope, keys, policy, prior_order):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=prior_order, hard=True)
    updated_old = replace(
        old,
        clock=replace(
            old.clock,
            revision_order=10,
            received_at=old.clock.received_at + timedelta(seconds=1),
        ),
    )
    pre = check_preopen(batch, envelope, policy, night, updated_old)
    assert pre.disclosures == night.disclosures
    assert not pre.issues and not pre.delta_disclosures and not pre.disclosure_order_evidence
    assert pre.coverage == "COMPLETE"


@pytest.mark.parametrize("bad_proof", ["absent", "after_cutoff", "invalid", "other_source"])
def test_v06_unqualified_enrichment_reports_conflict_and_keeps_existing_hazard(
    batch,
    envelope,
    keys,
    policy,
    bad_proof,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, hard=True)
    update = revision(old, order=11, hard=False)
    proof = replace(old.clock, revision_order=10)
    if bad_proof == "after_cutoff":
        proof = replace(proof, received_at=cutoff(batch, Trigger.PREOPEN) + timedelta(seconds=1))
    elif bad_proof == "invalid":
        proof = replace(proof, revision_order=-1)
    elif bad_proof == "other_source":
        proof = replace(proof, source_id="other-source")
    rows = (update,) if bad_proof == "absent" else (replace(old, clock=proof), update)
    pre = check_preopen(batch, envelope, policy, night, *rows)
    (hazard,) = (finding for finding in pre.disclosures if finding.clock.source_id == "exchange")
    assert hazard == night.disclosures[0] and hazard.proposed_entry_veto
    assert not pre.disclosure_order_evidence
    assert pre.coverage == "PARTIAL_COVERAGE"
    assert (keys[0].security_id, "DISCLOSURE_VERSION_CONFLICT") in pre.issues
    assert set(pre.disclosure_version_conflicts[0].clocks) == {old.clock, update.clock}


@pytest.mark.parametrize("prior_order", [None, 10])
@pytest.mark.parametrize("reverse", [False, True])
def test_v06_conflicting_order_enrichment_blocks_selection_in_both_permutations(
    batch,
    envelope,
    keys,
    policy,
    prior_order,
    reverse,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, order=prior_order, hard=True)
    order_ten = replace(old, clock=replace(old.clock, revision_order=10))
    order_twelve = replace(old, clock=replace(old.clock, revision_order=12))
    update = revision(old, order=11, hard=False)
    rows = (order_ten, update, order_twelve)
    pre = check_preopen(batch, envelope, policy, night, *(rows[::-1] if reverse else rows))
    assert pre.disclosures == night.disclosures and pre.disclosures[0].proposed_entry_veto
    assert not pre.delta_disclosures and not pre.disclosure_order_evidence
    assert pre.coverage == "PARTIAL_COVERAGE"
    assert (keys[0].security_id, "DISCLOSURE_VERSION_CONFLICT") in pre.issues
    assert {old.clock, order_ten.clock, order_twelve.clock} <= set(
        pre.disclosure_version_conflicts[0].clocks
    )


def test_v06_order_enrichment_does_not_reclock_retained_hazard(
    batch,
    envelope,
    keys,
    policy,
):
    old, night = notice_chain(batch, envelope, keys[0], policy, hard=True)
    source_clock = replace(
        old.clock,
        revision_order=10,
        received_at=cutoff(batch, Trigger.PREOPEN),
    )
    update = revision(old, order=11, hard=False)
    pre = check_preopen(batch, envelope, policy, night, replace(old, clock=source_clock), update)
    (carry,) = pre.disclosures
    assert carry.pending_review is not None and carry.pending_review.clock == update.clock
    assert replace(carry, pending_review=None) == night.disclosures[0]
    (evidence,) = pre.disclosure_order_evidence
    assert evidence.checked_at == source_clock.received_at == pre.cutoff
    assert evidence.order_clock == source_clock


@pytest.mark.parametrize("resend_proof", [False, True])
def test_r5_preopen_uses_overnight_order_for_late_older_revision(
    batch,
    envelope,
    keys,
    policy,
    resend_proof,
):
    active, original = notice_chain(batch, envelope, keys[0], policy, hard=True)
    (prior_finding,) = original.disclosures
    before_night = original.cutoff - timedelta(minutes=2)
    proof = replace(
        active,
        clock=replace(
            active.clock,
            received_at=before_night - timedelta(minutes=3),
            revision_order=10,
        ),
    )
    stale = revision(active, order=9)
    stale = replace(stale, clock=replace(stale.clock, received_at=before_night))

    # Replay 06:30 from its warmup receipt to establish the source fact on that cut.
    warm = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(active,)),
        policy,
    )
    night = run_trigger(
        trigger_input(batch, envelope, Trigger.OVERNIGHT, disclosures=(stale, proof)),
        policy,
        prior=warm,
    )
    assert night.disclosures == (prior_finding,)
    (evidence,) = night.disclosure_order_evidence
    assert evidence.observed_clock == active.clock and evidence.order_clock == proof.clock
    assert evidence.checked_at == night.cutoff

    rows = (stale, proof) if resend_proof else (stale,)
    pre = check_preopen(batch, envelope, policy, night, *rows)
    assert pre.parent_digest == night.sha256
    assert pre.disclosures == night.disclosures and not pre.delta_disclosures
    assert pre.disclosure_order_evidence == (evidence,)
    assert pre.coverage == "COMPLETE" and not pre.issues
    assert project_facts(pre, envelope)[0].veto_reason == "STATUTORY_HARD_HAZARD"


@pytest.mark.parametrize("bad_proof", ["checked_after_parent", "seen_after_parent", "other_item"])
def test_r5_overnight_evidence_must_be_eligible_on_its_own_cut(
    batch,
    envelope,
    keys,
    policy,
    bad_proof,
):
    from quanthus.sentiment.dag import DisclosureOrderEvidence

    active, night = notice_chain(batch, envelope, keys[0], policy, hard=True)
    observed = active.clock
    future = night.cutoff + timedelta(seconds=1)
    proof_clock = replace(observed, revision_order=10)
    checked_at = night.cutoff
    item_id = active.item_id
    if bad_proof == "checked_after_parent":
        checked_at = future
    elif bad_proof == "seen_after_parent":
        proof_clock = replace(proof_clock, received_at=future)
    elif bad_proof == "other_item":
        item_id = "another-disclosure"
    night = replace(
        night,
        disclosure_order_evidence=(
            DisclosureOrderEvidence(keys[0], item_id, checked_at, observed, proof_clock),
        ),
    )
    new = revision(active, order=11, hard=False)
    pre = check_preopen(batch, envelope, policy, night, new)
    assert pre.disclosures == night.disclosures and pre.disclosures[0].proposed_entry_veto
    assert pre.coverage == "PARTIAL_COVERAGE"
    assert not pre.disclosure_order_evidence
    assert (keys[0].security_id, "DISCLOSURE_VERSION_CONFLICT") in pre.issues


@pytest.mark.parametrize("resend_order", [None, 10, 12])
def test_r5_effective_resend_preserves_newer_review_for_held_and_pending_sell(
    batch,
    keys,
    bridges,
    policy,
    resend_order,
):
    key = keys[0]
    envelope = build_watch_envelope(
        batch,
        (),
        (AccountState(key, "held"), AccountState(key, "pending_sell")),
        bridges,
    )
    active, _ = notice_chain(batch, envelope, key, policy, order=10, hard=True)
    warm = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(active,)),
        policy,
    )
    pending = revision(active, order=11, delta=10, hard=False)
    night = run_trigger(
        trigger_input(batch, envelope, Trigger.OVERNIGHT, disclosures=(pending,)),
        policy,
        prior=warm,
    )
    (prior,) = night.disclosures
    assert prior.pending_review.clock == pending.clock
    assert prior.evaluated_at == warm.cutoff
    resend = replace(
        active,
        clock=replace(
            active.clock,
            revision_order=resend_order,
            received_at=cutoff(batch, Trigger.PREOPEN) - timedelta(minutes=1),
        ),
    )
    result = check_preopen(batch, envelope, policy, night, resend)
    assert result.disclosures == (prior,) and not result.delta_disclosures
    assert prior.position_states == ("held", "pending_sell") and not prior.proposed_entry_veto
    assert project_facts(result, envelope)[0].veto_reason is None
    assert result.coverage == "PARTIAL_COVERAGE"
    if resend_order == 12:
        assert result.issues == ((key.security_id, "DISCLOSURE_VERSION_CONFLICT"),)
        assert {active.clock, pending.clock, resend.clock} <= set(
            result.disclosure_version_conflicts[0].clocks
        )
    else:
        assert not result.issues and not result.disclosure_version_conflicts


def test_r5_qualified_new_revision_replaces_effective_and_pending_pair(
    batch,
    envelope,
    keys,
    policy,
):
    active, _ = notice_chain(batch, envelope, keys[0], policy, order=10, hard=True)
    warm = run_trigger(
        trigger_input(batch, envelope, Trigger.WARMUP, disclosures=(active,)),
        policy,
    )
    pending = revision(active, order=11, delta=1, hard=False)
    night = run_trigger(
        trigger_input(batch, envelope, Trigger.OVERNIGHT, disclosures=(pending,)),
        policy,
        prior=warm,
    )
    assert night.disclosures[0].pending_review.clock == pending.clock
    newer = replace(
        revision(active, order=12),
        clock=replace(
            active.clock,
            revision="third",
            revision_order=12,
            received_at=cutoff(batch, Trigger.PREOPEN),
        ),
    )
    resend = replace(active, clock=replace(active.clock, revision_order=None))
    pre = check_preopen(batch, envelope, policy, night, resend, newer)
    (effective,) = pre.disclosures
    assert effective.clock == newer.clock and effective.evaluated_at == pre.cutoff
    assert effective.pending_review is None and effective.proposed_entry_veto
    assert pre.delta_disclosures == (effective,)
