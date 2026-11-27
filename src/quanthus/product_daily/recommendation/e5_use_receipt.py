"""E5 use-receipt reader, trusted adoption registry and as-of admission query.

Contract: P11-E5-USE-RECEIPT-CONTRACT.md sha256
09ca0c03d81fb26a655961cb3851e069c1f90ec08854553eb90860e3ed7d5620
(round e5-use-receipt-dev1-succ6-r1).  Three mechanisms live here:

* parse_use_receipt - strict reader for quanthus.p11.e5-use-receipt.v1.
  Five field groups (issuance / use+action / rule+consumer / source+run /
  validity).  Missing fields, timezone-less clocks and illegal clock order
  are each refused with a distinct named error.  Field names are the
  contract wiring-proposal level; no real P11 issuance is consumed here.
* validate_register_record / validate_revoke_record /
  validate_registry_snapshot - the versioned append-only adoption registry.
  register pins the receipt raw-bytes sha256, scope, provenance and
  visible_at evidence; revoke pins the exact receipt_id+sha256+scope and the
  revocation original clocks.  Records are never rewritten; replacement is
  revoke-old plus register-new.
* query_admission - the deterministic as-of chain.  The cutoff c is the
  use-phase declared knowledge_cutoff taken per cutoff_profile; a receipt
  self-clock, a member clock or a file mtime is never substituted.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NoReturn

from quanthus.product_daily.contracts import ProductDailyError

USE_RECEIPT_SCHEMA = "quanthus.p11.e5-use-receipt.v1"
REGISTRY_SCHEMA = "quanthus.p12.e5-adoption-registry.v1"
ACTIONS = ("new_entry", "held", "reduce", "exit", "no_action")
ADOPTION_STATES = ("proposed", "adopted", "pending_validation")
ORDER_PERMISSIONS = ("delegation", "holdings_only", "none")
PURPOSES = ("formal_daily", "historical_replay")

# action -> the only coherent order_permission.  no_action authorizes the
# empty action (zero orders); held authorizes holding without delegation;
# entry/reduce/exit are the delegating actions.
ACTION_ORDER_PERMISSION = {
    "new_entry": "delegation",
    "held": "holdings_only",
    "reduce": "delegation",
    "exit": "delegation",
    "no_action": "none",
}


def _fail(code: str, message: str) -> NoReturn:
    raise ProductDailyError(code, message)


def _obj(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        _fail("e5_receipt_field_missing", f"{label} must be an object")
    return dict(value)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail("e5_receipt_field_missing", f"{label} must be a non-empty string")
    return value


def _clock(value: Any, label: str) -> datetime:
    # A timezone-aware ISO8601 clock; naive or unparsable values are named
    # clock errors, never coerced.
    if not isinstance(value, str) or not value.strip():
        _fail("e5_clock_missing", f"{label} is required")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        _fail("e5_clock_invalid", f"{label}={value!r} is not ISO8601")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail("e5_clock_no_timezone", f"{label} must carry a timezone offset")
    return parsed


def _ref(value: Any, label: str, *, need_scope: bool = False) -> dict[str, Any]:
    # A fixed reference object: ref + sha256 (+ use_scope when required).
    obj = _obj(value, label)
    _text(obj.get("ref"), f"{label}.ref")
    sha = _text(obj.get("sha256"), f"{label}.sha256")
    if not sha.startswith("sha256:"):
        _fail("e5_receipt_field_invalid", f"{label}.sha256 must carry the sha256: prefix")
    if need_scope:
        _text(obj.get("use_scope"), f"{label}.use_scope")
    return obj


# ---------------------------------------------------------------------------
# receipt reader
# ---------------------------------------------------------------------------

ISSUANCE_KEYS = (
    "schema_version", "receipt_id", "issuer_ref", "issued_at", "adoption_state",
    "owner_decision_ref", "independent_review_ref",
)
USE_ACTION_KEYS = (
    "purpose_mode", "action", "permitted_account_use", "account_mode", "account_id",
    "ledger_namespace", "execution_profile", "use_version", "window_version",
    "order_permission",
)
RULE_CONSUMER_KEYS = (
    "manifest_id", "manifest_sha256", "release_registry_version",
    "release_registry_sha256", "code_commit", "code_tree", "machine_policy_digest",
    "action_receipts_digest", "policy_id", "policy_version", "policy_digest",
    "candidate_rule_digest", "evidence_grade", "consumer_ref",
)
SOURCE_RUN_KEYS = (
    "batch_id", "source_version", "intake_receipt_id", "source_closure_digest",
    "source_manifest_ref", "calendar_price_basis_ref", "account_snapshot_ref",
    "market_date", "next_session", "decision_cutoff", "p11_run_id", "p12_job_run_id",
    "evaluation_binding_digest", "coverage_receipt_ref", "package_receipt_ref",
    "publish_receipt_ref", "action_evidence",
)
VALIDITY_KEYS = ("cutoff_profile", "effective_from", "expires_at")


@dataclass(frozen=True)
class UseReceipt:
    """A strictly validated e5-use-receipt.v1 document."""

    raw: Mapping[str, Any]
    issued_at: datetime
    effective_from: datetime
    expires_at: datetime
    decision_cutoff: datetime

    @property
    def receipt_id(self) -> str:
        return str(self.raw["issuance"]["receipt_id"])

    @property
    def adoption_state(self) -> str:
        return str(self.raw["issuance"]["adoption_state"])

    @property
    def action(self) -> str:
        return str(self.raw["use_action"]["action"])

    @property
    def purpose_mode(self) -> str:
        return str(self.raw["use_action"]["purpose_mode"])

    @property
    def account_id(self) -> str:
        return str(self.raw["use_action"]["account_id"])

    def group(self, name: str) -> Mapping[str, Any]:
        return self.raw[name]


def parse_use_receipt(raw: Mapping[str, Any]) -> UseReceipt:
    """Strict-validate one e5-use-receipt.v1 document.

    Field names follow the contract wiring proposal; validation is
    fail-closed on any missing required key, any timezone-less or illegal-
    order clock, an unknown action/adoption-state vocabulary value, or an
    incoherent action/order-permission pairing.
    """
    doc = _obj(raw, "use_receipt")
    missing_groups = [
        g for g in ("issuance", "use_action", "rule_consumer", "source_run", "validity")
        if g not in doc
    ]
    if missing_groups:
        _fail("e5_receipt_field_missing", f"field groups missing: {missing_groups}")

    issuance = _obj(doc["issuance"], "issuance")
    for key in ISSUANCE_KEYS:
        if key not in issuance:
            _fail("e5_receipt_field_missing", f"issuance.{key} is required")
    if issuance["schema_version"] != USE_RECEIPT_SCHEMA:
        _fail("e5_receipt_schema_mismatch", f"schema_version must be {USE_RECEIPT_SCHEMA}")
    _text(issuance.get("receipt_id"), "issuance.receipt_id")
    _ref(issuance.get("issuer_ref"), "issuance.issuer_ref")
    _ref(issuance.get("owner_decision_ref"), "issuance.owner_decision_ref", need_scope=True)
    _ref(issuance.get("independent_review_ref"), "issuance.independent_review_ref", need_scope=True)
    adoption_state = issuance.get("adoption_state")
    if adoption_state not in ADOPTION_STATES:
        _fail("e5_receipt_field_invalid", f"adoption_state={adoption_state!r} is not a declared state")
    issued_at = _clock(issuance.get("issued_at"), "issuance.issued_at")

    use_action = _obj(doc["use_action"], "use_action")
    for key in USE_ACTION_KEYS:
        if key not in use_action:
            _fail("e5_receipt_field_missing", f"use_action.{key} is required")
    action = use_action.get("action")
    if action not in ACTIONS:
        _fail("e5_receipt_field_invalid", f"action={action!r} is not a declared action")
    purpose_mode = use_action.get("purpose_mode")
    if purpose_mode not in PURPOSES:
        _fail("e5_receipt_field_invalid", f"purpose_mode={purpose_mode!r} is not a declared purpose")
    if purpose_mode == "historical_replay":
        _text(use_action.get("scenario_id"), "use_action.scenario_id")
    permission = use_action.get("order_permission")
    if permission not in ORDER_PERMISSIONS:
        _fail("e5_receipt_field_invalid", f"order_permission={permission!r} is not declared")
    if ACTION_ORDER_PERMISSION[action] != permission:
        _fail(
            "e5_receipt_permission_incoherent",
            f"action {action} requires order_permission {ACTION_ORDER_PERMISSION[action]}, got {permission}",
        )
    for key in USE_ACTION_KEYS:
        if key != "order_permission":
            _text(use_action.get(key), f"use_action.{key}")

    rule_consumer = _obj(doc["rule_consumer"], "rule_consumer")
    for key in RULE_CONSUMER_KEYS:
        if key not in rule_consumer:
            _fail("e5_receipt_field_missing", f"rule_consumer.{key} is required")
        if key != "consumer_ref":
            _text(rule_consumer.get(key), f"rule_consumer.{key}")
    consumer = _obj(rule_consumer["consumer_ref"], "rule_consumer.consumer_ref")
    for key in ("path", "pin_sha256", "loader_entry", "schema", "source_commit", "source_tree"):
        _text(consumer.get(key), f"rule_consumer.consumer_ref.{key}")

    source_run = _obj(doc["source_run"], "source_run")
    for key in SOURCE_RUN_KEYS:
        if key not in source_run:
            _fail("e5_receipt_field_missing", f"source_run.{key} is required")
    for key in SOURCE_RUN_KEYS:
        if key in ("source_manifest_ref", "calendar_price_basis_ref", "account_snapshot_ref",
                   "coverage_receipt_ref", "package_receipt_ref", "publish_receipt_ref"):
            _ref(source_run.get(key), f"source_run.{key}")
        elif key == "action_evidence":
            evidence = _obj(source_run.get(key), "source_run.action_evidence")
            for ekey in ("event_id", "opportunity_id", "security_code", "expert_decision_digest"):
                _text(evidence.get(ekey), f"source_run.action_evidence.{ekey}")
        elif key == "decision_cutoff":
            pass  # validated as a clock below
        else:
            _text(source_run.get(key), f"source_run.{key}")
    decision_cutoff = _clock(source_run.get("decision_cutoff"), "source_run.decision_cutoff")

    validity = _obj(doc["validity"], "validity")
    for key in VALIDITY_KEYS:
        if key not in validity:
            _fail("e5_receipt_field_missing", f"validity.{key} is required")
    _text(validity.get("cutoff_profile"), "validity.cutoff_profile")
    effective_from = _clock(validity.get("effective_from"), "validity.effective_from")
    expires_at = _clock(validity.get("expires_at"), "validity.expires_at")
    if not (issued_at <= effective_from):
        _fail(
            "e5_clock_order_invalid",
            f"issued_at {issued_at.isoformat()} must be <= effective_from {effective_from.isoformat()}",
        )
    if not (effective_from < expires_at):
        _fail(
            "e5_clock_order_invalid",
            f"effective_from {effective_from.isoformat()} must be < expires_at {expires_at.isoformat()}",
        )
    return UseReceipt(
        raw={
            "issuance": issuance,
            "use_action": use_action,
            "rule_consumer": rule_consumer,
            "source_run": source_run,
            "validity": validity,
        },
        issued_at=issued_at,
        effective_from=effective_from,
        expires_at=expires_at,
        decision_cutoff=decision_cutoff,
    )


def receipt_sha256(raw_bytes: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw_bytes).hexdigest()


def canonical_receipt_bytes(doc: Mapping[str, Any]) -> bytes:
    """Deterministic byte serialization for synthetic fixtures and tests.

    Real signed receipts keep their original bytes verbatim; the sha is
    always taken over the original bytes, never this canonical form.
    """
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")



# ---------------------------------------------------------------------------
# trusted adoption registry: append-only register/revoke records
# ---------------------------------------------------------------------------

REGISTER_KEYS = (
    "schema_version", "record_type", "sequence", "registry_version", "receipt_id",
    "receipt_sha256", "scope", "issuer_provenance_ref", "registry_source_ref",
    "visible_at", "visible_evidence_ref",
)
REVOKE_KEYS = (
    "schema_version", "record_type", "sequence", "registry_version", "target",
    "revocation_ref", "issued_at", "effective_at", "visible_at", "reason",
)
SCOPE_KEYS = ("purpose_mode", "action", "account_id", "run_scope")


def _sequence(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        _fail("e5_registry_field_invalid", f"{label} must be a positive integer")
    return value


def _scope(value: Any, label: str) -> dict[str, Any]:
    obj = _obj(value, label)
    for key in SCOPE_KEYS:
        _text(obj.get(key), f"{label}.{key}")
    return obj


def validate_register_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one append-only register record; returns it normalized with
    the parsed visible_at clock attached as _visible_at."""
    rec = _obj(record, "register record")
    for key in REGISTER_KEYS:
        if key not in rec:
            _fail("e5_registry_field_missing", f"register.{key} is required")
    if rec["schema_version"] != REGISTRY_SCHEMA:
        _fail("e5_registry_schema_mismatch", f"schema_version must be {REGISTRY_SCHEMA}")
    if rec["record_type"] != "register":
        _fail("e5_registry_field_invalid", "record_type must be register")
    _sequence(rec["sequence"], "register.sequence")
    _text(rec["registry_version"], "register.registry_version")
    _text(rec["receipt_id"], "register.receipt_id")
    sha = _text(rec["receipt_sha256"], "register.receipt_sha256")
    if not sha.startswith("sha256:"):
        _fail("e5_registry_field_invalid", "receipt_sha256 must carry the sha256: prefix")
    _scope(rec["scope"], "register.scope")
    _ref(rec["issuer_provenance_ref"], "register.issuer_provenance_ref")
    _ref(rec["registry_source_ref"], "register.registry_source_ref")
    _ref(rec["visible_evidence_ref"], "register.visible_evidence_ref")
    visible_at = _clock(rec["visible_at"], "register.visible_at")
    out = dict(rec)
    out["_visible_at"] = visible_at
    return out


