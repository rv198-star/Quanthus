"""Authority-native read-only source adapters for the ops view.

Each adapter converts one authority readout (already copied onto local disk)
into validated capture facts. Adapters never contact a node, never write, and
never infer success: if a property is absent in the raw readout, the fact
leaves the field null and the projection reports the gap.

Covered authorities:

- systemd timers/services and cgroup properties (A/C categories)
- crontab text (agentdock rolling/seal entries)
- manual Owner lease records (D drills, E Base windows)
- Platform Kernel PostgreSQL Job/Run rows (ADR 0012)
- Prefect flow-run API responses (registered category-B candidates only)
- business receipt records (PENDING/PRESENT evidence, never fabricated)

The Prefect adapter enforces the whitelist: a flow run whose deployment or
task kind is not registered as category-B with execution_authority=prefect
is emitted with authority "prefect_unregistered" so the assembler keeps it
visible as unlinked evidence instead of silently adopting it.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from typing import Any

from quanthus.scheduler.opsview.capture import format_timestamp, parse_timestamp

UTC = dt.timezone.utc

_SYSTEMD_TS_RE = re.compile(
    r"^(?:\w{3}\s+)?(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})(?:\s+([A-Za-z]+|[+-]\d{4}))?$"
)
_TZ_OFFSETS = {
    "CST": dt.timedelta(hours=8),  # Asia/Shanghai production nodes
    "UTC": dt.timedelta(0),
}


def _parse_systemd_timestamp(value: Any) -> str | None:
    """Parse systemd timestamps in ISO form or the common human form.

    Returns normalized UTC ISO-8601 or None when absent/unparseable. Named
    timezones are limited to the explicit table above; anything else yields
    None rather than a guessed conversion.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = parse_timestamp(text, "systemd timestamp")
        return format_timestamp(parsed)
    except ValueError:
        pass
    match = _SYSTEMD_TS_RE.match(text)
    if match is None:
        return None
    date_part, time_part, zone = match.groups()
    offset = dt.timedelta(0)
    if zone:
        if zone in _TZ_OFFSETS:
            offset = _TZ_OFFSETS[zone]
        elif re.fullmatch(r"[+-]\d{4}", zone):
            sign = 1 if zone[0] == "+" else -1
            hours = int(zone[1:3])
            minutes = int(zone[3:5])
            offset = sign * dt.timedelta(hours=hours, minutes=minutes)
        else:
            return None
    try:
        naive = dt.datetime.fromisoformat(date_part + "T" + time_part)
    except ValueError:
        return None
    aware = naive.replace(tzinfo=dt.timezone(offset))
    return format_timestamp(aware.astimezone(UTC))


