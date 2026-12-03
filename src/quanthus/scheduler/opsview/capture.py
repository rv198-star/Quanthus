"""Read-only capture envelope and fact validation for the scheduler ops view.

A capture is a JSON document produced by a read-only collector on (or copied
from) an execution-authority node. The ops view never contacts nodes itself;
it ingests capture bundles that already exist on local disk. Facts use a
discriminated union keyed on fact_type. Every fact carries stable identity
keys so the projection can join them without guessing from names,
timestamps, or log text.

This module validates structure only. It never fabricates missing facts:
a collector that cannot read its authority reports collector_status=error
(or stale) and zero facts, which the projection renders as UNVERIFIED.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

UTC = dt.timezone.utc

CAPTURE_SCHEMA_VERSION = "scheduler-ops-capture.v1"
PROJECTION_SCHEMA_VERSION = "scheduler-ops-projection.v1"

FACT_TYPES = {
    "attempt",
    "receipt",
    "alert",
    "resource_obs",
    "lock",
    "window",
    "timer",
    "cron_entry",
    "dispatch_intent",
}

SOURCE_TYPES = {
    "systemd_timers",
    "crontab",
    "kernel_pg",
    "receipt_tree",
    "manual_lease",
    "prefect_api",
    "dispatch_intent_store",
    "resource_probe",
    "alert_inbox",
    "window_register",
}

COLLECTOR_STATUSES = {"ok", "stale", "error", "unavailable"}

PLATFORM_STATUSES = {
    "QUEUED",
    "SCHEDULED",
    "PENDING",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "CRASHED",
    "CANCELLED",
}

INTENT_STATES = {
    "READY",
    "SUBMITTING",
    "SUBMITTED",
    "UNKNOWN",
    "CANCEL_REQUESTED",
    "RECONCILED",
}


class CaptureValidationError(ValueError):
    """Raised when a capture envelope or fact violates the schema."""


def parse_timestamp(value: Any, field: str) -> dt.datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CaptureValidationError(field + " must be an ISO-8601 string or null")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CaptureValidationError(
            field + " is not a valid ISO-8601 timestamp: " + repr(value)
        ) from exc
    if parsed.tzinfo is None:
        raise CaptureValidationError(field + " must include a timezone: " + repr(value))
    return parsed.astimezone(UTC)


def format_timestamp(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureValidationError(field + " must be a non-empty string")
    return value


def _require_timestamp(value: Any, field: str) -> dt.datetime:
    parsed = parse_timestamp(value, field)
    if parsed is None:
        raise CaptureValidationError(field + " is required")
    return parsed


def _optional_number(value: Any, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaptureValidationError(field + " must be a number or null")
    return float(value)


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CaptureValidationError(field + " must be a string or null")
    return value


def _optional_bool(value: Any, field: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise CaptureValidationError(field + " must be a boolean or null")
    return value


def _optional_dict(value: Any, field: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise CaptureValidationError(field + " must be an object or null")
    return dict(value)


def _optional_list(value: Any, field: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CaptureValidationError(field + " must be a list of strings or null")
    return list(value)


def validate_envelope(payload: Mapping[str, Any], location: str) -> dict[str, Any]:
    """Validate a capture envelope and return a normalized copy."""
    if not isinstance(payload, Mapping):
        raise CaptureValidationError(location + ": capture must be a JSON object")
    schema = payload.get("schema_version")
    if schema != CAPTURE_SCHEMA_VERSION:
        raise CaptureValidationError(
            location
            + ": schema_version must be "
            + repr(CAPTURE_SCHEMA_VERSION)
            + ", got "
            + repr(schema)
        )
    source = payload.get("source")
    if not isinstance(source, Mapping):
        raise CaptureValidationError(location + ": source must be an object")
    source_type = source.get("source_type")
    if source_type not in SOURCE_TYPES:
        raise CaptureValidationError(
            location + ": source.source_type must be one of " + repr(sorted(SOURCE_TYPES))
        )
    source_id = _require_text(source.get("source_id"), location + ": source.source_id")
    node = _require_text(source.get("node"), location + ": source.node")
    collector_status = source.get("collector_status", "ok")
    if collector_status not in COLLECTOR_STATUSES:
        raise CaptureValidationError(
            location
            + ": source.collector_status must be one of "
            + repr(sorted(COLLECTOR_STATUSES))
        )
    observed_at = _require_timestamp(source.get("observed_at"), location + ": source.observed_at")
    facts = payload.get("facts", [])
    if not isinstance(facts, list):
        raise CaptureValidationError(location + ": facts must be a list")
    normalized_facts = [
        validate_fact(fact, location + ": facts[" + str(index) + "]")
        for index, fact in enumerate(facts)
    ]
    return {
        "schema_version": CAPTURE_SCHEMA_VERSION,
        "source": {
            "source_id": source_id,
            "source_type": source_type,
            "node": node,
            "authority": _optional_text(source.get("authority"), location + ": source.authority"),
            "collector_status": collector_status,
            "collector_detail": _optional_text(
                source.get("collector_detail"), location + ": source.collector_detail"
            ),
            "observed_at": format_timestamp(observed_at),
            "source_revision": _optional_text(
                source.get("source_revision"), location + ": source.source_revision"
            ),
            "capture_path": _optional_text(
                source.get("capture_path"), location + ": source.capture_path"
            ),
            "freshness_policy_id": _optional_text(
                source.get("freshness_policy_id"), location + ": source.freshness_policy_id"
            ),
        },
        "facts": normalized_facts,
    }


def validate_fact(fact: Any, location: str) -> dict[str, Any]:
    if not isinstance(fact, Mapping):
        raise CaptureValidationError(location + ": fact must be an object")
    fact_type = fact.get("fact_type")
    if fact_type not in FACT_TYPES:
        raise CaptureValidationError(
            location
            + ": fact_type must be one of "
            + repr(sorted(FACT_TYPES))
            + ", got "
            + repr(fact_type)
        )
    validator = _FACT_VALIDATORS[fact_type]
    return validator(fact, location)


def _validate_attempt(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    platform_status = fact.get("platform_status")
    if platform_status not in PLATFORM_STATUSES:
        raise CaptureValidationError(
            location + ": platform_status must be one of " + repr(sorted(PLATFORM_STATUSES))
        )
    started_at = parse_timestamp(fact.get("started_at"), location + ": started_at")
    ended_at = parse_timestamp(fact.get("ended_at"), location + ": ended_at")
    if started_at is not None and ended_at is not None and ended_at < started_at:
        raise CaptureValidationError(location + ": ended_at precedes started_at")
    return {
        "fact_type": "attempt",
        "attempt_id": _require_text(fact.get("attempt_id"), location + ": attempt_id"),
        "task_id": _require_text(fact.get("task_id"), location + ": task_id"),
        "obligation_id": _optional_text(fact.get("obligation_id"), location + ": obligation_id"),
        "idempotency_key": _optional_text(
            fact.get("idempotency_key"), location + ": idempotency_key"
        ),
        "platform_run_ref": _optional_text(
            fact.get("platform_run_ref"), location + ": platform_run_ref"
        ),
        "dispatch_intent_id": _optional_text(
            fact.get("dispatch_intent_id"), location + ": dispatch_intent_id"
        ),
        "authority": _require_text(fact.get("authority"), location + ": authority"),
        "platform_status": platform_status,
        "started_at": format_timestamp(started_at),
        "ended_at": format_timestamp(ended_at),
        "node": _require_text(fact.get("node"), location + ": node"),
        "host_detail": _optional_text(fact.get("host_detail"), location + ": host_detail"),
        "cgroup_path": _optional_text(fact.get("cgroup_path"), location + ": cgroup_path"),
        "exit_code": fact.get("exit_code") if isinstance(fact.get("exit_code"), int) else None,
        "failure_class": _optional_text(fact.get("failure_class"), location + ": failure_class"),
        "platform_attempt_generation": fact.get("platform_attempt_generation")
        if isinstance(fact.get("platform_attempt_generation"), int)
        else None,
        "business_admission_epoch": fact.get("business_admission_epoch")
        if isinstance(fact.get("business_admission_epoch"), int)
        else None,
        "input_manifest_sha256": _optional_text(
            fact.get("input_manifest_sha256"), location + ": input_manifest_sha256"
        ),
        "code_revision": _optional_text(fact.get("code_revision"), location + ": code_revision"),
        "config_revision": _optional_text(
            fact.get("config_revision"), location + ": config_revision"
        ),
        "cleanup_confirmed": _optional_bool(
            fact.get("cleanup_confirmed"), location + ": cleanup_confirmed"
        ),
        "output_identity": _optional_text(
            fact.get("output_identity"), location + ": output_identity"
        ),
        "note": _optional_text(fact.get("note"), location + ": note"),
    }


def _validate_receipt(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    return {
        "fact_type": "receipt",
        "receipt_id": _require_text(fact.get("receipt_id"), location + ": receipt_id"),
        "task_id": _require_text(fact.get("task_id"), location + ": task_id"),
        "obligation_id": _optional_text(fact.get("obligation_id"), location + ": obligation_id"),
        "idempotency_key": _optional_text(
            fact.get("idempotency_key"), location + ": idempotency_key"
        ),
        "attempt_id": _optional_text(fact.get("attempt_id"), location + ": attempt_id"),
        "kind": _optional_text(fact.get("kind"), location + ": kind") or "business",
        "business_outcome": _optional_text(
            fact.get("business_outcome"), location + ": business_outcome"
        ),
        "output_identity": _optional_text(
            fact.get("output_identity"), location + ": output_identity"
        ),
        "input_manifest_sha256": _optional_text(
            fact.get("input_manifest_sha256"), location + ": input_manifest_sha256"
        ),
        "output_sha256": _optional_text(fact.get("output_sha256"), location + ": output_sha256"),
        "code_revision": _optional_text(fact.get("code_revision"), location + ": code_revision"),
        "config_revision": _optional_text(
            fact.get("config_revision"), location + ": config_revision"
        ),
        "issued_at": format_timestamp(
            parse_timestamp(fact.get("issued_at"), location + ": issued_at")
        ),
        "receipt_sha256": _optional_text(fact.get("receipt_sha256"), location + ": receipt_sha256"),
        "note": _optional_text(fact.get("note"), location + ": note"),
    }


def _validate_alert(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    return {
        "fact_type": "alert",
        "alert_id": _require_text(fact.get("alert_id"), location + ": alert_id"),
        "rule_id": _require_text(fact.get("rule_id"), location + ": rule_id"),
        "task_id": _optional_text(fact.get("task_id"), location + ": task_id"),
        "obligation_id": _optional_text(fact.get("obligation_id"), location + ": obligation_id"),
        "attempt_id": _optional_text(fact.get("attempt_id"), location + ": attempt_id"),
        "severity": _optional_text(fact.get("severity"), location + ": severity") or "info",
        "summary": _optional_text(fact.get("summary"), location + ": summary"),
        "sent_at": format_timestamp(parse_timestamp(fact.get("sent_at"), location + ": sent_at")),
        "channel": _optional_text(fact.get("channel"), location + ": channel"),
    }


def _validate_resource_obs(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    return {
        "fact_type": "resource_obs",
        "snapshot_id": _require_text(fact.get("snapshot_id"), location + ": snapshot_id"),
        "node": _require_text(fact.get("node"), location + ": node"),
        "observed_at": format_timestamp(
            _require_timestamp(fact.get("observed_at"), location + ": observed_at")
        ),
        "cpu_utilization": _optional_number(
            fact.get("cpu_utilization"), location + ": cpu_utilization"
        ),
        "mem_available_bytes": _optional_number(
            fact.get("mem_available_bytes"), location + ": mem_available_bytes"
        ),
        "mem_total_bytes": _optional_number(
            fact.get("mem_total_bytes"), location + ": mem_total_bytes"
        ),
        "disk_free_bytes": _optional_number(
            fact.get("disk_free_bytes"), location + ": disk_free_bytes"
        ),
        "io_utilization": _optional_number(
            fact.get("io_utilization"), location + ": io_utilization"
        ),
        "active_cgroups": _optional_list(fact.get("active_cgroups"), location + ": active_cgroups"),
        "active_attempt_ids": _optional_list(
            fact.get("active_attempt_ids"), location + ": active_attempt_ids"
        ),
    }


def _validate_lock(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    state = fact.get("state", "held")
    if state not in {"held", "released", "contested"}:
        raise CaptureValidationError(location + ": lock state must be held, released or contested")
    return {
        "fact_type": "lock",
        "lock_id": _require_text(fact.get("lock_id"), location + ": lock_id"),
        "lock_kind": _optional_text(fact.get("lock_kind"), location + ": lock_kind") or "file",
        "holder": _optional_text(fact.get("holder"), location + ": holder"),
        "attempt_id": _optional_text(fact.get("attempt_id"), location + ": attempt_id"),
        "task_id": _optional_text(fact.get("task_id"), location + ": task_id"),
        "node": _require_text(fact.get("node"), location + ": node"),
        "acquired_at": format_timestamp(
            parse_timestamp(fact.get("acquired_at"), location + ": acquired_at")
        ),
        "released_at": format_timestamp(
            parse_timestamp(fact.get("released_at"), location + ": released_at")
        ),
        "state": state,
    }


def _validate_window(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    window_start = _require_timestamp(fact.get("window_start"), location + ": window_start")
    window_end = _require_timestamp(fact.get("window_end"), location + ": window_end")
    if window_end < window_start:
        raise CaptureValidationError(location + ": window_end precedes window_start")
    return {
        "fact_type": "window",
        "window_id": _require_text(fact.get("window_id"), location + ": window_id"),
        "kind": _optional_text(fact.get("kind"), location + ": kind") or "lease",
        "task_id": _optional_text(fact.get("task_id"), location + ": task_id"),
        "node": _require_text(fact.get("node"), location + ": node"),
        "resource_class": _optional_text(fact.get("resource_class"), location + ": resource_class"),
        "window_start": format_timestamp(window_start),
        "window_end": format_timestamp(window_end),
        "owner": _optional_text(fact.get("owner"), location + ": owner"),
        "resource_contract": _optional_dict(
            fact.get("resource_contract"), location + ": resource_contract"
        ),
    }


def _validate_timer(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    return {
        "fact_type": "timer",
        "timer_id": _require_text(fact.get("timer_id"), location + ": timer_id"),
        "unit": _require_text(fact.get("unit"), location + ": unit"),
        "service_unit": _optional_text(fact.get("service_unit"), location + ": service_unit"),
        "node": _require_text(fact.get("node"), location + ": node"),
        "state": _optional_text(fact.get("state"), location + ": state") or "active",
        "next_fire_at": format_timestamp(
            parse_timestamp(fact.get("next_fire_at"), location + ": next_fire_at")
        ),
        "last_fire_at": format_timestamp(
            parse_timestamp(fact.get("last_fire_at"), location + ": last_fire_at")
        ),
        "calendar_expr": _optional_text(fact.get("calendar_expr"), location + ": calendar_expr"),
    }


def _validate_cron_entry(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    return {
        "fact_type": "cron_entry",
        "cron_id": _require_text(fact.get("cron_id"), location + ": cron_id"),
        "node": _require_text(fact.get("node"), location + ": node"),
        "schedule": _require_text(fact.get("schedule"), location + ": schedule"),
        "command": _require_text(fact.get("command"), location + ": command"),
        "user": _optional_text(fact.get("user"), location + ": user"),
    }


def _validate_dispatch_intent(fact: Mapping[str, Any], location: str) -> dict[str, Any]:
    state = fact.get("state")
    if state not in INTENT_STATES:
        raise CaptureValidationError(
            location + ": intent state must be one of " + repr(sorted(INTENT_STATES))
        )
    return {
        "fact_type": "dispatch_intent",
        "intent_id": _require_text(fact.get("intent_id"), location + ": intent_id"),
        "state": state,
        "task_id": _optional_text(fact.get("task_id"), location + ": task_id"),
        "obligation_id": _optional_text(fact.get("obligation_id"), location + ": obligation_id"),
        "idempotency_key": _optional_text(
            fact.get("idempotency_key"), location + ": idempotency_key"
        ),
        "platform_run_ref": _optional_text(
            fact.get("platform_run_ref"), location + ": platform_run_ref"
        ),
        "created_at": format_timestamp(
            parse_timestamp(fact.get("created_at"), location + ": created_at")
        ),
        "reconciled_at": format_timestamp(
            parse_timestamp(fact.get("reconciled_at"), location + ": reconciled_at")
        ),
    }


_FACT_VALIDATORS = {
    "attempt": _validate_attempt,
    "receipt": _validate_receipt,
    "alert": _validate_alert,
    "resource_obs": _validate_resource_obs,
    "lock": _validate_lock,
    "window": _validate_window,
    "timer": _validate_timer,
    "cron_entry": _validate_cron_entry,
    "dispatch_intent": _validate_dispatch_intent,
}


def load_capture(path: Path) -> dict[str, Any]:
    """Load and validate one capture JSON file. Never raises for missing files;
    the caller decides whether absence is a collector failure."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptureValidationError(str(path) + ": unreadable capture: " + str(exc)) from exc
    envelope = validate_envelope(payload, str(path))
    envelope["source"]["capture_path"] = envelope["source"]["capture_path"] or str(path)
    return envelope


def load_capture_bundle(directory: Path) -> list[dict[str, Any]]:
    """Load every *.capture.json file in a bundle directory, sorted by name.

    A directory that does not exist or contains no captures raises, so the
    caller can surface the gap instead of silently projecting nothing.
    """
    if not directory.is_dir():
        raise CaptureValidationError(str(directory) + ": capture bundle directory does not exist")
    paths = sorted(directory.glob("*.capture.json"))
    if not paths:
        raise CaptureValidationError(str(directory) + ": no *.capture.json files found")
    return [load_capture(path) for path in paths]
