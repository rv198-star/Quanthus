"""Evidence-grade wiring acceptance probes (round evidence-grade-wiring-dev1-succ6-r1).

Controlled verification drives the SAME verification logic with synthetic
evidence fixtures - the synthetic/real boundary is carried by the evidence
content itself (upstream_data_purpose, batch provenance), never by a mode
switch.  Rejection matrix per ruling 43755a96 evidence section: same-day
other-batch, late/missing consumption clocks, zero evaluation, mis-binding,
forged grade, stale registry, synthetic/replay entry.
"""

from __future__ import annotations

import copy
import json
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.product_daily.recommendation.contracts import (
    DailyFactsView,
    MemberEvidence,
)
from quanthus.product_daily.recommendation.producer import AccountFactsView
from quanthus.product_daily.recommendation.formal_grade import (
    FORMAL_DAILY_GRADE,
    GRADE_EVIDENCE_SCHEMA,
    SYNTHETIC_GRADE,
    build_grade_evidence,
    decide_grade,
    validate_evidence_object,
    verify_formal_grade_evidence,
)
from quanthus.product_daily.contracts import ProductDailyError

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 20)
CUTOFF = datetime(2026, 11, 20, 22, 30, tzinfo=TZ)


class _Receipt:
    def __init__(self, *, count=3, run_id="run-1", closure="sha256:abc", started=None, completed=None):
        self.evaluated_count = count
        self.run_id = run_id
        self.source_closure_digest = closure
        self.evaluation_started_at = started or datetime(2026, 11, 20, 16, 31, tzinfo=TZ)
        self.completed_at = completed or datetime(2026, 11, 20, 16, 40, tzinfo=TZ)


def _facts():
    members = (
        MemberEvidence(
            member_id="dwd_security_bar",
            version="v1",
            digest="sha256:" + "1" * 64,
            available_at=datetime(2026, 11, 20, 16, 0, tzinfo=TZ),
            required=True,
        ),
        MemberEvidence(
            member_id="dwd_trading_calendar",
            version="v1",
            digest="sha256:" + "2" * 64,
            available_at=datetime(2026, 11, 20, 16, 1, tzinfo=TZ),
            required=True,
        ),
    )
    return DailyFactsView(
        batch_id="pkg-20261120",
        market_date=MD,
        next_session=date(2026, 11, 21),
        source_id="p10-daily-core-base24",
        source_version="daily-core-v1",
        calendar_version="forward-calendar-v1",
        price_basis="none",
        members=members,
        required_member_ids=("dwd_security_bar", "dwd_trading_calendar"),
        intake_receipt_id="p12-h1-intake:test",
        intake_received_at=datetime(2026, 11, 20, 16, 30, tzinfo=TZ),
        intake_first_read_at=datetime(2026, 11, 20, 16, 30, 1, tzinfo=TZ),
        intake_verified_at=datetime(2026, 11, 20, 16, 30, 5, tzinfo=TZ),
    )


class _Policy:
    decision_cutoff = CUTOFF


def _account():
    return AccountFactsView(
        account_id="SYN-PAPER-A",
        as_of=CUTOFF,
        cash_available=None,
        active_or_reserved_security_codes=(),
        active_industry_counts=(),
        new_buckets_today=0,
        pending_commitment_total=None,
    )


def _evidence(facts, account):
    return build_grade_evidence(
        facts=facts, account=account, ledger_namespace="local-paper:v1", run_id="run-1"
    )


# --- positive: fully consistent evidence verifies ----------------------------------------------


def test_positive_full_evidence_qualifies():
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == FORMAL_DAILY_GRADE
    assert record["outcome"] == "qualified_formal"
    assert all(f["verified"] for f in record["facets"])
    assert {f["facet"] for f in record["facets"]} == {
        "upstream_data_purpose",
        "batch_provenance",
        "member_identity",
        "consumption_clocks",
        "evaluation_scope",
        "account_run_linkage",
    }


def test_zero_commission_evaluation_still_qualifies():
    """The ruling positive: a qualified evaluation with zero commissionable
    actions (empty package) still earns the grade - evaluated_count is the
    scope denominator, never the order count."""
    facts = _facts()
    account = _account()
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=_evidence(facts, account),
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(count=3),  # evaluated 3, qualified orders 0
        account=account,
    )
    assert grade == FORMAL_DAILY_GRADE