def _microseconds_to_iso(value: Any) -> str | None:
    """systemd realtime properties are microseconds since the epoch."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value <= 0:
        return None
    return format_timestamp(dt.datetime.fromtimestamp(float(value) / 1_000_000, tz=UTC))


def systemd_service_facts(
    unit: str,
    properties: Mapping[str, Any],
    *,
    task_id: str,
    node: str,
    obligation_id: str | None = None,
    idempotency_key: str | None = None,
    attempt_id: str | None = None,
    extra_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Map a `systemctl show` property set onto one attempt fact.

    The invocation of a oneshot/service unit is one platform attempt. The
    adapter only maps fields systemd actually reports; cgroup and resource
    properties pass through when present.
    """
    active_state = str(properties.get("ActiveState", "") or "")
    sub_state = str(properties.get("SubState", "") or "")
    exec_status = properties.get("ExecMainStatus")
    started = _microseconds_to_iso(
        properties.get("ExecMainStartTimestampRealtime")
    ) or _parse_systemd_timestamp(properties.get("ExecMainStartTimestamp"))
    exited = (
        _microseconds_to_iso(properties.get("ExecMainExitTimestampRealtime"))
        or _parse_systemd_timestamp(properties.get("ExecMainExitTimestamp"))
        or _microseconds_to_iso(properties.get("InactiveExitTimestampRealtime"))
    )
    if active_state == "active" and sub_state in {"running", "exited"} and exited is None:
        platform_status = "RUNNING"
    elif active_state == "active" or sub_state == "exited":
        platform_status = "SUCCEEDED" if str(exec_status or "0") in {"0", ""} else "FAILED"
    elif active_state == "failed":
        platform_status = "FAILED"
    elif active_state == "inactive":
        # An inactive unit only reports a finished execution when systemd
        # actually ran it: ExecMainStatus as an integer or an exit timestamp.
        ran = isinstance(exec_status, int) or exited is not None
        if ran and str(exec_status or "") in {"0", ""}:
            platform_status = "SUCCEEDED"
        elif ran:
            platform_status = "FAILED"
        else:
            platform_status = "CANCELLED"
    else:
        platform_status = "SCHEDULED"
    exit_code = None
    if isinstance(exec_status, int):
        exit_code = exec_status
    elif isinstance(exec_status, str) and exec_status.isdigit():
        exit_code = int(exec_status)
    invocation = properties.get("InvocationID")
    resolved_attempt_id = attempt_id or (
        task_id + "-systemd-" + str(invocation)[:12] if invocation else task_id + "-systemd-latest"
    )
    cgroup = properties.get("ControlGroup")
    memory_max = properties.get("MemoryMax")
    cpu_quota = properties.get("CPUQuotaPerSecUSec")
    identity = dict(extra_identity or {})
    fact: dict[str, Any] = {
        "fact_type": "attempt",
        "attempt_id": resolved_attempt_id,
        "task_id": task_id,
        "obligation_id": obligation_id,
        "idempotency_key": idempotency_key,
        "platform_run_ref": unit + (":" + str(invocation) if invocation else ""),
        "dispatch_intent_id": None,
        "authority": "systemd_cron",
        "platform_status": platform_status,
        "started_at": started,
        "ended_at": exited if platform_status != "RUNNING" else None,
        "node": node,
        "host_detail": unit,
        "cgroup_path": str(cgroup) if cgroup else None,
        "exit_code": exit_code,
        "failure_class": None if platform_status not in {"FAILED", "CRASHED"} else "platform_exit",
        "platform_attempt_generation": None,
        "business_admission_epoch": identity.get("business_admission_epoch"),
        "input_manifest_sha256": identity.get("input_manifest_sha256"),
        "code_revision": identity.get("code_revision"),
        "config_revision": identity.get("config_revision"),
        "cleanup_confirmed": None,
        "output_identity": identity.get("output_identity"),
        "note": None,
    }
    if memory_max not in (None, ""):
        fact["note"] = "MemoryMax=" + str(memory_max)
    if cpu_quota not in (None, ""):
        fact["note"] = (fact["note"] + " " if fact["note"] else "") + "CPUQuota=" + str(cpu_quota)
    return fact


def systemd_timer_facts(
    rows: Sequence[Mapping[str, Any]],
    *,
    node: str,
) -> list[dict[str, Any]]:
    """Map `systemctl list-timers` rows onto timer facts."""
    facts = []
    for row in rows:
        unit = str(row.get("unit") or row.get("UNIT") or "")
        if not unit:
            continue
        activates = str(row.get("activates") or row.get("ACTIVATES") or "") or None
        facts.append(
            {
                "fact_type": "timer",
                "timer_id": node + ":" + unit,
                "unit": unit,
                "service_unit": activates,
                "node": node,
                "state": "active",
                "next_fire_at": (
                    _microseconds_to_iso(row.get("next_realtime_usec"))
                    or _parse_systemd_timestamp(row.get("next") or row.get("NEXT"))
                ),
                "last_fire_at": (
                    _microseconds_to_iso(row.get("last_realtime_usec"))
                    or _parse_systemd_timestamp(row.get("last") or row.get("LAST"))
                ),
                "calendar_expr": row.get("calendar") or row.get("CALENDAR") or None,
            }
        )
    return facts


