"""E5 use-admission production assembly faces (round run-preparation-succ6-r1).

Dispatch: receipts/run-preparation-succ6/DISPATCH-BRIEF.md sha256 b132afa9,
building on the E7 closeout item-4 requirements list.  Four contract-minimal
faces are implemented here:

  a) input face - the trusted registry snapshot and pinned receipt bytes are
     explicit job inputs declared by one JSON config file (env
     QUANTHUS_P12_E5_ADMISSION_CONFIG or an explicit argument); the snapshot
     is validated by validate_registry_snapshot at read time and any defect
     means the input is untrusted - the gate is not assembled and every
     confirm keeps failing closed;
  b) environment assembler - the environment mapping is composed strictly
     from real sources: the verified release closure (load_verified_release),
     declared batch-provenance inputs and declared account bindings.  Keys
     with no real source are omitted, so the confirm refuses BINDING_MISMATCH
     fail-closed; nothing is ever inferred;
  c) cutoff supply - the gate cutoff supplier is the same service clock the
     paper desk runs on: the confirm-evaluation logical clock per the wiring
     contract;
  d) wiring face - wire_use_admission_if_declared(clock) is called at the
     paper-service assembly points; with no config declared it returns None
     and build_paper_service behaves byte-identically to the pre-wiring
     default (E5_GATE_UNBOUND on every plan confirm).

Default-off semantics is unbreakable by construction: an undeclared or
untrusted input never widens anything, it only keeps or restores the
fail-closed refusal.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from quanthus.p12_paper.use_admission import UseAdmissionGate
from quanthus.product_daily.recommendation.e5_use_receipt import (
    validate_registry_snapshot,
)
from quanthus.product_daily.contracts import ProductDailyError

CONFIG_ENV = "QUANTHUS_P12_E5_ADMISSION_CONFIG"
CONFIG_SCHEMA = "quanthus.p12.e5-admission-config.v1"

# Binding-dimension key groups mirroring the contract comparison table in
# e5_use_receipt._binding_dimensions.  "release" keys are re-derived from
# the verified release closure; "batch" keys are declared batch-provenance
# inputs (no production derivation exists in this tree yet - the batch
# handoff is a 22:30 dependency); "account" keys are declared deployment
# bindings; "issuance" keys are declared inputs whose derivation lives on
# the P11 issuance side of the seam.
RELEASE_KEYS = (
    "manifest_id",
    "manifest_sha256",
    "code_commit",
    "code_tree",
    "machine_policy_digest",
    "action_receipts_digest",
)
BATCH_KEYS = (
    "batch_id",
    "source_version",
    "intake_receipt_id",
    "source_closure_digest",
    "market_date",
    "p11_run_id",
    "p12_job_run_id",
    "evaluation_binding_digest",
    "decision_cutoff",
)
ACCOUNT_KEYS = (
    "account_id",
    "account_mode",
    "ledger_namespace",
)
ISSUANCE_KEYS = (
    "policy_digest",
    "candidate_rule_digest",
    "evidence_grade",
)
FIXED_KEYS = ("purpose_mode", "permitted_account_use")


class AdmissionInputError(ProductDailyError):
    """The declared admission input is unreadable or untrusted."""

    def __init__(self, detail: str):
        super().__init__("e5_admission_input_untrusted", detail)


def _fail(detail: str) -> None:
    raise AdmissionInputError(detail)


def read_admission_config(path: Path | None = None) -> dict[str, Any] | None:
    """Read the declared admission config; None when nothing is declared.

    The declaration is explicit: either an explicit path argument or the
    QUANTHUS_P12_E5_ADMISSION_CONFIG environment variable.  A declared but
    unreadable or malformed file is an untrusted input error, never a
    silent fallback.
    """
    raw = str(path) if path is not None else os.environ.get(CONFIG_ENV, "").strip()
    if not raw:
        return None
    target = Path(raw)
    try:
        doc = json.loads(target.read_bytes())
    except (OSError, ValueError) as exc:
        _fail(f"declared admission config unreadable: {exc}")
    if not isinstance(doc, dict) or doc.get("schema_version") != CONFIG_SCHEMA:
        _fail("declared admission config is not a quanthus.p12.e5-admission-config.v1 document")
    return doc


def _read_registry(path_value: Any) -> list[dict[str, Any]]:
    if not isinstance(path_value, str) or not path_value:
        _fail("registry_snapshot_path missing from the declared config")
    try:
        records = json.loads(Path(path_value).read_bytes())
    except (OSError, ValueError) as exc:
        _fail(f"registry snapshot unreadable: {exc}")
    try:
        return validate_registry_snapshot(records)
    except ProductDailyError as exc:
        _fail(f"registry snapshot fails append-only validation: {exc}")


def _read_receipt_bytes(dir_value: Any, pinned_shas: list[str]) -> dict[str, bytes]:
    if not isinstance(dir_value, str) or not dir_value:
        _fail("receipt_bytes_dir missing from the declared config")
    root = Path(dir_value)
    out: dict[str, bytes] = {}
    for sha in pinned_shas:
        # Files are named by the pinned sha with the sha256: prefix
        # sanitized; both plain-hex and sanitized-prefix layouts load.
        hexpart = sha.split(":", 1)[-1]
        candidate = None
        for name in (hexpart, hexpart + ".json", sha.replace(":", "_"), sha.replace(":", "_") + ".json"):
            probe = root / name
            if probe.is_file():
                candidate = probe
                break
        if candidate is None:
            # Pinned bytes missing: the query layer fails closed with
            # receipt_bytes_missing; the input face surfaces the same by
            # not supplying the key.
            continue
        try:
            out[sha] = candidate.read_bytes()
        except OSError:
            continue
    return out


def _read_package_original_grade(ref: Any) -> dict[str, Any] | None:
    """Round evidence-grade-wiring-dev1-succ6-r1 (S5): the E5 environment
    grade can never ride the consumer wire - decision_loader re-serialization
    carries no audit slot.  Its only truth source is the package/publish
    originals chain, so the versioned optional package_original_ref input
    pins the package original bytes by sha256 and the grade is read back
    independently from those bytes.  Missing or mismatched bytes are
    untrusted input, never a fallback to the declared slot."""
    if ref is None:
        return None
    if not isinstance(ref, Mapping):
        _fail("package_original_ref must be an object with path and sha256")
    path_value = ref.get("path")
    sha_value = ref.get("sha256")
    if not isinstance(path_value, str) or not path_value:
        _fail("package_original_ref.path missing")
    if not isinstance(sha_value, str) or not sha_value:
        _fail("package_original_ref.sha256 missing")
    try:
        raw_bytes = Path(path_value).read_bytes()
    except OSError as exc:
        _fail(f"package original unreadable: {exc}")
    import hashlib

    actual = hashlib.sha256(raw_bytes).hexdigest()
    expected = sha_value.split(":", 1)[-1]
    if actual != expected:
        _fail(
            "package original sha256 mismatch: declared " + expected
            + " actual " + actual
        )
    try:
        document = json.loads(raw_bytes)
    except ValueError as exc:
        _fail(f"package original is not valid json: {exc}")
    if not isinstance(document, dict):
        _fail("package original must be a json object")
    grades = set()
    sets = document.get("decision_sets")
    if isinstance(sets, list):
        for item in sets:
            if isinstance(item, dict):
                audit = item.get("audit")
                if isinstance(audit, dict) and isinstance(audit.get("evidence_grade"), str):
                    grades.add(audit["evidence_grade"])
    if not grades and isinstance(document.get("audit"), dict):
        grade = document["audit"].get("evidence_grade")
        if isinstance(grade, str):
            grades.add(grade)
    if len(grades) != 1:
        _fail(
            "package original must carry exactly one audit evidence grade; "
            "found " + str(sorted(grades))
        )
    return {
        "grade": next(iter(grades)),
        "path": path_value,
        "sha256": "sha256:" + actual,
    }


def read_admission_inputs(config: Mapping[str, Any]) -> dict[str, Any]:
    """Read and validate every declared input.  Any defect raises
    AdmissionInputError - an untrusted input never produces a gate."""
    records = _read_registry(config.get("registry_snapshot_path"))
    pinned = sorted({r["receipt_sha256"] for r in records if r.get("record_type") == "register"})
    receipt_bytes = _read_receipt_bytes(config.get("receipt_bytes_dir"), pinned)
    batch = config.get("batch_provenance")
    if not isinstance(batch, Mapping):
        _fail("batch_provenance missing from the declared config")
    account = config.get("account")
    if not isinstance(account, Mapping):
        _fail("account bindings missing from the declared config")
    manifest_id = config.get("manifest_id")
    if not isinstance(manifest_id, str) or not manifest_id:
        _fail("manifest_id missing from the declared config")
    issuance = dict(config.get("issuance_digests") or {})
    original_grade = _read_package_original_grade(config.get("package_original_ref"))
    if original_grade is not None:
        declared_grade = issuance.get("evidence_grade")
        if declared_grade is not None and declared_grade != original_grade["grade"]:
            _fail(
                "declared issuance evidence_grade " + str(declared_grade)
                + " contradicts the independently read package original grade "
                + original_grade["grade"] + "; a declared slot never overrides "
                "the original chain"
            )
    return {
        "registry_records": records,
        "receipt_bytes_by_sha": receipt_bytes,
        "batch_provenance": dict(batch),
        "account": dict(account),
        "manifest_id": manifest_id,
        "project_root": config.get("project_root"),
        "purpose_mode": config.get("purpose_mode", "formal_daily"),
        "permitted_account_use": config.get("permitted_account_use", "personal_simulation"),
        "issuance_digests": issuance,
        "package_original_grade": original_grade,
    }


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def release_environment_facts(verified, project_root: Path) -> dict[str, Any]:
    """Re-derive the release binding facts from the verified release closure.

    manifest_sha256 and the two binding digests are recomputed from file
    bytes rather than copied out of the manifest, so a swapped manifest or
    binding file cannot impersonate itself.  load_verified_release has
    already verified the full closure; this layer independently recomputes
    the values the receipt will be compared against.
    """
    registration = verified.registration
    manifest = verified.manifest
    bindings = manifest["release_bindings"]
    facts: dict[str, Any] = {
        "manifest_id": manifest["manifest_id"],
        "manifest_sha256": _sha256_file(project_root / registration["manifest_path"]),
        "machine_policy_digest": _sha256_file(project_root / bindings["machine_policy"]["path"]),
        "action_receipts_digest": _sha256_file(project_root / bindings["action_receipts"]["path"]),
    }
    consumer = json.loads((project_root / bindings["consumer"]["path"]).read_bytes())
    facts["consumer_pin_sha256"] = bindings["consumer"]["sha256"]
    facts["consumer_source_commit"] = consumer.get("source_commit")
    facts["consumer_source_tree"] = consumer.get("source_tree")
    # The code identity is re-read from the verified manifest object - the
    # contract surface the release pins after full closure verification.
    facts["code_commit"] = manifest["code_entry"]["code_commit"]
    facts["code_tree"] = manifest["code_entry"]["code_tree"]
    return facts


def build_admission_environment(
    *,
    inputs: Mapping[str, Any],
    verified,
    project_root: Path,
    action: str,
) -> dict[str, Any]:
    """Compose the environment mapping strictly from real sources.

    Keys with no real source are omitted; the confirm then refuses
    BINDING_MISMATCH fail-closed, per the contract rule that unverifiable
    keys fail closed and nothing is ever inferred.  The action argument is
    the independently known action being evaluated (the query action).
    """
    env: dict[str, Any] = release_environment_facts(verified, project_root)
    batch = inputs["batch_provenance"]
    for key in BATCH_KEYS:
        value = batch.get(key)
        if value is not None:
            env[key] = value
    account = inputs["account"]
    for key in ACCOUNT_KEYS:
        value = account.get(key)
        if value is not None:
            env[key] = value
    for key in ISSUANCE_KEYS:
        value = inputs["issuance_digests"].get(key)
        if value is not None:
            env[key] = value
    original_grade = inputs.get("package_original_grade")
    if original_grade is not None:
        # The environment grade binds the independently read package original,
        # never the declared issuance slot - S5: the grade truth source is the
        # producer-side original chain because the consumer wire carries no
        # audit slot.  The source is recorded so the comparison evidence can
        # distinguish original-readback from declared input.
        env["evidence_grade"] = original_grade["grade"]
        env["evidence_grade_source"] = "package_original_readback"
    elif inputs["issuance_digests"].get("evidence_grade") is not None:
        env["evidence_grade_source"] = "declared_issuance_slot"
    env["purpose_mode"] = inputs["purpose_mode"]
    env["permitted_account_use"] = inputs["permitted_account_use"]
    env["action"] = action
    return env


class ActionScopedAdmissionGate:
    """Evaluate admissions with the environment assembled per query action.

    The gate contract takes a zero-argument environment builder while the
    action dimension is the independently known action being evaluated.
    This adapter builds the environment for the exact action of each
    evaluation and constructs the underlying UseAdmissionGate per call -
    the gate is stateless, so re-construction is cheap and carries no
    caching drift.  PaperAccount.submit only requires an evaluate method
    with this signature.
    """

    def __init__(
        self,
        *,
        inputs: Mapping[str, Any],
        verified,
        project_root: Path,
        cutoff: Callable[[], datetime],
    ) -> None:
        self._inputs = inputs
        self._verified = verified
        self._project_root = project_root
        self._cutoff = cutoff

    def evaluate(self, *, action: str, account_id: str):
        environment = build_admission_environment(
            inputs=self._inputs,
            verified=self._verified,
            project_root=self._project_root,
            action=action,
        )
        gate = UseAdmissionGate(
            registry_records=self._inputs["registry_records"],
            receipt_bytes_by_sha=self._inputs["receipt_bytes_by_sha"],
            environment=environment,
            cutoff=self._cutoff,
            purpose_mode=self._inputs["purpose_mode"],
        )
        return gate.evaluate(action=action, account_id=account_id)

    def admits(self, *, action: str, account_id: str) -> bool:
        from quanthus.product_daily.recommendation.e5_use_receipt import OUTCOME_ADMITTED

        return self.evaluate(action=action, account_id=account_id).status == OUTCOME_ADMITTED


def assemble_admission_gate(
    config: Mapping[str, Any],
    *,
    cutoff: Callable[[], datetime],
) -> ActionScopedAdmissionGate:
    """Assemble the gate from a validated config; raises AdmissionInputError
    on any untrusted input."""
    inputs = read_admission_inputs(config)
    from quanthus.product_daily.recommendation.release_contract import (
        load_verified_release,
    )

    root_value = inputs.get("project_root")
    project_root = Path(root_value).resolve() if root_value else Path.cwd().resolve()
    verified = load_verified_release(project_root, inputs["manifest_id"])
    return ActionScopedAdmissionGate(
        inputs=inputs,
        verified=verified,
        project_root=project_root,
        cutoff=cutoff,
    )


def wire_use_admission_if_declared(
    clock: Callable[[], datetime],
    *,
    config_path: Path | None = None,
) -> ActionScopedAdmissionGate | None:
    """The wiring face: build the admission gate when one is declared.

    Returns None when nothing is declared (the default-off deployment) or
    when the declared input is untrusted - the paper service then keeps its
    byte-identical fail-closed behavior.  An untrusted declaration is never
    silently widened: an operator who declared a broken input still sees
    every confirm refused, the same terminal behavior with zero ambiguity
    of effect.
    """
    try:
        config = read_admission_config(config_path)
    except AdmissionInputError:
        return None
    if config is None:
        return None
    try:
        return assemble_admission_gate(config, cutoff=clock)
    except (AdmissionInputError, ProductDailyError, OSError, ValueError, KeyError):
        return None


__all__ = [
    "CONFIG_ENV",
    "CONFIG_SCHEMA",
    "AdmissionInputError",
    "ActionScopedAdmissionGate",
    "assemble_admission_gate",
    "build_admission_environment",
    "read_admission_config",
    "read_admission_inputs",
    "release_environment_facts",
    "wire_use_admission_if_declared",
]
