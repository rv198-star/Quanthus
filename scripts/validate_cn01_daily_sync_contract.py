#!/usr/bin/env python3
"""Offline static validation of the CN01 daily sync contract files (#788).

Reads only the repository. Never touches nodes, timers, CURRENT pointers or
production entrypoints. Exits nonzero and prints one JSON error list when any
rule fails; otherwise prints a JSON summary and exits zero.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEDULE = ROOT / "config" / "schedules" / "cn01_daily_sync.v1.json"
PIPELINE = ROOT / "config" / "pipelines" / "cn01_daily_publish.v1.json"
SCHEMAS = ROOT / "config" / "schemas" / "cn01-daily-sync.v1.json"
DOC = ROOT / "docs" / "contracts" / "cn01-daily-sync-contract.v1.md"
SERVICE_TEMPLATE = ROOT / "ops" / "systemd" / "quanthus-cn01-daily-sync@.service.example"
TIMER_TEMPLATE = ROOT / "ops" / "systemd" / "quanthus-cn01-daily-sync.timer.example"
REVISION = "cn01-daily-sync-contract-20261204-v1"
TARGETS = ["oci_us_daily_sync", "s3_daily_backup", "gdrive_daily_backup", "daily_delivery_mail"]
UNFROZEN_S3 = ["bucket", "endpoint", "region", "encryption", "credential_ref"]
VERIFICATION_FIELDS = ["method", "manifest_sha256_match", "files_verified", "bytes_verified", "verified_at", "passed"]
PLACEHOLDER_TOKENS = ("replace-with", "TODO", "FIXME", "changeme", "xxx", "<bucket>")


def _load(path: Path, errors: list[str]) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"{path.relative_to(ROOT)}: unparseable JSON: {exc}")
        return None


def validate(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    schedule = _load(root / SCHEDULE.relative_to(ROOT), errors)
    pipeline = _load(root / PIPELINE.relative_to(ROOT), errors)
    schemas = _load(root / SCHEMAS.relative_to(ROOT), errors)
    if not all(isinstance(doc, dict) for doc in (schedule, pipeline, schemas)):
        return errors
    assert isinstance(schedule, dict) and isinstance(pipeline, dict) and isinstance(schemas, dict)

    for name, doc in (("schedule", schedule), ("pipeline", pipeline)):
        if doc.get("activation_mode") != "contract_only":
            errors.append(f"{name}: activation_mode must be contract_only")
        if doc.get("contract_revision") != REVISION:
            errors.append(f"{name}: contract_revision must be {REVISION}")

    if schedule.get("schema") != "cn01-daily-sync-schedule.v1":
        errors.append("schedule: unexpected schema id")
    if pipeline.get("schema") != "cn01-daily-publish-contract.v1":
        errors.append("pipeline: unexpected schema id")
    if schemas.get("schema") != "cn01-daily-sync-schemas.v1":
        errors.append("schemas: unexpected schema id")

    job = schedule.get("job", {})
    if job.get("targets") != TARGETS:
        errors.append(f"schedule: job.targets must be exactly {TARGETS}")
    for target in TARGETS:
        if target not in job.get("child_unit_id_templates", {}):
            errors.append(f"schedule: missing child unit template for {target}")
    if "derivation" not in job or "second business state ledger" not in str(job.get("derivation")):
        errors.append("schedule: job derivation must state receipts-only parent derivation")
    boundaries = schedule.get("activation_boundaries", {})
    for key in (
        "no_production_timer_changes",
        "no_current_pointer_changes",
        "no_node_changes",
        "no_production_sync_entrypoint_changes",
        "no_real_lease_written",
        "no_job_started",
    ):
        if boundaries.get(key) is not True:
            errors.append(f"schedule: activation_boundaries.{key} must be true")
    if schedule.get("lease", {}).get("no_real_lease_written_in_this_revision") is not True:
        errors.append("schedule: lease must record that no real lease is written")
    if schedule.get("timezone") != "Asia/Shanghai":
        errors.append("schedule: timezone must be Asia/Shanghai")

    targets = pipeline.get("targets", {})
    if sorted(targets) != sorted(TARGETS):
        errors.append(f"pipeline: targets must be exactly {TARGETS}")
    s3 = targets.get("s3_daily_backup", {})
    unfrozen = s3.get("unfrozen", {})
    for field in UNFROZEN_S3:
        if field not in unfrozen:
            errors.append(f"pipeline: s3 unfrozen.{field} missing")
        elif unfrozen[field] is not None:
            errors.append(f"pipeline: s3 unfrozen.{field} must be null, not a placeholder or guess")
    serialized_s3 = json.dumps({k: v for k, v in s3.items() if k != "observed_example"}, ensure_ascii=True).lower()
    for token in PLACEHOLDER_TOKENS:
        if token.lower() in serialized_s3:
            errors.append(f"pipeline: s3 target contains placeholder token {token!r}")
    if s3.get("archive_root") != "backups/quanthus-daily/":
        errors.append("pipeline: s3 archive_root must be backups/quanthus-daily/")
    key_template = s3.get("object_key_template", "")
    if not key_template.startswith("backups/quanthus-daily/<yyyy_mm>/<market_date>/"):
        errors.append("pipeline: s3 object key template must keep the YYYY-MM/YYYY-MM-DD hierarchy")
    if key_template != "backups/quanthus-daily/<yyyy_mm>/<market_date>/<release-artifact>":
        errors.append("pipeline: s3 object key template differs from the frozen hierarchy template")
    if "manifest-sha" in key_template:
        errors.append("pipeline: flat manifest-sha key layouts are forbidden")

    gdrive = targets.get("gdrive_daily_backup", {})
    if gdrive.get("enabled") is not False or gdrive.get("activation_mode") != "passive_readonly":
        errors.append("pipeline: gdrive target must be disabled/passive_readonly")
    if gdrive.get("blocked_reason") != "BLOCKED_EXTERNAL_CAPACITY":
        errors.append("pipeline: gdrive blocked_reason must be BLOCKED_EXTERNAL_CAPACITY")

    oci = targets.get("oci_us_daily_sync", {})
    if oci.get("deployment_status") != "separate_project_not_deployed":
        errors.append("pipeline: oci deployment_status must be separate_project_not_deployed")
    if oci.get("verification_interface", {}).get("required_fields") != VERIFICATION_FIELDS:
        errors.append(f"pipeline: oci verification required_fields must be {VERIFICATION_FIELDS}")

    mail = targets.get("daily_delivery_mail", {})
    states = mail.get("states", {})
    for state in ("submitted_unverified", "delivered", "failed"):
        if state not in states:
            errors.append(f"pipeline: mail states must separate {state}")

    definitions = schemas.get("definitions", {})
    for name in ("job", "target_receipt", "transport_receipt", "deployment_receipt", "input_markers"):
        if name not in definitions:
            errors.append(f"schemas: missing definition {name}")
    receipt = definitions.get("target_receipt", {})
    verification = receipt.get("fields", {}).get("verification", {})
    if verification.get("required_fields") != VERIFICATION_FIELDS:
        errors.append("schemas: target receipt verification fields diverge from pipeline")
    job_def = definitions.get("job", {})
    if "not_a_ledger" not in job_def.get("required", []):
        errors.append("schemas: JOB.json must require the not_a_ledger marker")

    try:
        doc_text = (root / DOC.relative_to(ROOT)).read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"docs contract unreadable: {exc}")
    else:
        for needle in (
            REVISION,
            "BLOCKED_EXTERNAL_CAPACITY",
            "submitted_unverified",
            "backups/quanthus-daily/",
            "2026-12-03T093003967756Z.tar.zst",
            "astock-evidence-sync.timer",
            "mail-only retry",
            "config_unfrozen",
            "operator_reported_node_facts_not_repo_verified",
        ):
            if needle not in doc_text:
                errors.append(f"docs contract missing required passage: {needle}")

    object_example = s3.get("observed_example", {}).get("object_example", "")
    if object_example != "/data/rustfs/backups/quanthus-daily/2026-12/2026-12-03/2026-12-03T093003967756Z.tar.zst":
        errors.append("pipeline: s3 observed example must be the exact operator-reported path")

    for path in (SERVICE_TEMPLATE, TIMER_TEMPLATE):
        relative = path.relative_to(ROOT)
        try:
            text = (root / relative).read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"systemd template unreadable: {relative}: {exc}")
            continue
        if REVISION not in text:
            errors.append(f"systemd template must pin the contract revision: {relative}")
        if "deployment receipt" not in text and "rendered_sha256" not in text:
            errors.append(f"systemd template must reference the deployment receipt binding: {relative}")
        if "ConditionPathExists=/etc/quanthus/cn01-daily-sync-enabled" not in text:
            errors.append(f"systemd template must carry the disabled-by-default gate: {relative}")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("OnCalendar"):
                errors.append(f"systemd template must not carry an active OnCalendar in contract_only: {relative}")
            if stripped.startswith("ExecStart") and "/bin/false" not in stripped:
                errors.append(f"systemd template ExecStart must stay inert in contract_only: {relative}")

    return errors


def main() -> int:
    errors = validate()
    print(json.dumps({"contract_revision": REVISION, "errors": errors, "status": "pass" if not errors else "fail"}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