# --- rejection matrix ----------------------------------------------------------------------------


def test_reject_same_day_other_batch():
    """Same-day different-batch evidence: batch_id mismatches the facts even
    though every other field is plausible."""
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["batch_id"] = "pkg-20261120-other-batch"
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    assert record["outcome"] == "refused_facets"
    facet = next(f for f in record["facets"] if f["facet"] == "batch_provenance")
    assert facet["verified"] is False


def test_reject_late_visibility_member():
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["members"][0]["available_at"] = datetime(2026, 11, 20, 23, 0, tzinfo=TZ).isoformat()
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "consumption_clocks")
    assert facet["verified"] is False
    assert "dwd_security_bar" in facet.get("late_visible_members", [])


def test_reject_missing_consumption_clock():
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["intake_clocks"]["verified_at"] = None
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "consumption_clocks")
    assert facet["verified"] is False


def test_reject_zero_evaluation_scope():
    facts = _facts()
    account = _account()
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=_evidence(facts, account),
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(count=0),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "evaluation_scope")
    assert facet["verified"] is False


def test_reject_mis_binding_account_and_run():
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["account_id"] = "OTHER-ACCOUNT"
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "account_run_linkage")
    assert facet["verified"] is False

    evidence2 = _evidence(facts, account)
    evidence2["p11_run_id"] = "run-other"
    grade2, record2 = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence2,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(run_id="run-1"),
        account=account,
    )
    assert grade2 == SYNTHETIC_GRADE


def test_reject_forged_evidence_closure_claim():
    """Forged grade evidence: a foreign closure digest claim mismatches the
    receipt own minted digest."""
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["source_closure_digest"] = "sha256:" + "f" * 64
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(closure="sha256:abc"),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "evaluation_scope")
    assert facet["verified"] is False
    assert facet["claim_matches_receipt"] is False


def test_reject_replay_entry_regardless_of_evidence():
    facts = _facts()
    account = _account()
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=_evidence(facts, account),
        replay_entry=True,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    assert record["outcome"] == "withheld_replay_entry"


def test_reject_replay_purpose_content():
    """Evidence content carrying a non-production purpose never qualifies -
    the synthetic/real boundary lives in the evidence, not a mode switch."""
    facts = _facts()
    account = _account()
    evidence = _evidence(facts, account)
    evidence["upstream_data_purpose"] = "historical_replay"
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=evidence,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=account,
    )
    assert grade == SYNTHETIC_GRADE
    facet = next(f for f in record["facets"] if f["facet"] == "upstream_data_purpose")
    assert facet["verified"] is False


def test_no_evidence_never_upgrades():
    facts = _facts()
    grade, record = decide_grade(
        evidence_mode="formal_runner",
        grade_evidence=None,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=_account(),
    )
    assert grade == SYNTHETIC_GRADE
    assert record["outcome"] == "withheld_no_evidence"


def test_structural_fixture_keeps_original_grade():
    facts = _facts()
    grade, record = decide_grade(
        evidence_mode="structural_fixture",
        grade_evidence=None,
        replay_entry=False,
        facts=facts,
        policy=_Policy(),
        evaluation_receipt=_Receipt(),
        account=_account(),
    )
    assert grade == "TEST_ONLY_STRUCTURAL"
    assert record["outcome"] == "structural_fixture_grade"


def test_malformed_evidence_blocks_as_untrusted():
    with pytest.raises(ProductDailyError, match="formal_grade_evidence_untrusted"):
        validate_evidence_object({"schema_version": "wrong"})
    with pytest.raises(ProductDailyError, match="formal_grade_evidence_untrusted"):
        validate_evidence_object({"schema_version": GRADE_EVIDENCE_SCHEMA})


# --- registry: stale vs amended ------------------------------------------------------------------