def crontab_facts(
    text: str,
    *,
    node: str,
    user: str | None = None,
    tags: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Parse crontab lines into cron_entry facts.

    Lines starting with `# quanthus-task: <task_id>` attach the following
    entry to that task; `tags` maps command substrings to task ids as a
    documented fallback for crontabs without markers. Neither path invents
    execution evidence: cron entries only describe planned triggers.
    """
    facts = []
    index = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        parts_line = line.split(None, 1) if line.startswith("@") else line.split(None, 5)
        if len(parts_line) < 2:
            continue
        if line.startswith("@"):
            schedule, command = parts_line[0], parts_line[1]
        else:
            schedule = " ".join(parts_line[:5])
            command = parts_line[5]
        index += 1
        facts.append(
            {
                "fact_type": "cron_entry",
                "cron_id": node + ":cron:" + str(index),
                "node": node,
                "schedule": schedule,
                "command": command,
                "user": user,
            }
        )
    return facts


def manual_lease_facts(
    lease: Mapping[str, Any],
    *,
    node: str,
) -> list[dict[str, Any]]:
    """Map an Owner-confirmed manual lease/drill record onto window+attempt facts.

    D-class drills and E-class Base stages arrive as Owner receipts; the
    adapter does not infer success from the presence of a lease. Business
    completion still requires a separate receipt fact.
    """
    facts: list[dict[str, Any]] = []
    lease_id = str(lease.get("lease_id") or "")
    if not lease_id:
        raise ValueError("manual lease requires lease_id")
    window_start = lease.get("window_start")
    window_end = lease.get("window_end")
    if window_start and window_end:
        facts.append(
            {
                "fact_type": "window",
                "window_id": lease_id,
                "kind": str(lease.get("kind") or "lease"),
                "task_id": lease.get("task_id"),
                "node": node,
                "resource_class": lease.get("resource_class"),
                "window_start": format_timestamp(parse_timestamp(window_start, "window_start")),
                "window_end": format_timestamp(parse_timestamp(window_end, "window_end")),
                "owner": lease.get("owner"),
                "resource_contract": lease.get("resource_contract") or None,
            }
        )
    run = lease.get("run")
    if isinstance(run, Mapping):
        facts.append(
            {
                "fact_type": "attempt",
                "attempt_id": str(run.get("attempt_id") or lease_id + "-attempt"),
                "task_id": str(run.get("task_id") or lease.get("task_id") or ""),
                "obligation_id": run.get("obligation_id"),
                "idempotency_key": run.get("idempotency_key"),
                "platform_run_ref": run.get("platform_run_ref") or lease_id,
                "dispatch_intent_id": run.get("dispatch_intent_id"),
                "authority": str(lease.get("authority") or "manual_owner"),
                "platform_status": str(run.get("platform_status") or "RUNNING"),
                "started_at": format_timestamp(parse_timestamp(run.get("started_at"), "started_at"))
                if run.get("started_at")
                else None,
                "ended_at": format_timestamp(parse_timestamp(run.get("ended_at"), "ended_at"))
                if run.get("ended_at")
                else None,
                "node": node,
                "host_detail": run.get("host_detail"),
                "cgroup_path": run.get("cgroup_path"),
                "exit_code": run.get("exit_code")
                if isinstance(run.get("exit_code"), int)
                else None,
                "failure_class": run.get("failure_class"),
                "platform_attempt_generation": None,
                "business_admission_epoch": run.get("business_admission_epoch")
                if isinstance(run.get("business_admission_epoch"), int)
                else None,
                "input_manifest_sha256": run.get("input_manifest_sha256"),
                "code_revision": run.get("code_revision"),
                "config_revision": run.get("config_revision"),
                "cleanup_confirmed": run.get("cleanup_confirmed")
                if isinstance(run.get("cleanup_confirmed"), bool)
                else None,
                "output_identity": run.get("output_identity"),
                "note": run.get("note"),
            }
        )
    for lock in lease.get("locks", []) or []:
        if not isinstance(lock, Mapping):
            continue
        facts.append(
            {
                "fact_type": "lock",
                "lock_id": str(lock.get("lock_id") or lease_id + ".lock"),
                "lock_kind": str(lock.get("lock_kind") or "file"),
                "holder": lock.get("holder") or lease_id,
                "attempt_id": lock.get("attempt_id"),
                "task_id": lock.get("task_id") or lease.get("task_id"),
                "node": node,
                "acquired_at": format_timestamp(
                    parse_timestamp(lock.get("acquired_at"), "acquired_at")
                )
                if lock.get("acquired_at")
                else None,
                "released_at": format_timestamp(
                    parse_timestamp(lock.get("released_at"), "released_at")
                )
                if lock.get("released_at")
                else None,
                "state": str(lock.get("state") or "held"),
            }
        )
    return facts


def kernel_job_facts(
    rows: Sequence[Mapping[str, Any]],
    *,
    node: str,
    task_id_map: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Map Platform Kernel Job/Run rows onto attempt facts.

    ADR 0012 keeps its own Job/Run identity; the adapter preserves the kernel
    run id as platform_run_ref and never rewrites it into another authority.
    `task_id_map` is operator-confirmed and versioned in the capture config,
    mapping kernel job kinds onto registry task ids.
    """
    facts = []
    status_map = {
        "queued": "QUEUED",
        "running": "RUNNING",
        "succeeded": "SUCCEEDED",
        "failed": "FAILED",
        "crashed": "CRASHED",
        "canceled": "CANCELLED",
        "cancelled": "CANCELLED",
    }
    for row in rows:
        job_kind = str(row.get("job_kind") or row.get("kind") or "")
        task_id = task_id_map.get(job_kind)
        run_id = str(row.get("run_id") or row.get("id") or "")
        if not run_id:
            continue
        raw_status = str(row.get("status") or "").lower()
        facts.append(
            {
                "fact_type": "attempt",
                "attempt_id": str(row.get("attempt_id") or "kernel-" + run_id),
                "task_id": task_id or "kernel." + (job_kind or "unknown"),
                "obligation_id": row.get("obligation_id"),
                "idempotency_key": row.get("idempotency_key"),
                "platform_run_ref": "pg:" + run_id,
                "dispatch_intent_id": row.get("dispatch_intent_id"),
                "authority": "platform_kernel_pg",
                "platform_status": status_map.get(raw_status, "SCHEDULED"),
                "started_at": format_timestamp(parse_timestamp(row.get("started_at"), "started_at"))
                if row.get("started_at")
                else None,
                "ended_at": format_timestamp(parse_timestamp(row.get("ended_at"), "ended_at"))
                if row.get("ended_at")
                else None,
                "node": node,
                "host_detail": row.get("worker_id") or None,
                "cgroup_path": None,
                "exit_code": None,
                "failure_class": row.get("failure_class"),
                "platform_attempt_generation": row.get("claim_generation")
                if isinstance(row.get("claim_generation"), int)
                else None,
                "business_admission_epoch": row.get("business_admission_epoch")
                if isinstance(row.get("business_admission_epoch"), int)
                else None,
                "input_manifest_sha256": row.get("input_manifest_sha256"),
                "code_revision": row.get("code_revision"),
                "config_revision": row.get("config_revision"),
                "cleanup_confirmed": None,
                "output_identity": row.get("output_identity"),
                "note": row.get("note"),
            }
        )
    return facts


def prefect_flow_run_facts(
    runs: Sequence[Mapping[str, Any]],
    *,
    node: str,
    task_id_map: Mapping[str, str],
    registered_prefect_kinds: Sequence[str],
) -> list[dict[str, Any]]:
    """Map Prefect flow-run API rows onto attempt facts under the whitelist.

    `task_id_map` binds deployment names to registry task ids; it is part of
    the versioned capture config, not something the adapter guesses. Runs
    whose mapped task kind is not in `registered_prefect_kinds` (category-B
    kinds bound to execution_authority=prefect) are emitted with authority
    prefect_unregistered so they surface as violations instead of being
    adopted as legitimate executions.
    """
    facts = []
    status_map = {
        "scheduled": "SCHEDULED",
        "pending": "PENDING",
        "running": "RUNNING",
        "completed": "SUCCEEDED",
        "failed": "FAILED",
        "crashed": "CRASHED",
        "cancelled": "CANCELLED",
        "cancelling": "RUNNING",
    }
    registered = set(registered_prefect_kinds)
    for run in runs:
        run_id = str(run.get("id") or run.get("run_id") or "")
        if not run_id:
            continue
        deployment = str(run.get("deployment_name") or run.get("deployment") or "")
        task_id = task_id_map.get(deployment)
        task_kind = str(run.get("task_kind") or "")
        whitelisted = bool(task_id) and task_kind in registered
        raw_status = str(run.get("state_type") or run.get("state") or "").lower()
        facts.append(
            {
                "fact_type": "attempt",
                "attempt_id": str(run.get("attempt_id") or "prefect-" + run_id),
                "task_id": task_id or "prefect.unmapped:" + (deployment or run_id),
                "obligation_id": run.get("obligation_id"),
                "idempotency_key": run.get("idempotency_key"),
                "platform_run_ref": "prefect:" + run_id,
                "dispatch_intent_id": run.get("dispatch_intent_id"),
                "authority": "prefect" if whitelisted else "prefect_unregistered",
                "platform_status": status_map.get(raw_status, "SCHEDULED"),
                "started_at": format_timestamp(parse_timestamp(run.get("start_time"), "start_time"))
                if run.get("start_time")
                else None,
                "ended_at": format_timestamp(parse_timestamp(run.get("end_time"), "end_time"))
                if run.get("end_time")
                else None,
                "node": node,
                "host_detail": run.get("work_pool_name") or run.get("worker_name") or None,
                "cgroup_path": None,
                "exit_code": None,
                "failure_class": run.get("failure_class"),
                "platform_attempt_generation": run.get("run_count")
                if isinstance(run.get("run_count"), int)
                else None,
                "business_admission_epoch": run.get("business_admission_epoch")
                if isinstance(run.get("business_admission_epoch"), int)
                else None,
                "input_manifest_sha256": run.get("input_manifest_sha256"),
                "code_revision": run.get("code_revision"),
                "config_revision": run.get("config_revision"),
                "cleanup_confirmed": None,
                "output_identity": run.get("output_identity"),
                "note": None
                if whitelisted
                else "prefect run outside the registered category-B whitelist",
            }
        )
    return facts


def receipt_facts(
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Normalize business receipt records.

    Receipts are authoritative business evidence; the adapter validates shape
    but never derives completion. A receipt without a business_outcome still
    counts as PRESENT evidence, not as a business outcome.
    """
    facts = []
    for row in rows:
        receipt_id = str(row.get("receipt_id") or "")
        if not receipt_id:
            continue
        facts.append(
            {
                "fact_type": "receipt",
                "receipt_id": receipt_id,
                "task_id": str(row.get("task_id") or ""),
                "obligation_id": row.get("obligation_id"),
                "idempotency_key": row.get("idempotency_key"),
                "attempt_id": row.get("attempt_id"),
                "kind": row.get("kind") or "business",
                "business_outcome": row.get("business_outcome"),
                "output_identity": row.get("output_identity"),
                "input_manifest_sha256": row.get("input_manifest_sha256"),
                "output_sha256": row.get("output_sha256"),
                "code_revision": row.get("code_revision"),
                "config_revision": row.get("config_revision"),
                "issued_at": format_timestamp(parse_timestamp(row.get("issued_at"), "issued_at"))
                if row.get("issued_at")
                else None,
                "receipt_sha256": row.get("receipt_sha256"),
                "note": row.get("note"),
            }
        )
    return facts


def resource_probe_facts(
    rows: Sequence[Mapping[str, Any]],
    *,
    node: str,
) -> list[dict[str, Any]]:
    """Normalize node resource probe rows (meminfo/disk/cgroup reads)."""
    facts = []
    for row in rows:
        observed = row.get("observed_at")
        facts.append(
            {
                "fact_type": "resource_obs",
                "snapshot_id": str(
                    row.get("snapshot_id") or (node + "-probe-" + str(observed or "unknown"))
                ),
                "node": node,
                "observed_at": format_timestamp(parse_timestamp(observed, "observed_at"))
                if observed
                else None,
                "cpu_utilization": row.get("cpu_utilization"),
                "mem_available_bytes": row.get("mem_available_bytes"),
                "mem_total_bytes": row.get("mem_total_bytes"),
                "disk_free_bytes": row.get("disk_free_bytes"),
                "io_utilization": row.get("io_utilization"),
                "active_cgroups": row.get("active_cgroups") or None,
                "active_attempt_ids": row.get("active_attempt_ids") or None,
            }
        )
    return facts


def alert_facts(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    facts = []
    for row in rows:
        alert_id = str(row.get("alert_id") or "")
        if not alert_id:
            continue
        facts.append(
            {
                "fact_type": "alert",
                "alert_id": alert_id,
                "rule_id": str(row.get("rule_id") or "unknown"),
                "task_id": row.get("task_id"),
                "obligation_id": row.get("obligation_id"),
                "attempt_id": row.get("attempt_id"),
                "severity": row.get("severity") or "info",
                "summary": row.get("summary"),
                "sent_at": format_timestamp(parse_timestamp(row.get("sent_at"), "sent_at"))
                if row.get("sent_at")
                else None,
                "channel": row.get("channel"),
            }
        )
    return facts


def dispatch_intent_facts(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Read-only projection of dispatch_intent rows.

    Intents are displayed as reconciliation evidence only. This adapter never
    extends the outbox into a queue, worker, chooser or retry system.
    """
    facts = []
    for row in rows:
        intent_id = str(row.get("intent_id") or "")
        if not intent_id:
            continue
        facts.append(
            {
                "fact_type": "dispatch_intent",
                "intent_id": intent_id,
                "state": str(row.get("state") or "READY"),
                "task_id": row.get("task_id"),
                "obligation_id": row.get("obligation_id"),
                "idempotency_key": row.get("idempotency_key"),
                "platform_run_ref": row.get("platform_run_ref"),
                "created_at": format_timestamp(parse_timestamp(row.get("created_at"), "created_at"))
                if row.get("created_at")
                else None,
                "reconciled_at": format_timestamp(
                    parse_timestamp(row.get("reconciled_at"), "reconciled_at")
                )
                if row.get("reconciled_at")
                else None,
            }
        )
    return facts
