"""E5 use-receipt mechanism cases: reader, append-only registry, as-of chain.

Round e5-use-receipt-dev1-succ6-r1.  Everything here is synthetic fixtures -
no real P11 issuance, no real registration channel.  The matrix follows the
contract acceptance list: correct registration admitted, pre-effective,
exactly-at-effective, c == expires_at refused, revocation before/after
visibility, revocation beating expiry, replacement, the seven binding
dimensions each refusing adjacently, forged adoption, missing registration,
proposed display-only and the no_action zero-order semantics.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.e5_use_receipt import (
    canonical_receipt_bytes,
    parse_use_receipt,
    query_admission,
    receipt_sha256,
    validate_registry_snapshot,
)

TZ = timezone(timedelta(hours=8))
T0 = datetime(2026, 11, 18, 20, 0, 0, tzinfo=TZ)   # issuance baseline
T_EFFECTIVE = datetime(2026, 11, 18, 22, 30, 0, tzinfo=TZ)
T_EXPIRES = datetime(2026, 11, 19, 22, 30, 0, tzinfo=TZ)
T_CUTOFF = datetime(2026, 11, 18, 22, 30, 0, tzinfo=TZ)  # use-phase declared cutoff
T_VISIBLE = datetime(2026, 11, 18, 21, 0, 0, tzinfo=TZ)


def _sha(seed: str) -> str:
    import hashlib
    return "sha256:" + hashlib.sha256(seed.encode()).hexdigest()


def _ref(seed: str, scope: str | None = None) -> dict:
    out = {"ref": f"refs/{seed}.json", "sha256": _sha(seed)}
    if scope is not None:
        out["use_scope"] = scope
    return out


def make_receipt_doc(**over):
    """A fully compliant synthetic adopted receipt for new_entry/formal_daily."""
    doc = {
        "issuance": {
            "schema_version": "quanthus.p11.e5-use-receipt.v1",
            "receipt_id": "P11-E5-NEWENTRY-20261118-v1",
            "issuer_ref": _ref("issuer-p11-owner"),
            "issued_at": T0.isoformat(),
            "adoption_state": "adopted",
            "owner_decision_ref": _ref("owner-decision-1", "formal_daily/new_entry/2026-11-18"),
            "independent_review_ref": _ref("independent-review-1", "formal_daily/new_entry/2026-11-18"),
        },
        "use_action": {
            "purpose_mode": "formal_daily",
            "action": "new_entry",
            "permitted_account_use": "personal_simulation",
            "account_mode": "simulation",
            "account_id": "SYN-P12-A",
            "ledger_namespace": "formal-daily:primary",
            "execution_profile": "close-to-next-open-v1",
            "use_version": "e5-use-v1",
            "window_version": "t1-next-open-v1",
            "order_permission": "delegation",
        },
        "rule_consumer": {
            "manifest_id": "p11-d1b-fixed-rule-20261124-v2",
            "manifest_sha256": _sha("manifest"),
            "release_registry_version": "release-registry.v1",
            "release_registry_sha256": _sha("registry"),
            "code_commit": "a" * 40,
            "code_tree": "b" * 40,
            "machine_policy_digest": _sha("machine-policy"),
            "action_receipts_digest": _sha("action-receipts"),
            "policy_id": "p11-d1b",
            "policy_version": "1.0.0",
            "policy_digest": _sha("policy"),
            "candidate_rule_digest": _sha("candidate-rule"),
            "evidence_grade": "SYNTHETIC_FIXED_RUNNER",
            "consumer_ref": {
                "path": "config/p12-consumer.daily-advice-package.v2.json",
                "pin_sha256": _sha("consumer-pin"),
                "loader_entry": "quanthus.p12_daily.decision_loader.load_decision_set",
                "schema": "p12.decision-set.v2",
                "source_commit": "c" * 40,
                "source_tree": "d" * 40,
            },
        },
        "source_run": {
            "batch_id": "batch-20261118",
            "source_version": "src-v1",
            "intake_receipt_id": "intake-1",
            "source_closure_digest": _sha("source-closure"),
            "source_manifest_ref": _ref("source-manifest"),
            "calendar_price_basis_ref": _ref("calendar-basis"),
            "account_snapshot_ref": _ref("account-snapshot"),
            "market_date": "2026-11-18",
            "next_session": "2026-11-19",
            "decision_cutoff": T_CUTOFF.isoformat(),
            "p11_run_id": "p11-run-1",
            "p12_job_run_id": "p12-job-1",
            "evaluation_binding_digest": _sha("eval-binding"),
            "coverage_receipt_ref": _ref("coverage"),
            "package_receipt_ref": _ref("package"),
            "publish_receipt_ref": _ref("publish"),
            "action_evidence": {
                "event_id": "evt-600000-1",
                "opportunity_id": "OPP-600000-2026-11-18",
                "security_code": "600000",
                "expert_decision_digest": _sha("expert-decision"),
            },
        },
        "validity": {
            "cutoff_profile": "formal-daily-decision-v1",
            "effective_from": T_EFFECTIVE.isoformat(),
            "expires_at": T_EXPIRES.isoformat(),
        },
    }
    for key, value in over.items():
        if "." in key:
            group, field = key.split(".", 1)
            if isinstance(value, dict) and isinstance(doc[group][field], dict):
                doc[group][field].update(value)
            else:
                doc[group][field] = value
        else:
            doc[key] = value
    return doc


def make_environment(**over):
    """The independently read truth matching make_receipt_doc exactly."""
    env = {
        "purpose_mode": "formal_daily",
        "permitted_account_use": "personal_simulation",
        "action": "new_entry",
        "manifest_id": "p11-d1b-fixed-rule-20261124-v2",
        "manifest_sha256": _sha("manifest"),
        "code_commit": "a" * 40,
        "code_tree": "b" * 40,
        "machine_policy_digest": _sha("machine-policy"),
        "action_receipts_digest": _sha("action-receipts"),
        "policy_digest": _sha("policy"),
        "candidate_rule_digest": _sha("candidate-rule"),
        "evidence_grade": "SYNTHETIC_FIXED_RUNNER",
        "batch_id": "batch-20261118",
        "source_version": "src-v1",
        "intake_receipt_id": "intake-1",
        "source_closure_digest": _sha("source-closure"),
        "market_date": "2026-11-18",
        "p11_run_id": "p11-run-1",
        "p12_job_run_id": "p12-job-1",
        "evaluation_binding_digest": _sha("eval-binding"),
        "decision_cutoff": T_CUTOFF.isoformat(),
        "account_id": "SYN-P12-A",
        "account_mode": "simulation",
        "ledger_namespace": "formal-daily:primary",
        "consumer_pin_sha256": _sha("consumer-pin"),
        "consumer_source_commit": "c" * 40,
        "consumer_source_tree": "d" * 40,
    }
    env.update(over)
    return env


def _scope(action="new_entry", purpose="formal_daily", account="SYN-P12-A", run="p11-run-1/p12-job-1"):
    return {"purpose_mode": purpose, "action": action, "account_id": account, "run_scope": run}


def make_register(doc=None, *, sequence=1, visible_at=T_VISIBLE, scope=None, sha=None, receipt_id=None):
    doc = doc if doc is not None else make_receipt_doc()
    raw = canonical_receipt_bytes(doc)
    sha = sha or receipt_sha256(raw)
    receipt_id = receipt_id or doc["issuance"]["receipt_id"]
    return {
        "schema_version": "quanthus.p12.e5-adoption-registry.v1",
        "record_type": "register",
        "sequence": sequence,
        "registry_version": "e5-registry-v1",
        "receipt_id": receipt_id,
        "receipt_sha256": sha,
        "scope": scope or _scope(),
        "issuer_provenance_ref": _ref("issuer-provenance"),
        "registry_source_ref": _ref("registry-source"),
        "visible_at": visible_at.isoformat(),
        "visible_evidence_ref": _ref("visible-evidence"),
    }, raw


def make_revoke(target_register, *, sequence, issued_at, effective_at, visible_at, reason="superseded"):
    return {
        "schema_version": "quanthus.p12.e5-adoption-registry.v1",
        "record_type": "revoke",
        "sequence": sequence,
        "registry_version": "e5-registry-v1",
        "target": {
            "receipt_id": target_register["receipt_id"],
            "receipt_sha256": target_register["receipt_sha256"],
            "scope": dict(target_register["scope"]),
        },
        "revocation_ref": _ref("revocation-1"),
        "issued_at": issued_at.isoformat(),
        "effective_at": effective_at.isoformat(),
        "visible_at": visible_at.isoformat(),
        "reason": reason,
    }


def query(records, byte_map, *, cutoff=T_CUTOFF, env=None, action="new_entry",
          purpose="formal_daily", account="SYN-P12-A"):
    return query_admission(
        registry_records=records,
        receipt_bytes_by_sha=byte_map,
        action=action,
        purpose_mode=purpose,
        account_id=account,
        cutoff=cutoff,
        environment=env if env is not None else make_environment(),
    )



# ---------------------------------------------------------------------------
# reader validation
# ---------------------------------------------------------------------------


def test_reader_compliant_receipt_parses():
    receipt = parse_use_receipt(make_receipt_doc())
    assert receipt.receipt_id == "P11-E5-NEWENTRY-20261118-v1"
    assert receipt.adoption_state == "adopted"
    assert receipt.action == "new_entry"
    assert receipt.effective_from == T_EFFECTIVE
    assert receipt.expires_at == T_EXPIRES


def test_reader_missing_group_refused():
    doc = make_receipt_doc()
    del doc["validity"]
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "field_missing" in str(err.value)


def test_reader_wrong_schema_refused():
    doc = make_receipt_doc()
    doc["issuance"]["schema_version"] = "quanthus.p11.e5-use-receipt.v0"
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "schema_mismatch" in str(err.value)


def test_reader_naive_clock_refused_with_named_error():
    doc = make_receipt_doc()
    doc["validity"]["expires_at"] = "2026-11-19T22:30:00"  # no timezone
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "e5_clock_no_timezone" in str(err.value)


def test_reader_missing_clock_refused_with_named_error():
    doc = make_receipt_doc()
    doc["issuance"]["issued_at"] = None
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "e5_clock_missing" in str(err.value)


def test_reader_illegal_clock_order_refused():
    doc = make_receipt_doc()
    # effective before issuance violates issued_at <= effective_from
    doc["validity"]["effective_from"] = datetime(2026, 11, 18, 19, 0, 0, tzinfo=TZ).isoformat()
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "e5_clock_order_invalid" in str(err.value)


def test_reader_empty_validity_window_refused():
    doc = make_receipt_doc()
    doc["validity"]["expires_at"] = doc["validity"]["effective_from"]
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "e5_clock_order_invalid" in str(err.value)


def test_reader_incoherent_order_permission_refused():
    doc = make_receipt_doc(**{"use_action.order_permission": "none"})
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "permission_incoherent" in str(err.value)


def test_reader_replay_purpose_requires_scenario():
    doc = make_receipt_doc()
    doc["use_action"]["purpose_mode"] = "historical_replay"
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "scenario_id" in str(err.value)


def test_reader_unknown_action_refused():
    doc = make_receipt_doc()
    doc["use_action"]["action"] = "sentiment_buy"
    with pytest.raises(ProductDailyError) as err:
        parse_use_receipt(doc)
    assert "field_invalid" in str(err.value)


# ---------------------------------------------------------------------------
# as-of chain: effectiveness, expiry, revocation
# ---------------------------------------------------------------------------


def _registered(doc=None, **kw):
    register, raw = make_register(doc, **kw)
    return [register], {register["receipt_sha256"]: raw}, register


def test_correct_registration_admitted_with_full_evidence():
    records, byte_map, register = _registered()
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "ADMITTED_FOR_PURPOSE"
    assert outcome.cutoff == T_EFFECTIVE + timedelta(hours=1)
    assert outcome.registry_version == "e5-registry-v1"
    assert outcome.receipt_sha256 == register["receipt_sha256"]
    assert outcome.receipt_id == register["receipt_id"]
    assert outcome.verification == "admitted"
    assert outcome.mismatches == ()
    assert outcome.missing == ()
    assert outcome.order_permission == "delegation"
    as_dict = outcome.to_dict()
    assert as_dict["status"] == "ADMITTED_FOR_PURPOSE"
    assert as_dict["receipt_sha256"] == register["receipt_sha256"]


def test_exactly_at_effective_from_admitted():
    # the window is [effective_from, expires_at): exactly at effective_from is inside
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE)
    assert outcome.status == "ADMITTED_FOR_PURPOSE"


def test_before_effective_from_not_effective():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE - timedelta(minutes=1))
    assert outcome.status == "NOT_EFFECTIVE"
    assert any("effective_from" in item for item in outcome.missing)
    assert outcome.permitted_orders == 0


def test_before_visible_not_effective():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=datetime(2026, 11, 18, 20, 30, 0, tzinfo=TZ))
    assert outcome.status == "NOT_EFFECTIVE"
    assert any("visible_at" in item for item in outcome.missing)


def test_before_issued_not_effective():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=datetime(2026, 11, 18, 19, 0, 0, tzinfo=TZ))
    assert outcome.status == "NOT_EFFECTIVE"
    assert any("issued_at" in item for item in outcome.missing)


def test_cutoff_equal_expires_at_refused():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=T_EXPIRES)
    assert outcome.status == "EXPIRED"
    assert outcome.permitted_orders == 0


def test_cutoff_one_second_before_expiry_admitted():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=T_EXPIRES - timedelta(seconds=1))
    assert outcome.status == "ADMITTED_FOR_PURPOSE"


def test_revocation_before_visible_still_admitted_after_revoked():
    records, byte_map, register = _registered()
    t_rev_issue = datetime(2026, 11, 18, 23, 0, 0, tzinfo=TZ)
    revoke = make_revoke(
        register, sequence=2,
        issued_at=t_rev_issue, effective_at=t_rev_issue,
        visible_at=datetime(2026, 11, 19, 8, 0, 0, tzinfo=TZ),
    )
    records = records + [revoke]
    before = query(records, byte_map, cutoff=datetime(2026, 11, 19, 7, 0, 0, tzinfo=TZ))
    assert before.status == "ADMITTED_FOR_PURPOSE"
    after = query(records, byte_map, cutoff=datetime(2026, 11, 19, 9, 0, 0, tzinfo=TZ))
    assert after.status == "REVOKED"
    assert after.permitted_orders == 0


def test_revocation_beats_expiry_at_same_cutoff():
    records, byte_map, register = _registered()
    t_rev = datetime(2026, 11, 19, 10, 0, 0, tzinfo=TZ)
    revoke = make_revoke(register, sequence=2, issued_at=t_rev, effective_at=t_rev, visible_at=t_rev)
    records = records + [revoke]
    # cutoff is past expiry AND past full revocation visibility: REVOKED wins
    outcome = query(records, byte_map, cutoff=T_EXPIRES + timedelta(hours=2))
    assert outcome.status == "REVOKED"


def test_replacement_revoke_old_register_new():
    old_doc = make_receipt_doc()
    old_records, old_raw = make_register(old_doc, sequence=1)
    revoke = make_revoke(
        old_records, sequence=2,
        issued_at=datetime(2026, 11, 18, 23, 0, 0, tzinfo=TZ),
        effective_at=datetime(2026, 11, 18, 23, 0, 0, tzinfo=TZ),
        visible_at=datetime(2026, 11, 18, 23, 5, 0, tzinfo=TZ),
        reason="replaced by v2",
    )
    new_doc = make_receipt_doc()
    new_doc["issuance"]["receipt_id"] = "P11-E5-NEWENTRY-20261118-v2"
    new_register, new_raw = make_register(new_doc, sequence=3)
    records = [old_records, revoke, new_register]
    byte_map = {old_records["receipt_sha256"]: old_raw, new_register["receipt_sha256"]: new_raw}
    outcome = query(records, byte_map, cutoff=datetime(2026, 11, 19, 9, 0, 0, tzinfo=TZ))
    assert outcome.status == "ADMITTED_FOR_PURPOSE"
    assert outcome.receipt_id == "P11-E5-NEWENTRY-20261118-v2"
    # append-only proof: the old registration and its revocation stay in history
    assert [r["sequence"] for r in records] == [1, 2, 3]
    assert validate_registry_snapshot(records)[0]["receipt_id"] != outcome.receipt_id



# ---------------------------------------------------------------------------
# binding mismatch matrix: the seven contract dimensions
# ---------------------------------------------------------------------------


def _mismatch_case(env_overrides, expected_dimension_key):
    records, byte_map, _ = _registered()
    env = make_environment(**env_overrides)
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1), env=env)
    assert outcome.status == "BINDING_MISMATCH"
    assert any(item.startswith(expected_dimension_key) for item in outcome.mismatches), (
        f"expected a {expected_dimension_key} mismatch, got {outcome.mismatches}"
    )
    return outcome


def test_mismatch_purpose_dimension():
    _mismatch_case({"purpose_mode": "historical_replay"}, "purpose.")


def test_mismatch_action_dimension():
    _mismatch_case({"action": "held"}, "action.")


def test_mismatch_release_dimension():
    _mismatch_case({"code_tree": "e" * 40}, "release.")


def test_mismatch_source_dimension():
    _mismatch_case({"batch_id": "batch-20261119"}, "source.")


def test_mismatch_run_dimension():
    _mismatch_case({"p11_run_id": "p11-run-2"}, "run.")


def test_mismatch_account_dimension():
    _mismatch_case({"account_mode": "formal"}, "account.")


def test_mismatch_consumer_dimension():
    _mismatch_case({"consumer_pin_sha256": _sha("forged-pin")}, "consumer.")


def test_mismatch_lists_exactly_the_divergent_keys():
    outcome = _mismatch_case({"p11_run_id": "p11-run-2", "batch_id": "batch-x"}, "run.p11_run_id")
    assert "run.p11_run_id" in outcome.mismatches
    assert "source.batch_id" in outcome.mismatches
    assert len(outcome.mismatches) == 2


def test_unverifiable_environment_key_fails_closed():
    records, byte_map, _ = _registered()
    env = make_environment()
    del env["evaluation_binding_digest"]
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1), env=env)
    assert outcome.status == "BINDING_MISMATCH"
    assert outcome.mismatches == ()
    assert "run.evaluation_binding_digest" in outcome.missing


# ---------------------------------------------------------------------------
# forgery, registration absence, integrity, adoption state, no_action
# ---------------------------------------------------------------------------


def test_forged_receipt_bytes_refused():
    records, byte_map, register = _registered()
    forged = make_receipt_doc()
    forged["rule_consumer"]["consumer_ref"]["pin_sha256"] = _sha("attacker-pin")
    byte_map[register["receipt_sha256"]] = canonical_receipt_bytes(forged)
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "RECEIPT_EVIDENCE_ERROR"
    assert outcome.verification == "receipt_sha_mismatch"


def test_registered_receipt_bytes_unavailable_refused():
    records, byte_map, register = _registered()
    outcome = query(records, {}, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "RECEIPT_EVIDENCE_ERROR"


def test_no_registration_refuses_even_with_valid_receipt_bytes():
    _, byte_map, register = _registered()
    # receipt bytes exist and are compliant, but no registration record at all
    outcome = query([], byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "NO_REGISTRATION"
    assert outcome.permitted_orders is None or outcome.permitted_orders == 0


def test_no_registration_for_different_action():
    records, byte_map, _ = _registered()
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1), action="reduce")
    assert outcome.status == "NO_REGISTRATION"


def test_registry_integrity_unknown_on_sequence_gap():
    records, byte_map, register = _registered()
    duplicate = copy.deepcopy(register)
    records = records + [duplicate]  # same sequence: append-only proof broken
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "REGISTRY_INTEGRITY_UNKNOWN"


def test_registry_unreadable_non_sequence():
    outcome = query({"not": "a list"}, {}, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "REGISTRY_UNAVAILABLE"


def test_registry_conflict_two_live_registrations():
    doc_a = make_receipt_doc()
    reg_a, raw_a = make_register(doc_a, sequence=1)
    doc_b = make_receipt_doc()
    doc_b["issuance"]["receipt_id"] = "P11-E5-NEWENTRY-20261118-v2"
    reg_b, raw_b = make_register(doc_b, sequence=2)
    records = [reg_a, reg_b]  # same scope, neither revoked: conflict
    byte_map = {reg_a["receipt_sha256"]: raw_a, reg_b["receipt_sha256"]: raw_b}
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "REGISTRY_CONFLICT"


def test_proposed_receipt_display_only_never_executes():
    doc = make_receipt_doc()
    doc["issuance"]["adoption_state"] = "proposed"
    records, byte_map, _ = _registered(doc)
    outcome = query(records, byte_map, cutoff=T_EFFECTIVE + timedelta(hours=1))
    assert outcome.status == "NOT_ADOPTED"
    assert outcome.permitted_orders == 0
    assert "proposed" in outcome.missing[0]


def test_no_action_zero_order_authorization():
    doc = make_receipt_doc()
    doc["issuance"]["receipt_id"] = "P11-E5-NOACTION-20261118-v1"
    doc["use_action"]["action"] = "no_action"
    doc["use_action"]["order_permission"] = "none"
    register, raw = make_register(doc, sequence=1, scope=_scope(action="no_action"))
    env = make_environment(action="no_action")
    outcome = query(
        [register], {register["receipt_sha256"]: raw},
        cutoff=T_EFFECTIVE + timedelta(hours=1), env=env, action="no_action",
    )
    assert outcome.status == "ADMITTED_FOR_PURPOSE"
    assert outcome.order_permission == "none"
    assert outcome.permitted_orders == 0
    assert "zero orders" in outcome.reason


def test_held_holdings_only_authorization():
    doc = make_receipt_doc()
    doc["issuance"]["receipt_id"] = "P11-E5-HELD-20261118-v1"
    doc["use_action"]["action"] = "held"
    doc["use_action"]["order_permission"] = "holdings_only"
    register, raw = make_register(doc, sequence=1, scope=_scope(action="held"))
    env = make_environment(action="held")
    outcome = query(
        [register], {register["receipt_sha256"]: raw},
        cutoff=T_EFFECTIVE + timedelta(hours=1), env=env, action="held",
    )
    assert outcome.status == "ADMITTED_FOR_PURPOSE"
    assert outcome.order_permission == "holdings_only"
    assert outcome.permitted_orders == 0


# ---------------------------------------------------------------------------
# registry-driven admission replaces static wiring (E5-REGISTRY-STATIC-WIRING)
# ---------------------------------------------------------------------------


def test_registry_driven_admission_replaces_static_bindings():
    """Before/after proof for E5-REGISTRY-STATIC-WIRING.

    BEFORE (first-release prep, xfail): the adoption registry was static
    policy wiring (policy.py ACTION_BINDINGS); no loader derived admission
    from the P11 use receipt plus P12 config.

    AFTER (this round): admission for an action is derived from the trusted
    append-only receipt registry and the independently read environment.
    Proof by separation of concerns - the static bindings admit everything
    for this synthetic fixture, yet without a trusted registration the action
    is refused; with a trusted registration it is admitted.  The static
    ACTION_BINDINGS configuration stays in place as the display-only
    dependency state per the contract and is never consulted here.
    """
    from quanthus.platform.adapters.p12_synthetic_fixture import load_synthetic_fixture
    from quanthus.policy import find_project_root

    fixture = load_synthetic_fixture(find_project_root() / "config/p12/synthetic-desktop.v1.json")
    # static surface admits new actions in synthetic mode - yet it decides nothing here
    assert fixture.policy.missing_for_action("synthetic") == ()

    records, byte_map, register = _registered()
    cutoff = T_EFFECTIVE + timedelta(hours=1)
    without_registration = query([], byte_map, cutoff=cutoff)
    assert without_registration.status == "NO_REGISTRATION"
    with_registration = query(records, byte_map, cutoff=cutoff)
    assert with_registration.status == "ADMITTED_FOR_PURPOSE"