def test_stale_registry_rejects_formal_package(tmp_path):
    """Negative control: the pre-append registry (no FORMAL grade entry)
    rejects a package carrying the formal grade at select_package_release."""
    import types

    from quanthus.product_daily.recommendation.release_contract import (
        select_package_release,
    )

    root = tmp_path / "root"
    registry_dir = root / "config/research/r11/d1b-20261124"
    registry_dir.mkdir(parents=True)
    stale = {
        "schema_version": "quanthus.p11.release-registry.v1",
        "releases": [
            {
                "manifest_id": "m1",
                "manifest_path": "config/research/r11/d1b-20261124/release-manifest.v2.json",
                "policy_id": "p11-d1b",
                "policy_version": "1.0.0",
                "evidence_grades": ["SYNTHETIC_FIXED_RUNNER", "TEST_ONLY_STRUCTURAL"],
            }
        ],
    }
    (registry_dir / "release-registry.v1.json").write_text(json.dumps(stale))
    # registry structural validation requires the registered manifest path to
    # exist in the root - the grade gate is what this probe isolates, so the
    # manifest stub only satisfies the path presence pre-check
    (registry_dir / "release-manifest.v2.json").write_text(json.dumps({"stub": True}))

    audit = types.SimpleNamespace(
        policy_id="p11-d1b", policy_version="1.0.0", evidence_grade=FORMAL_DAILY_GRADE
    )
    item = types.SimpleNamespace(audit=audit)
    package = types.SimpleNamespace(decision_sets=[item])
    with pytest.raises(ProductDailyError, match="evidence grade differs"):
        select_package_release(package, root)


def test_amended_registry_in_repo_admits_formal_grade_entry():
    """The live registry carries the append-only amendment: original two
    grades preserved, formal grade appended, G1 untouched."""
    from quanthus.policy import find_project_root

    doc = json.loads(
        (find_project_root() / "config/research/r11/d1b-20261124/release-registry.v1.json").read_text()
    )
    entries = {r["manifest_id"]: r["evidence_grades"] for r in doc["releases"]}
    assert entries["p11-d1b-fixed-rule-20261124-v2"] == [
        "SYNTHETIC_FIXED_RUNNER",
        "TEST_ONLY_STRUCTURAL",
        "FORMAL_DAILY_SAME_BATCH_V1",
    ]
    assert entries["p11-g1-structural-v1-compat"] == ["TEST_ONLY_STRUCTURAL"]


# --- E5 input face: package original independent readback ---------------------------------------


def _write_package_original(tmp_path: Path, grade: str) -> tuple[Path, str]:
    import hashlib

    document = {
        "schema_version": "p12.daily-package.v1",
        "decision_sets": [
            {
                "decision_set_schema": "p12.decision-set.v2",
                "audit": {"evidence_grade": grade, "producer_version": "x"},
            }
        ],
    }
    target = tmp_path / "package-original.json"
    target.write_text(json.dumps(document), encoding="utf-8")
    return target, hashlib.sha256(target.read_bytes()).hexdigest()


def _minimal_config(tmp_path: Path, original_ref) -> dict:
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps([]))
    receipts = tmp_path / "receipts"
    receipts.mkdir(exist_ok=True)
    config = {
        "schema_version": "quanthus.p12.e5-admission-config.v1",
        "registry_snapshot_path": str(registry),
        "receipt_bytes_dir": str(receipts),
        "batch_provenance": {},
        "account": {"account_id": "SYN-PAPER-A", "account_mode": "simulation", "ledger_namespace": "local-paper:v1"},
        "manifest_id": "p11-d1b-fixed-rule-20261124-v2",
        "package_original_ref": original_ref,
    }
    return config


def test_e5_environment_grade_from_package_original_readback(tmp_path):
    """S5 wiring: the environment grade comes from the sha-pinned package
    original bytes, sourced as package_original_readback - never from the
    consumer wire and never defaulted from the declared slot."""
    from quanthus.p12_paper.e5_admission_assembly import read_admission_inputs

    target, sha = _write_package_original(tmp_path, FORMAL_DAILY_GRADE)
    config = _minimal_config(tmp_path, {"path": str(target), "sha256": "sha256:" + sha})
    inputs = read_admission_inputs(config)
    assert inputs["package_original_grade"]["grade"] == FORMAL_DAILY_GRADE
    assert inputs["package_original_grade"]["sha256"] == "sha256:" + sha


def test_e5_original_ref_sha_mismatch_fails_untrusted(tmp_path):
    from quanthus.p12_paper.e5_admission_assembly import (
        AdmissionInputError,
        read_admission_inputs,
    )

    target, _sha = _write_package_original(tmp_path, FORMAL_DAILY_GRADE)
    config = _minimal_config(tmp_path, {"path": str(target), "sha256": "sha256:" + "0" * 64})
    with pytest.raises(AdmissionInputError, match="sha256 mismatch"):
        read_admission_inputs(config)


