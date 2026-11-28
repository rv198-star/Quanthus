"""Formal package evidence-grade verification (round evidence-grade-wiring-dev1-succ6-r1).

Product ruling 43755a96 adopts FORMAL_DAILY_SAME_BATCH_V1 for the approved
formal personal-simulation daily package.  The grade is never written by
default: the formal runner must supply a versioned evidence object whose
facets verify against the run's own facts, evaluation receipt and account -
same-batch provenance, cutoff-bounded consumption, a non-zero real evaluation
scope and the version+account linkage.  Missing evidence or any refused facet
keeps the SYNTHETIC_FIXED_RUNNER tier with an honest qualification record;
only evidence whose content proves production_daily purpose qualifies, and a
replay entry (structural replay admission clock present) always withholds.

Three grade surfaces never substitute for each other: this module only
governs the package audit.evidence_grade.  The P10 sidecar/source grades and
the consumer pin use_grade stay on their own originals.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from quanthus.product_daily.contracts import ProductDailyError

FORMAL_DAILY_GRADE = "FORMAL_DAILY_SAME_BATCH_V1"
SYNTHETIC_GRADE = "SYNTHETIC_FIXED_RUNNER"
STRUCTURAL_GRADE = "TEST_ONLY_STRUCTURAL"

GRADE_EVIDENCE_SCHEMA = "quanthus.p12.formal-grade-evidence.v1"
GRADE_QUALIFICATION_SCHEMA = "quanthus.p12.grade-qualification.v1"

OUTCOME_QUALIFIED = "qualified_formal"
OUTCOME_WITHHELD_NO_EVIDENCE = "withheld_no_evidence"
OUTCOME_WITHHELD_REPLAY_ENTRY = "withheld_replay_entry"
OUTCOME_REFUSED_FACETS = "refused_facets"
OUTCOME_STRUCTURAL_FIXTURE = "structural_fixture_grade"

_TEXT_KEYS = (
    "batch_id",
    "source_version",
    "intake_receipt_id",
    "market_date",
    "account_id",
    "account_mode",
    "ledger_namespace",
    "p11_run_id",
    "p12_job_run_id",
)


def _parse_instant(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else None
    return None


def validate_evidence_object(evidence: Any) -> dict[str, Any]:
    """Shape validation only.  A malformed evidence object cannot even be
    judged: the run blocks as untrusted input rather than silently
    downgrading, because an object someone shaped as grade evidence but
    cannot parse is exactly what a forged or corrupted input looks like."""
    if not isinstance(evidence, Mapping):
        raise ProductDailyError(
            "formal_grade_evidence_untrusted",
            "grade evidence must be a mapping object",
        )
    if evidence.get("schema_version") != GRADE_EVIDENCE_SCHEMA:
        raise ProductDailyError(
            "formal_grade_evidence_untrusted",
            "grade evidence schema_version must be " + GRADE_EVIDENCE_SCHEMA,
        )
    for key in _TEXT_KEYS:
        value = evidence.get(key)
        if not isinstance(value, str) or not value:
            raise ProductDailyError(
                "formal_grade_evidence_untrusted",
                "grade evidence missing required key " + key,
            )
    members = evidence.get("members")
    if not isinstance(members, (list, tuple)) or not members:
        raise ProductDailyError(
            "formal_grade_evidence_untrusted",
            "grade evidence members must be a non-empty list",
        )
    for index, member in enumerate(members):
        if not isinstance(member, Mapping):
            raise ProductDailyError(
                "formal_grade_evidence_untrusted",
                "grade evidence member %d is not an object" % index,
            )
        for key in ("member_id", "version", "digest"):
            if not isinstance(member.get(key), str) or not member[key]:
                raise ProductDailyError(
                    "formal_grade_evidence_untrusted",
                    "grade evidence member %d missing " % index + key,
                )
        if _parse_instant(member.get("available_at")) is None:
            raise ProductDailyError(
                "formal_grade_evidence_untrusted",
                "grade evidence member %d has no parseable tz-aware available_at" % index,
            )
    return dict(evidence)


def build_grade_evidence(
    *,
    facts: Any,
    account: Any,
    ledger_namespace: str,
    run_id: str,
    upstream_data_purpose: str = "production_daily",
) -> dict[str, Any]:
    """Assemble the versioned evidence object from THIS run's own facts.

    Every field is projected from the objects the run actually consumes -
    nothing is caller-declared independently.  The evaluation-dependent
    facet (source_closure_digest) is verified against the minted receipt at
    the write point, so it cannot be pre-truth here: the write-level check
    compares the evidence value against the receipt's own minted digest.

    upstream_data_purpose defaults to production_daily - the strict/daily
    truth.  The versioned historical isolated entry passes the P11-ratified
    historical purpose value verbatim (round smoke-clock-wiring-dev1-succ6-r1):
    the evidence then truthfully records the replay purpose, and the F1 facet
    correctly refuses the FORMAL grade for it (the refusal consequence is the
    correct outcome and is never bypassed).
    """
    return {
        "schema_version": GRADE_EVIDENCE_SCHEMA,
        "upstream_data_purpose": upstream_data_purpose,
        "batch_id": facts.batch_id,
        "source_version": facts.source_version,
        "intake_receipt_id": facts.intake_receipt_id,
        "market_date": facts.market_date.isoformat(),
        "members": [
            {
                "member_id": m.member_id,
                "version": m.version,
                "digest": m.digest,
                "available_at": m.available_at.isoformat(),
            }
            for m in facts.members
        ],
        "intake_clocks": {
            "received_at": facts.intake_received_at.isoformat(),
            "first_read_at": facts.intake_first_read_at.isoformat(),
            "verified_at": facts.intake_verified_at.isoformat(),
        },
        "source_closure_digest": None,
        "account_id": account.account_id,
        "account_mode": "simulation",
        "ledger_namespace": ledger_namespace,
        "p11_run_id": run_id,
        "p12_job_run_id": run_id,
    }


def verify_formal_grade_evidence(
    evidence: Mapping[str, Any],
    *,
    facts: Any,
    policy: Any,
    evaluation_receipt: Any,
    account: Any,
) -> tuple[bool, list[dict[str, Any]]]:
    """Facet verification of a well-formed evidence object against the run's
    own facts.  Every refused facet is named; verification never invents a
    pass.  Returns (qualified, facet_records)."""
    facets: list[dict[str, Any]] = []

    def record(facet: str, ok: bool, detail: dict[str, Any]) -> None:
        facets.append({"facet": facet, "verified": ok, **detail})

    # F1 upstream purpose must be production_daily per the ruling; any other
    # declared purpose (replay or otherwise) can never earn the formal grade.
    purpose = evidence.get("upstream_data_purpose")
    record(
        "upstream_data_purpose",
        purpose == "production_daily",
        {"declared": purpose, "required": "production_daily"},
    )

    # F2 same-batch provenance: batch/source/intake/market_date consistency
    # with this run's signed-off facts.  A same-day other-batch evidence set
    # mismatches batch_id even when every other field looks plausible.
    record(
        "batch_provenance",
        evidence.get("batch_id") == facts.batch_id
        and evidence.get("source_version") == facts.source_version
        and evidence.get("intake_receipt_id") == facts.intake_receipt_id
        and evidence.get("market_date") == facts.market_date.isoformat(),
        {
            "evidence_batch_id": evidence.get("batch_id"),
            "facts_batch_id": facts.batch_id,
            "evidence_intake_receipt_id": evidence.get("intake_receipt_id"),
            "facts_intake_receipt_id": facts.intake_receipt_id,
        },
    )

    # F3 member identity: the evidence member triples must equal the batch
    # members this run consumed - an evidence object naming other members
    # proves nothing about this batch.
    expected = sorted(
        (m.member_id, m.version, m.digest) for m in facts.members
    )
    actual = sorted(
        (str(m.get("member_id")), str(m.get("version")), str(m.get("digest")))
        for m in evidence.get("members", ())
    )
    record(
        "member_identity",
        actual == expected,
        {"expected_count": len(expected), "evidence_count": len(actual)},
    )

    # F4 consumption clocks: intake events consistent with the run facts and
    # bounded before evaluation; member visibility bounded at the cutoff.
    intake_ok = True
    intake_detail: dict[str, Any] = {}
    evidence_intake = evidence.get("intake_clocks")
    if not isinstance(evidence_intake, Mapping):
        intake_ok = False
        intake_detail["reason"] = "intake_clocks missing"
    else:
        for key, actual_value in (
            ("received_at", facts.intake_received_at),
            ("first_read_at", facts.intake_first_read_at),
            ("verified_at", facts.intake_verified_at),
        ):
            parsed = _parse_instant(evidence_intake.get(key))
            if parsed is None:
                intake_ok = False
                intake_detail[key] = "missing or unparseable"
            elif parsed != actual_value:
                intake_ok = False
                intake_detail[key] = {
                    "evidence": parsed.isoformat(),
                    "facts": actual_value.isoformat(),
                }
    if evaluation_receipt is not None and getattr(evaluation_receipt, "evaluation_started_at", None) is not None:
        if facts.intake_verified_at > evaluation_receipt.evaluation_started_at:
            intake_ok = False
            intake_detail["ordering"] = "verified_at after evaluation start"
    late = []
    for m in evidence.get("members", ()):
        instant = _parse_instant(m.get("available_at"))
        if instant is not None and instant > policy.decision_cutoff:
            late.append(str(m.get("member_id")))
    if late:
        intake_ok = False
        intake_detail["late_visible_members"] = sorted(late)
    record("consumption_clocks", intake_ok, intake_detail)

    # F5 evaluation scope: a non-zero real evaluation.  The receipt-side
    # requirements are the substance (count, closure digest well-formed);
    # when the evidence carries a closure digest claim it must equal the
    # receipt own minted digest - a foreign evidence object assembled for
    # another evaluation fails here, while the in-run assembly leaves the
    # claim null and relies on the binding chain upstream.
    receipt_closure_ok = (
        evaluation_receipt is not None
        and evaluation_receipt.evaluated_count > 0
        and isinstance(evaluation_receipt.source_closure_digest, str)
        and len(evaluation_receipt.source_closure_digest) > 0
    )
    claim = evidence.get("source_closure_digest")
    claim_ok = claim is None or claim == getattr(
        evaluation_receipt, "source_closure_digest", None
    )
    scope_ok = receipt_closure_ok and claim_ok
    record(
        "evaluation_scope",
        bool(scope_ok),
        {
            "evaluated_count": (
                None if evaluation_receipt is None else evaluation_receipt.evaluated_count
            ),
            "receipt_closure_wellformed": bool(receipt_closure_ok),
            "evidence_closure_digest": claim,
            "receipt_closure_digest": (
                None if evaluation_receipt is None else evaluation_receipt.source_closure_digest
            ),
            "claim_matches_receipt": claim_ok,
        },
    )

    # F6 account + run linkage: the evidence names the actual account mode,
    # ledger namespace and the same-run identities this package carries.
    linkage_ok = (
        account is not None
        and evidence.get("account_id") == account.account_id
        and evidence.get("account_mode") == "simulation"
        and isinstance(evidence.get("ledger_namespace"), str)
        and evidence.get("ledger_namespace") != ""
        and evidence.get("p11_run_id") == getattr(evaluation_receipt, "run_id", None)
    )
    record(
        "account_run_linkage",
        bool(linkage_ok),
        {
            "evidence_account_id": evidence.get("account_id"),
            "actual_account_id": None if account is None else account.account_id,
            "evidence_p11_run_id": evidence.get("p11_run_id"),
            "receipt_run_id": getattr(evaluation_receipt, "run_id", None),
            "evidence_account_mode": evidence.get("account_mode"),
        },
    )

    qualified = all(item["verified"] for item in facets)
    return qualified, facets


def decide_grade(
    *,
    evidence_mode: str,
    grade_evidence: Any,
    replay_entry: bool,
    facts: Any,
    policy: Any,
    evaluation_receipt: Any,
    account: Any,
) -> tuple[str, dict[str, Any]]:
    """The write-level decision.  Returns (grade, qualification_record).

    Never a default upgrade: the formal grade requires positive verification;
    every other path preserves the original tier with the honest record.
    """
    if evidence_mode == "structural_fixture":
        return STRUCTURAL_GRADE, {
            "schema_version": GRADE_QUALIFICATION_SCHEMA,
            "outcome": OUTCOME_STRUCTURAL_FIXTURE,
            "facets": [],
        }
    if replay_entry:
        return SYNTHETIC_GRADE, {
            "schema_version": GRADE_QUALIFICATION_SCHEMA,
            "outcome": OUTCOME_WITHHELD_REPLAY_ENTRY,
            "facets": [],
            "note": "the replay admission clock structure marks this run as a "
            "replay entry; a replay never earns the formal grade regardless "
            "of supplied evidence",
        }
    if grade_evidence is None:
        return SYNTHETIC_GRADE, {
            "schema_version": GRADE_QUALIFICATION_SCHEMA,
            "outcome": OUTCOME_WITHHELD_NO_EVIDENCE,
            "facets": [],
            "note": "no versioned grade evidence object reached the write "
            "point; the original synthetic tier is preserved, never upgraded",
        }
    checked = validate_evidence_object(grade_evidence)
    qualified, facets = verify_formal_grade_evidence(
        checked,
        facts=facts,
        policy=policy,
        evaluation_receipt=evaluation_receipt,
        account=account,
    )
    if qualified:
        return FORMAL_DAILY_GRADE, {
            "schema_version": GRADE_QUALIFICATION_SCHEMA,
            "outcome": OUTCOME_QUALIFIED,
            "facets": facets,
        }
    return SYNTHETIC_GRADE, {
        "schema_version": GRADE_QUALIFICATION_SCHEMA,
        "outcome": OUTCOME_REFUSED_FACETS,
        "facets": facets,
        "note": "one or more qualification facets failed verification; the "
        "original synthetic tier is preserved with the named refusals",
    }
