"""Versioned task registry for the read-only ops view.

The registry is the Owner-confirmed static contract: stable task identity,
exactly one execution authority per task kind, the trigger source, the
business receipt owner, expectations (protected/scheduled windows), resource
contracts and read-only control seam entries. It is data, not code: the
projection never invents authority assignments that are not registered here.

Validation is fail-closed. An invalid registry must stop the projection build,
because rendering a wrong authority mapping is worse than rendering nothing.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from quanthus.scheduler.opsview.capture import parse_timestamp

REGISTRY_SCHEMA_VERSION = "scheduler-ops-registry.v1"

CATEGORIES = {"A", "B", "C", "D", "E", "F", "G"}

IDENTITY_SHAPES = {"business_obligation", "service_continuity", "window_only", "attempt_only"}

EXECUTION_AUTHORITIES = {
    "systemd_cron",
    "manual_owner",
    "platform_kernel_pg",
    "prefect",
    "oci_manual",
    "external_project",
}

# Authority assignments that may never appear together. Prefect is a candidate
# batch-orchestration plane for explicitly registered category-B task kinds
# only; it must not take over A/C/D/E or Platform Kernel.
FORBIDDEN_PREFECT_CATEGORIES = {"A", "C", "D", "E", "F", "G"}

BUSINESS_OUTCOMES = {"COMPLETE_ON_TIME", "COMPLETE_LATE", "RETRY_WAIT", "BLOCKED", "WAIVED"}


class RegistryValidationError(ValueError):
    """Raised when the task registry violates the authority contract."""


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegistryValidationError(field + " must be a non-empty string")
    return value


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RegistryValidationError(field + " must be a string or null")
    return value


def _optional_number(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RegistryValidationError(field + " must be a number or null")
    return float(value)


def _require_list_of_text(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise RegistryValidationError(field + " must be a list of strings")
    return list(value)


def _validate_window_entry(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RegistryValidationError(field + " must be an object")
    start_raw = value.get("start")
    end_raw = value.get("end")
    start = parse_timestamp(start_raw, field + ".start")
    end = parse_timestamp(end_raw, field + ".end")
    if start is None or end is None:
        raise RegistryValidationError(field + " requires start and end timestamps")
    if end < start:
        raise RegistryValidationError(field + " end precedes start")
    kind = value.get("kind", "protected")
    if kind not in {"protected", "scheduled", "owner_approved"}:
        raise RegistryValidationError(
            field + ".kind must be protected, scheduled or owner_approved"
        )
    return {
        "kind": kind,
        "start": start_raw,
        "end": end_raw,
        "note": _optional_text(value.get("note"), field + ".note"),
    }


def _validate_control_entry(value: Any, field: str) -> dict[str, Any]:
    """A control seam entry is display-only metadata. It names which authority
    owns the action and which preconditions are required; it never carries an
    executable endpoint."""
    if not isinstance(value, Mapping):
        raise RegistryValidationError(field + " must be an object")
    return {
        "action_id": _require_text(value.get("action_id"), field + ".action_id"),
        "label": _require_text(value.get("label"), field + ".label"),
        "authority": _require_text(value.get("authority"), field + ".authority"),
        "surface": _optional_text(value.get("surface"), field + ".surface"),
        "prerequisites": _require_list_of_text(
            value.get("prerequisites", []), field + ".prerequisites"
        ),
        "write_enabled": False,
        "note": _optional_text(value.get("note"), field + ".note"),
    }


def _validate_obligation_entry(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RegistryValidationError(field + " must be an object")
    obligation_id = _require_text(value.get("obligation_id"), field + ".obligation_id")
    deadline_raw = value.get("completion_deadline_at")
    deadline = parse_timestamp(deadline_raw, field + ".completion_deadline_at")
    if deadline_raw is not None and deadline is None:
        raise RegistryValidationError(field + ".completion_deadline_at is invalid")
    hard_cutoff_raw = value.get("hard_cutoff_at")
    parse_timestamp(hard_cutoff_raw, field + ".hard_cutoff_at")
    knowledge_cutoff_raw = value.get("knowledge_cutoff")
    parse_timestamp(knowledge_cutoff_raw, field + ".knowledge_cutoff")
    return {
        "obligation_id": obligation_id,
        "business_date": _optional_text(value.get("business_date"), field + ".business_date"),
        "output_identity": _require_text(value.get("output_identity"), field + ".output_identity"),
        "schedule_slot": _optional_text(value.get("schedule_slot"), field + ".schedule_slot"),
        "completion_deadline_at": deadline_raw,
        "hard_cutoff_at": hard_cutoff_raw,
        "knowledge_cutoff": knowledge_cutoff_raw,
        "is_backfill": bool(value.get("is_backfill", False)),
        "is_rerun": bool(value.get("is_rerun", False)),
        "business_admission_epoch": value.get("business_admission_epoch")
        if isinstance(value.get("business_admission_epoch"), int)
        else None,
        "idempotency_key": _require_text(value.get("idempotency_key"), field + ".idempotency_key"),
        "input_manifest_sha256": _optional_text(
            value.get("input_manifest_sha256"), field + ".input_manifest_sha256"
        ),
        "code_revision": _optional_text(value.get("code_revision"), field + ".code_revision"),
        "config_revision": _optional_text(value.get("config_revision"), field + ".config_revision"),
        "note": _optional_text(value.get("note"), field + ".note"),
    }


def validate_task_entry(value: Any, location: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RegistryValidationError(location + ": task entry must be an object")
    def field(name: str) -> str:
        return location + "." + name
    task_id = _require_text(value.get("task_id"), field("task_id"))
    task_kind = _require_text(value.get("task_kind"), field("task_kind"))
    category = value.get("category")
    if category not in CATEGORIES:
        raise RegistryValidationError(
            field("category") + " must be one of " + repr(sorted(CATEGORIES))
        )
    identity_shape = value.get("identity_shape")
    if identity_shape not in IDENTITY_SHAPES:
        raise RegistryValidationError(
            field("identity_shape") + " must be one of " + repr(sorted(IDENTITY_SHAPES))
        )
    authority = value.get("authority")
    if not isinstance(authority, Mapping):
        raise RegistryValidationError(field("authority") + " must be an object")
    execution_authority = _require_text(
        authority.get("execution_authority"), field("authority.execution_authority")
    )
    if execution_authority not in EXECUTION_AUTHORITIES:
        raise RegistryValidationError(
            field("authority.execution_authority")
            + " must be one of "
            + repr(sorted(EXECUTION_AUTHORITIES))
        )
    if execution_authority == "prefect" and category in FORBIDDEN_PREFECT_CATEGORIES:
        raise RegistryValidationError(
            field("authority.execution_authority")
            + ": prefect must not own category "
            + category
            + " tasks (A/C/D/E/F and Platform Kernel are excluded)",
        )
    queue_authority = _require_text(
        authority.get("queue_authority"), field("authority.queue_authority")
    )
    worker_authority = _require_text(
        authority.get("worker_authority"), field("authority.worker_authority")
    )
    trigger_source = _require_text(
        authority.get("trigger_source"), field("authority.trigger_source")
    )
    business_receipt_owner = _require_text(
        authority.get("business_receipt_owner"), field("authority.business_receipt_owner")
    )

    expectations = value.get("expectations", {})
    if not isinstance(expectations, Mapping):
        raise RegistryValidationError(field("expectations") + " must be an object")
    windows = [
        _validate_window_entry(item, field("expectations.windows") + "[" + str(index) + "]")
        for index, item in enumerate(expectations.get("windows", []))
    ]

    obligations = [
        _validate_obligation_entry(item, field("obligations") + "[" + str(index) + "]")
        for index, item in enumerate(value.get("obligations", []))
    ]
    obligation_ids = [item["obligation_id"] for item in obligations]
    if len(set(obligation_ids)) != len(obligation_ids):
        raise RegistryValidationError(field("obligations") + " contains duplicate obligation_id")
    if identity_shape == "business_obligation" and category in {"A", "B"} and not obligations:
        raise RegistryValidationError(
            field("obligations")
            + ": business_obligation tasks must register at least one obligation"
        )

    control_entries = [
        _validate_control_entry(item, field("control") + "[" + str(index) + "]")
        for index, item in enumerate(value.get("control", []))
    ]
    for entry in control_entries:
        if entry["write_enabled"] is not False:
            raise RegistryValidationError(
                field("control") + ": write_enabled must stay false in v1"
            )

    resource_contract = value.get("resource_contract", {})
    if not isinstance(resource_contract, Mapping):
        raise RegistryValidationError(field("resource_contract") + " must be an object")

    return {
        "task_id": task_id,
        "task_kind": task_kind,
        "display_name": _require_text(value.get("display_name"), field("display_name")),
        "category": category,
        "identity_shape": identity_shape,
        "node": _require_text(value.get("node"), field("node")),
        "output_identity": _optional_text(value.get("output_identity"), field("output_identity")),
        "authority": {
            "execution_authority": execution_authority,
            "queue_authority": queue_authority,
            "worker_authority": worker_authority,
            "trigger_source": trigger_source,
            "business_receipt_owner": business_receipt_owner,
        },
        "entrypoint": _optional_text(value.get("entrypoint"), field("entrypoint")),
        "resource_class": _optional_text(value.get("resource_class"), field("resource_class"))
        or "default",
        "resource_contract": {
            "memory_max_bytes": _optional_number(
                resource_contract.get("memory_max_bytes"),
                field("resource_contract.memory_max_bytes"),
            ),
            "cpu_quota_percent": _optional_number(
                resource_contract.get("cpu_quota_percent"),
                field("resource_contract.cpu_quota_percent"),
            ),
            "disk_floor_bytes": _optional_number(
                resource_contract.get("disk_floor_bytes"),
                field("resource_contract.disk_floor_bytes"),
            ),
        },
        "conflict_groups": _require_list_of_text(
            value.get("conflict_groups", []), field("conflict_groups")
        ),
        "mutex_groups": _require_list_of_text(value.get("mutex_groups", []), field("mutex_groups")),
        "expectations": {
            "windows": windows,
            "timezone": _optional_text(expectations.get("timezone"), field("expectations.timezone"))
            or "Asia/Shanghai",
        },
        "obligations": obligations,
        "control": control_entries,
        "freshness_policy_id": _optional_text(
            value.get("freshness_policy_id"), field("freshness_policy_id")
        )
        or "default",
        "receipt_grace_sec": value.get("receipt_grace_sec")
        if isinstance(value.get("receipt_grace_sec"), int)
        else None,
        "unverified_fields": _require_list_of_text(
            value.get("unverified_fields", []), field("unverified_fields")
        ),
        "note": _optional_text(value.get("note"), field("note")),
    }


def validate_registry(payload: Mapping[str, Any], location: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise RegistryValidationError(location + ": registry must be a JSON object")
    schema = payload.get("schema_version")
    if schema != REGISTRY_SCHEMA_VERSION:
        raise RegistryValidationError(
            location
            + ": schema_version must be "
            + repr(REGISTRY_SCHEMA_VERSION)
            + ", got "
            + repr(schema)
        )
    tasks_raw = payload.get("tasks")
    if not isinstance(tasks_raw, list) or not tasks_raw:
        raise RegistryValidationError(location + ": tasks must be a non-empty list")
    tasks = [
        validate_task_entry(item, location + ".tasks[" + str(index) + "]")
        for index, item in enumerate(tasks_raw)
    ]

    task_ids = [task["task_id"] for task in tasks]
    if len(set(task_ids)) != len(task_ids):
        raise RegistryValidationError(location + ": duplicate task_id in registry")

    # G2 hard gate: one task_kind binds exactly one execution authority, trigger
    # source and receipt owner. Two entries for the same kind must agree exactly.
    kind_bindings: dict[str, tuple[str, str, str]] = {}
    for task in tasks:
        binding = (
            task["authority"]["execution_authority"],
            task["authority"]["trigger_source"],
            task["authority"]["business_receipt_owner"],
        )
        existing = kind_bindings.get(task["task_kind"])
        if existing is not None and existing != binding:
            raise RegistryValidationError(
                location
                + ": task_kind "
                + task["task_kind"]
                + " binds conflicting authorities: "
                + repr(existing)
                + " vs "
                + repr(binding),
            )
        kind_bindings[task["task_kind"]] = binding

    freshness_policies = payload.get("freshness_policies")
    if not isinstance(freshness_policies, Mapping) or not freshness_policies:
        raise RegistryValidationError(location + ": freshness_policies must be a non-empty object")
    normalized_policies: dict[str, dict[str, Any]] = {}
    for policy_id, policy in freshness_policies.items():
        if not isinstance(policy, Mapping):
            raise RegistryValidationError(
                location + ": freshness policy " + str(policy_id) + " must be an object"
            )
        normalized_policies[str(policy_id)] = {
            "fresh_sec": policy.get("fresh_sec", 60),
            "stale_sec": policy.get("stale_sec", 180),
            "receipt_grace_sec": policy.get("receipt_grace_sec", 1800),
        }
    for task in tasks:
        if task["freshness_policy_id"] not in normalized_policies:
            raise RegistryValidationError(
                location
                + ": task "
                + task["task_id"]
                + " references unknown freshness_policy_id "
                + task["freshness_policy_id"],
            )

    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "registry_revision": _require_text(
            payload.get("registry_revision"), location + ".registry_revision"
        ),
        "issued_at": _require_text(payload.get("issued_at"), location + ".issued_at"),
        "freshness_policies": normalized_policies,
        "tasks": tasks,
    }


def load_registry(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistryValidationError(str(path) + ": unreadable registry: " + str(exc)) from exc
    return validate_registry(payload, str(path))


def index_tasks(registry: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {task["task_id"]: task for task in registry["tasks"]}