def test_e5_declared_slot_contradiction_fails_untrusted(tmp_path):
    """A declared issuance grade contradicting the independently read
    original is untrusted input - the declared slot never overrides the
    original chain."""
    from quanthus.p12_paper.e5_admission_assembly import (
        AdmissionInputError,
        read_admission_inputs,
    )

    target, sha = _write_package_original(tmp_path, FORMAL_DAILY_GRADE)
    config = _minimal_config(tmp_path, {"path": str(target), "sha256": "sha256:" + sha})
    config["issuance_digests"] = {"evidence_grade": "FORGED_GRADE"}
    with pytest.raises(AdmissionInputError, match="contradicts"):
        read_admission_inputs(config)


def test_e5_original_readback_feeds_environment(tmp_path):
    """End-to-end at the environment assembly: evidence_grade binds the
    original readback with the source recorded, and the binding comparison
    can then match it against the signed receipt declaration."""
    from quanthus.p12_paper.e5_admission_assembly import (
        build_admission_environment,
        read_admission_inputs,
    )

    target, sha = _write_package_original(tmp_path, FORMAL_DAILY_GRADE)
    config = _minimal_config(tmp_path, {"path": str(target), "sha256": "sha256:" + sha})
    inputs = read_admission_inputs(config)

    class _Manifest:
        def __getitem__(self, key):
            return {
                "manifest_id": "p11-d1b-fixed-rule-20261124-v2",
                "code_entry": {"code_commit": "c" * 40, "code_tree": "t" * 40},
                "release_bindings": {
                    "machine_policy": {"path": "x", "sha256": "sha256:" + "1" * 64},
                    "action_receipts": {"path": "y", "sha256": "sha256:" + "2" * 64},
                    "consumer": {"path": "z", "sha256": "sha256:" + "3" * 64},
                },
            }[key]

    class _Verified:
        registration = {"manifest_path": "config/research/r11/d1b-20261124/release-manifest.v2.json"}
        manifest = _Manifest()

    import types

    verified = types.SimpleNamespace(
        registration={"manifest_path": "x"},
        manifest={
            "manifest_id": "p11-d1b-fixed-rule-20261124-v2",
            "code_entry": {"code_commit": "c" * 40, "code_tree": "t" * 40},
            "release_bindings": {
                "machine_policy": {"path": "x", "sha256": "sha256:" + "1" * 64},
                "action_receipts": {"path": "y", "sha256": "sha256:" + "2" * 64},
                "consumer": {"path": "z", "sha256": "sha256:" + "3" * 64},
            },
        },
    )
    # release_environment_facts re-reads binding files from project_root; use
    # a scratch root carrying the consumer pin bytes the facts re-read
    root = tmp_path / "projroot"
    consumer = root / "z"
    consumer.parent.mkdir(parents=True, exist_ok=True)
    (root / "x").write_bytes(b"1" * 32)
    (root / "y").write_bytes(b"2" * 32)
    consumer.write_text(json.dumps({"source_commit": "c" * 40, "source_tree": "t" * 40}))
    # the sha256 in the manifest must match actual bytes for the release
    # closure recompute - patch them to the real digests
    import hashlib

    verified.manifest["release_bindings"]["machine_policy"]["sha256"] = (
        "sha256:" + hashlib.sha256((root / "x").read_bytes()).hexdigest()
    )
    verified.manifest["release_bindings"]["action_receipts"]["sha256"] = (
        "sha256:" + hashlib.sha256((root / "y").read_bytes()).hexdigest()
    )
    verified.manifest["release_bindings"]["consumer"]["sha256"] = (
        "sha256:" + hashlib.sha256(consumer.read_bytes()).hexdigest()
    )
    # environment assembly does not re-verify the closure - facts come from
    # the verified release object the caller already validated
    env = build_admission_environment(
        inputs=inputs, verified=verified, project_root=root, action="new_entry"
    )
    assert env["evidence_grade"] == FORMAL_DAILY_GRADE
    assert env["evidence_grade_source"] == "package_original_readback"