def validate_revoke_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Validate one append-only revoke record; the revocation effective clock
    must not precede its issuance clock (contract ordering rule)."""
    rec = _obj(record, "revoke record")
    for key in REVOKE_KEYS:
        if key not in rec:
            _fail("e5_registry_field_missing", f"revoke.{key} is required")
    if rec["schema_version"] != REGISTRY_SCHEMA:
        _fail("e5_registry_schema_mismatch", f"schema_version must be {REGISTRY_SCHEMA}")
    if rec["record_type"] != "revoke":
        _fail("e5_registry_field_invalid", "record_type must be revoke")
    _sequence(rec["sequence"], "revoke.sequence")
    _text(rec["registry_version"], "revoke.registry_version")
    target = _obj(rec["target"], "revoke.target")
    _text(target.get("receipt_id"), "revoke.target.receipt_id")
    sha = _text(target.get("receipt_sha256"), "revoke.target.receipt_sha256")
    if not sha.startswith("sha256:"):
        _fail("e5_registry_field_invalid", "revoke.target.receipt_sha256 must carry the sha256: prefix")
    _scope(target.get("scope"), "revoke.target.scope")
    _ref(rec["revocation_ref"], "revoke.revocation_ref")
    _text(rec["reason"], "revoke.reason")
    issued_at = _clock(rec["issued_at"], "revoke.issued_at")
    effective_at = _clock(rec["effective_at"], "revoke.effective_at")
    visible_at = _clock(rec["visible_at"], "revoke.visible_at")
    if effective_at < issued_at:
        _fail(
            "e5_clock_order_invalid",
            "revoke.effective_at must not precede revoke.issued_at",
        )
    out = dict(rec)
    out["_issued_at"] = issued_at
    out["_effective_at"] = effective_at
    out["_visible_at"] = visible_at
    return out


def validate_registry_snapshot(records: Any) -> list[dict[str, Any]]:
    """Validate a full registry snapshot read.

    Fail-closed on: non-sequence input, mixed/unknown record types, duplicate
    or non-increasing sequence numbers (the append-only integrity proof) -
    any of these means the revocation-history completeness is unknown and no
    admission may be derived from this snapshot.
    """
    if not isinstance(records, (list, tuple)):
        _fail("e5_registry_unreadable", "registry snapshot must be a sequence of records")
    validated: list[dict[str, Any]] = []
    seen: set[int] = set()
    last = 0
    for index, record in enumerate(records):
        kind = record.get("record_type") if isinstance(record, Mapping) else None
        if kind == "register":
            item = validate_register_record(record)
        elif kind == "revoke":
            item = validate_revoke_record(record)
        else:
            _fail("e5_registry_field_invalid", f"record {index} has unknown record_type {kind!r}")
        seq = item["sequence"]
        if seq in seen or seq <= last:
            _fail(
                "e5_registry_integrity_unknown",
                f"sequence {seq} is duplicated or out of append order; revocation completeness unknown",
            )
        seen.add(seq)
        last = seq
        validated.append(item)
    return validated



# ---------------------------------------------------------------------------
# as-of admission query
# ---------------------------------------------------------------------------

OUTCOME_REGISTRY_UNAVAILABLE = "REGISTRY_UNAVAILABLE"
OUTCOME_REGISTRY_INTEGRITY_UNKNOWN = "REGISTRY_INTEGRITY_UNKNOWN"
OUTCOME_NO_REGISTRATION = "NO_REGISTRATION"
OUTCOME_REGISTRY_CONFLICT = "REGISTRY_CONFLICT"
OUTCOME_RECEIPT_EVIDENCE_ERROR = "RECEIPT_EVIDENCE_ERROR"
OUTCOME_NOT_ADOPTED = "NOT_ADOPTED"
OUTCOME_BINDING_MISMATCH = "BINDING_MISMATCH"
OUTCOME_NOT_EFFECTIVE = "NOT_EFFECTIVE"
OUTCOME_REVOKED = "REVOKED"
OUTCOME_EXPIRED = "EXPIRED"
OUTCOME_ADMITTED = "ADMITTED_FOR_PURPOSE"


@dataclass(frozen=True)
class AdmissionOutcome:
    """The deterministic as-of admission answer.

    Always carries the actual cutoff, the registry version, the receipt sha
    (when known), the verification outcome, the mismatch fields and the
    missing items, per the contract evidence requirements.
    """

    status: str
    action: str
    purpose_mode: str
    account_id: str
    cutoff: datetime
    registry_version: str | None
    receipt_id: str | None
    receipt_sha256: str | None
    verification: str
    mismatches: tuple[str, ...]
    missing: tuple[str, ...]
    order_permission: str | None
    permitted_orders: int | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "action": self.action,
            "purpose_mode": self.purpose_mode,
            "account_id": self.account_id,
            "cutoff": self.cutoff.isoformat(),
            "registry_version": self.registry_version,
            "receipt_id": self.receipt_id,
            "receipt_sha256": self.receipt_sha256,
            "verification": self.verification,
            "mismatches": list(self.mismatches),
            "missing": list(self.missing),
            "order_permission": self.order_permission,
            "permitted_orders": self.permitted_orders,
            "reason": self.reason,
        }


def _outcome(status, *, action, purpose_mode, account_id, cutoff, registry_version=None,
             receipt_id=None, receipt_sha256=None, verification, mismatches=(),
             missing=(), order_permission=None, permitted_orders=None, reason):
    return AdmissionOutcome(
        status=status, action=action, purpose_mode=purpose_mode, account_id=account_id,
        cutoff=cutoff, registry_version=registry_version, receipt_id=receipt_id,
        receipt_sha256=receipt_sha256, verification=verification, mismatches=tuple(mismatches),
        missing=tuple(missing), order_permission=order_permission,
        permitted_orders=permitted_orders, reason=reason,
    )


def _binding_dimensions(receipt: UseReceipt, environment: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Compare receipt bindings against the trusted environment.

    Returns (mismatches, unverifiable).  The seven contract dimensions are
    purpose/action/release/source/run/account/consumer; receipt values come
    from its own field groups, environment values are the independently read
    truth for the same run.  A missing environment key is unverifiable and
    fails closed, never a pass.
    """
    ua = receipt.raw["use_action"]
    rc = receipt.raw["rule_consumer"]
    sr = receipt.raw["source_run"]
    mismatches: list[str] = []
    unverifiable: list[str] = []
    comparisons = (
        ("purpose", "purpose_mode", ua["purpose_mode"], environment.get("purpose_mode")),
        ("purpose", "permitted_account_use", ua["permitted_account_use"], environment.get("permitted_account_use")),
        ("action", "action", ua["action"], environment.get("action")),
        ("release", "manifest_id", rc["manifest_id"], environment.get("manifest_id")),
        ("release", "manifest_sha256", rc["manifest_sha256"], environment.get("manifest_sha256")),
        ("release", "code_commit", rc["code_commit"], environment.get("code_commit")),
        ("release", "code_tree", rc["code_tree"], environment.get("code_tree")),
        ("release", "machine_policy_digest", rc["machine_policy_digest"], environment.get("machine_policy_digest")),
        ("release", "action_receipts_digest", rc["action_receipts_digest"], environment.get("action_receipts_digest")),
        ("release", "policy_digest", rc["policy_digest"], environment.get("policy_digest")),
        ("release", "candidate_rule_digest", rc["candidate_rule_digest"], environment.get("candidate_rule_digest")),
        ("release", "evidence_grade", rc["evidence_grade"], environment.get("evidence_grade")),
        ("source", "batch_id", sr["batch_id"], environment.get("batch_id")),
        ("source", "source_version", sr["source_version"], environment.get("source_version")),
        ("source", "intake_receipt_id", sr["intake_receipt_id"], environment.get("intake_receipt_id")),
        ("source", "source_closure_digest", sr["source_closure_digest"], environment.get("source_closure_digest")),
        ("source", "market_date", sr["market_date"], environment.get("market_date")),
        ("run", "p11_run_id", sr["p11_run_id"], environment.get("p11_run_id")),
        ("run", "p12_job_run_id", sr["p12_job_run_id"], environment.get("p12_job_run_id")),
        ("run", "evaluation_binding_digest", sr["evaluation_binding_digest"], environment.get("evaluation_binding_digest")),
        ("run", "decision_cutoff", sr["decision_cutoff"], environment.get("decision_cutoff")),
        ("account", "account_id", ua["account_id"], environment.get("account_id")),
        ("account", "account_mode", ua["account_mode"], environment.get("account_mode")),
        ("account", "ledger_namespace", ua["ledger_namespace"], environment.get("ledger_namespace")),
        ("consumer", "consumer_pin_sha256", rc["consumer_ref"]["pin_sha256"], environment.get("consumer_pin_sha256")),
        ("consumer", "consumer_source_commit", rc["consumer_ref"]["source_commit"], environment.get("consumer_source_commit")),
        ("consumer", "consumer_source_tree", rc["consumer_ref"]["source_tree"], environment.get("consumer_source_tree")),
    )
    for dimension, key, receipt_value, actual in comparisons:
        if actual is None:
            unverifiable.append(f"{dimension}.{key}")
        elif str(receipt_value) != str(actual):
            mismatches.append(f"{dimension}.{key}")
    return mismatches, unverifiable


def query_admission(
    *,
    registry_records,
    receipt_bytes_by_sha: Mapping[str, bytes],
    action: str,
    purpose_mode: str,
    account_id: str,
    cutoff: datetime,
    environment: Mapping[str, Any],
) -> AdmissionOutcome:
    """The deterministic as-of admission chain for one action+purpose+account.

    The cutoff MUST be the use-phase declared knowledge_cutoff taken per the
    cutoff_profile of that phase - never a receipt self-clock, a member clock
    or a file mtime.  environment carries the independently read truth of the
    actual run (release pins, source/run identity, account mode, consumer
    pins); unverifiable keys fail closed.

    Chain order per the contract: registry readability/integrity ->
    registration presence/conflict -> receipt evidence -> adoption state ->
    binding mismatch -> effectiveness -> revocation -> expiry -> admitted.
    Revocation visible at or before the cutoff beats expiry at the same
    cutoff.
    """
    params = {"action": action, "purpose_mode": purpose_mode, "account_id": account_id, "cutoff": cutoff}

    # 1. trusted registry readability and revocation-history completeness.
    try:
        records = validate_registry_snapshot(registry_records)
    except ProductDailyError as exc:
        code = str(exc)
        status = (
            OUTCOME_REGISTRY_INTEGRITY_UNKNOWN
            if "integrity" in code
            else OUTCOME_REGISTRY_UNAVAILABLE
        )
        return _outcome(status, verification="registry_rejected", missing=(str(exc),), reason="trusted registry not derivable", **params)

    # 2. registrations whose scope selects this query: action + account_id
    #    exact (the identity of what is being asked); purpose, run scope and
    #    every release/source/consumer pin are compared as binding dimensions
    #    so a near-miss yields named BINDING_MISMATCH items instead of silence.
    registrations = [
        r for r in records
        if r["record_type"] == "register"
        and r["scope"]["action"] == action
        and r["scope"]["account_id"] == account_id
    ]
    if not registrations:
        return _outcome(OUTCOME_NO_REGISTRATION, verification="no_registration", missing=(f"no register record for action={action} account={account_id}",), reason="no trusted registration for this action and account", **params)

    def _revocations_for(rec):
        return [
            v for v in records
            if v["record_type"] == "revoke"
            and v["target"]["receipt_id"] == rec["receipt_id"]
            and v["target"]["receipt_sha256"] == rec["receipt_sha256"]
        ]

    # live = not revoked with all three revocation clocks visible by cutoff.
    # A not-yet-visible revocation cannot retire anything; revocation
    # precedence over expiry is applied inside the per-receipt evaluation.
    def _fully_revoked(rec) -> bool:
        for v in _revocations_for(rec):
            if v["_issued_at"] <= cutoff and v["_effective_at"] <= cutoff and v["_visible_at"] <= cutoff:
                return True
        return False

    live = [r for r in registrations if not _fully_revoked(r)]
    if len(live) > 1:
        return _outcome(OUTCOME_REGISTRY_CONFLICT, verification="conflict", missing=(f"{len(live)} unrevoked registrations for the same scope",), reason="conflicting registrations for one scope", registry_version=live[0]["registry_version"], **params)

    chosen = live[-1] if live else registrations[-1]
    registry_version = chosen["registry_version"]
    receipt_id = chosen["receipt_id"]
    receipt_sha = chosen["receipt_sha256"]
    base = dict(params, registry_version=registry_version, receipt_id=receipt_id, receipt_sha256=receipt_sha)

    # 3. receipt evidence: bytes present, sha matches the pinned sha, strict
    #    parse passes, and the document identity matches the registration.
    raw_bytes = receipt_bytes_by_sha.get(receipt_sha)
    if raw_bytes is None:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="receipt_bytes_missing", missing=("receipt bytes for the pinned sha256 unavailable",), reason="registered receipt bytes unreadable", **base)
    if receipt_sha256(raw_bytes) != receipt_sha:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="receipt_sha_mismatch", missing=("bytes do not hash to the registered sha256",), reason="forged or swapped receipt bytes", **base)
    try:
        document = json.loads(raw_bytes.decode("utf-8"))
        receipt = parse_use_receipt(document)
    except (ValueError, UnicodeDecodeError) as exc:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="receipt_unparseable", missing=(f"receipt bytes not valid JSON: {exc}",), reason="receipt evidence error", **base)
    except ProductDailyError as exc:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="receipt_invalid", missing=(str(exc),), reason="receipt evidence error", **base)
    if receipt.receipt_id != receipt_id:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="receipt_id_mismatch", missing=(f"document receipt_id {receipt.receipt_id} != registered {receipt_id}",), reason="receipt evidence error", **base)
    if receipt.action != action or receipt.account_id != account_id:
        return _outcome(OUTCOME_RECEIPT_EVIDENCE_ERROR, verification="scope_incoherent", missing=("receipt document scope disagrees with its registration scope",), reason="receipt evidence error", **base)

    permission = str(receipt.raw["use_action"]["order_permission"])

    # 4. adoption state: only a trusted adopted receipt proceeds; proposed or
    #    pending_validation stay display-only.  no_action never delegates.
    if receipt.adoption_state != "adopted":
        return _outcome(
            OUTCOME_NOT_ADOPTED, verification="not_adopted",
            missing=(f"adoption_state={receipt.adoption_state}; display-only, never executed",),
            order_permission=permission, permitted_orders=0,
            reason="receipt not adopted for execution",
            **base,
        )

    # 5. binding comparison against the independently read environment.
    mismatches, unverifiable = _binding_dimensions(receipt, environment)
    if mismatches or unverifiable:
        return _outcome(
            OUTCOME_BINDING_MISMATCH, verification="binding_mismatch",
            mismatches=mismatches, missing=unverifiable,
            order_permission=permission, permitted_orders=0,
            reason="receipt bindings disagree with the actual environment or cannot be verified",
            **base,
        )

    # 6. effectiveness: issued/visible/effective_from must all have arrived
    #    at the cutoff.  The decision cutoff inside the receipt is a binding
    #    pin, compared above; it never substitutes the phase cutoff.
    not_yet = []
    if not (receipt.issued_at <= cutoff):
        not_yet.append(f"issued_at {receipt.issued_at.isoformat()} after cutoff")
    if not (chosen["_visible_at"] <= cutoff):
        not_yet.append(f"visible_at {chosen['_visible_at'].isoformat()} after cutoff")
    if not (receipt.effective_from <= cutoff):
        not_yet.append(f"effective_from {receipt.effective_from.isoformat()} after cutoff")
    if not_yet:
        return _outcome(
            OUTCOME_NOT_EFFECTIVE, verification="not_effective",
            missing=not_yet, order_permission=permission, permitted_orders=0,
            reason="receipt not yet effective at the use-phase cutoff",
            **base,
        )

    # 7. revocation: all three revocation clocks at or before the cutoff, and
    #    revocation beats expiry at the same cutoff.
    for v in _revocations_for(chosen):
        if v["_issued_at"] <= cutoff and v["_effective_at"] <= cutoff and v["_visible_at"] <= cutoff:
            return _outcome(
                OUTCOME_REVOKED, verification="revoked",
                missing=(f"revocation visible at {v['_visible_at'].isoformat()}: {v['reason']}",),
                order_permission=permission, permitted_orders=0,
                reason="receipt revoked at or before the cutoff",
                **base,
            )

    # 8. expiry: the validity window is [effective_from, expires_at).
    if cutoff >= receipt.expires_at:
        return _outcome(
            OUTCOME_EXPIRED, verification="expired",
            missing=(f"cutoff at or past expires_at {receipt.expires_at.isoformat()}",),
            order_permission=permission, permitted_orders=0,
            reason="receipt expired at the cutoff",
            **base,
        )

    # 9. admitted for exactly this purpose/action/run/account scope.
    permitted_orders = 0 if permission in ("none", "holdings_only") else None
    return _outcome(
        OUTCOME_ADMITTED, verification="admitted",
        order_permission=permission,
        permitted_orders=permitted_orders,
        reason=(
            "admitted; no_action authorizes the empty action with zero orders"
            if permission == "none"
            else "admitted; held authorizes holding without delegation"
            if permission == "holdings_only"
            else "admitted for purpose"
        ),
        **base,
    )

