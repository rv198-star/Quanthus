"""Projection assembler for the read-only scheduler ops view.

Joins Owner-confirmed registry entries with validated capture facts into one
read-only projection document. The join order is fixed:

    task_id -> obligation_id -> attempt_id -> receipt/resource/lock/alert

Linkage is identity-based only. An attempt joins an obligation when the
attempt carries the obligation id or the obligation idempotency key, and any
declared input manifest or code/config revision agrees with the registered
closure. Nothing is linked by name similarity or timestamp proximity. Facts
that cannot be linked stay visible as UNLINKED evidence instead of being
dropped or guessed into place.

The assembler is pure: no filesystem, network or clock access beyond the
explicitly passed `now`. Collectors, the CLI and the server own I/O.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from quanthus.scheduler.opsview.capture import (
    PROJECTION_SCHEMA_VERSION,
    format_timestamp,
    parse_timestamp,
)
from quanthus.scheduler.opsview.registry import index_tasks

UTC = dt.timezone.utc

TERMINAL_PLATFORM_STATUSES = {"SUCCEEDED", "FAILED", "CRASHED", "CANCELLED"}
RECEIPT_OUTCOME_MAP = {
    "COMPLETE_ON_TIME": "COMPLETE_ON_TIME",
    "COMPLETE_LATE": "COMPLETE_LATE",
    "WAIVED": "WAIVED",
}


def _now_utc() -> dt.datetime:
    return dt.datetime.now(UTC)


def _parse(value: str | None) -> dt.datetime | None:
    if value is None:
        return None
    return parse_timestamp(value, "projection timestamp")


def _overlap(
    a_start: dt.datetime, a_end: dt.datetime, b_start: dt.datetime, b_end: dt.datetime
) -> bool:
    return a_start < b_end and b_start < a_end


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class FactStore:
    """Facts grouped by type with the source envelope they came from."""

    def __init__(self) -> None:
        self.by_type: dict[str, list[dict[str, Any]]] = {}
        self.sources: list[dict[str, Any]] = []

    def add_envelope(self, envelope: Mapping[str, Any]) -> None:
        source = dict(envelope["source"])
        self.sources.append(source)
        for fact in envelope["facts"]:
            enriched = dict(fact)
            enriched["_source_id"] = source["source_id"]
            enriched["_source_type"] = source["source_type"]
            enriched["_collector_status"] = source["collector_status"]
            enriched["_observed_at"] = source["observed_at"]
            self.by_type.setdefault(fact["fact_type"], []).append(enriched)

    def facts(self, fact_type: str) -> list[dict[str, Any]]:
        return list(self.by_type.get(fact_type, []))


def _identity_closure_matches(
    registered: Mapping[str, Any],
    fact: Mapping[str, Any],
) -> tuple[bool, list[str]]:
    """Check input-manifest and revision agreement where both sides declare a value.

    Returns (matches, mismatched_fields). Absent fields on either side do not
    prove or disprove identity; only explicit disagreement is a mismatch.
    """
    mismatches: list[str] = []
    for key in ("input_manifest_sha256", "code_revision", "config_revision"):
        declared = registered.get(key)
        observed = fact.get(key)
        if declared and observed and declared != observed:
            mismatches.append(key)
    return (not mismatches, mismatches)


def _link_key_match(attempt: Mapping[str, Any], obligation: Mapping[str, Any]) -> bool:
    obligation_key_match = bool(
        attempt.get("obligation_id") and attempt["obligation_id"] == obligation["obligation_id"]
    )
    idempotency_match = bool(
        attempt.get("idempotency_key")
        and attempt["idempotency_key"] == obligation["idempotency_key"]
    )
    return obligation_key_match or idempotency_match


def compute_freshness(
    sources: Sequence[Mapping[str, Any]],
    policies: Mapping[str, Mapping[str, Any]],
    now: dt.datetime,
    ingested_at: dt.datetime,
) -> dict[str, Any]:
    """Freshness per source plus the worst-source watermark for the page header.

    collector_status != ok forces UNVERIFIED regardless of lag: a failed read
    must never be presented as current truth. STALE requires a successful read
    whose observation is older than fresh_sec but younger than stale_sec.
    """
    entries: list[dict[str, Any]] = []
    worst_rank = 0
    rank = {"FRESH": 0, "STALE": 1, "UNVERIFIED": 2}
    worst_label = "FRESH"
    for source in sources:
        observed = _parse(source["observed_at"])
        lag = (now - observed).total_seconds() if observed is not None else None
        policy_id = source.get("freshness_policy_id") or "default"
        policy = policies.get(policy_id) or policies.get(
            "default", {"fresh_sec": 60, "stale_sec": 180}
        )
        status = source["collector_status"]
        if status in {"error", "unavailable"}:
            # A failed read must never be presented as current truth.
            label = "UNVERIFIED"
        elif lag is None or lag > float(policy["stale_sec"]):
            label = "UNVERIFIED"
        elif status == "stale" or lag > float(policy["fresh_sec"]):
            label = "STALE"
        else:
            label = "FRESH"
        if rank[label] > worst_rank:
            worst_rank = rank[label]
            worst_label = label
        entries.append(
            {
                "source_id": source["source_id"],
                "source_type": source["source_type"],
                "node": source["node"],
                "collector_status": status,
                "collector_detail": source.get("collector_detail"),
                "observed_at": source["observed_at"],
                "ingested_at": format_timestamp(ingested_at),
                "freshness_lag_sec": round(lag, 3) if lag is not None else None,
                "freshness": label,
                "freshness_policy_id": policy_id,
                "source_revision": source.get("source_revision"),
                "capture_path": source.get("capture_path"),
            }
        )
    return {"sources": entries, "worst": worst_label}


def _receipt_identity_status(
    receipt: Mapping[str, Any],
    obligation: Mapping[str, Any],
    attempt: Mapping[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Whether a receipt may close the obligation for a specific attempt.

    The receipt must agree with the obligation identity (obligation id or
    idempotency key) and any declared input/output closure. Explicit mismatch
    marks the receipt INVALID and the obligation RECONCILIATION_REQUIRED.
    """
    key_match = (
        receipt.get("obligation_id") and receipt["obligation_id"] == obligation["obligation_id"]
    ) or (
        receipt.get("idempotency_key")
        and receipt["idempotency_key"] == obligation["idempotency_key"]
    )
    if not key_match:
        return (False, ["identity_key"])
    mismatches: list[str] = []
    if (
        obligation.get("output_identity")
        and receipt.get("output_identity")
        and obligation["output_identity"] != receipt["output_identity"]
    ):
        mismatches.append("output_identity")
    closure_ok, closure_mismatches = _identity_closure_matches(obligation, receipt)
    mismatches.extend(closure_mismatches)
    if attempt is not None:
        attempt_ok, attempt_mismatches = _identity_closure_matches(attempt, receipt)
        mismatches.extend(field for field in attempt_mismatches if field not in mismatches)
        if receipt.get("attempt_id") and receipt["attempt_id"] != attempt["attempt_id"]:
            mismatches.append("attempt_id")
    return (not mismatches and closure_ok, sorted(set(mismatches)))


def _evaluate_obligation(
    obligation: Mapping[str, Any],
    attempts: list[dict[str, Any]],
    receipts: list[dict[str, Any]],
    now: dt.datetime,
    receipt_grace_sec: float,
) -> dict[str, Any]:
    """Evaluate one registered obligation against linked attempts and receipts."""
    evaluated_attempts: list[dict[str, Any]] = []
    mismatched_receipts: list[dict[str, Any]] = []
    valid_receipt: dict[str, Any] | None = None
    valid_outcome: str | None = None
    mismatch_fields: list[str] = []

    for attempt in attempts:
        matching_receipts = []
        for receipt in receipts:
            if receipt.get("attempt_id") and receipt["attempt_id"] != attempt["attempt_id"]:
                continue
            ok, fields = _receipt_identity_status(receipt, obligation, attempt)
            if ok:
                matching_receipts.append(receipt)
            elif fields and fields != ["identity_key"]:
                mismatch_fields.extend(field for field in fields if field not in mismatch_fields)
                mismatched_receipts.append(
                    {
                        "receipt_id": receipt["receipt_id"],
                        "mismatched_fields": fields,
                    }
                )
        closure_ok, closure_mismatch = _identity_closure_matches(obligation, attempt)
        evaluated = dict(attempt)
        evaluated["closure_match"] = closure_ok
        if not closure_ok:
            mismatch_fields.extend(
                field for field in closure_mismatch if field not in mismatch_fields
            )
        evaluated["receipts"] = matching_receipts
        evaluated_attempts.append(evaluated)
        for receipt in matching_receipts:
            outcome = receipt.get("business_outcome")
            if outcome in RECEIPT_OUTCOME_MAP:
                issued = _parse(receipt.get("issued_at"))
                existing_issued = _parse(valid_receipt.get("issued_at")) if valid_receipt else None
                if valid_receipt is None or (
                    issued and existing_issued and issued > existing_issued
                ):
                    valid_receipt = receipt
                    valid_outcome = outcome

    # Orphan receipts that match the obligation key but no attempt still count
    # as evidence when their identity closure agrees.
    for receipt in receipts:
        if receipt.get("attempt_id"):
            continue
        ok, fields = _receipt_identity_status(receipt, obligation, None)
        if ok:
            outcome = receipt.get("business_outcome")
            if outcome in RECEIPT_OUTCOME_MAP and valid_receipt is None:
                valid_receipt = receipt
                valid_outcome = outcome
        elif fields and fields != ["identity_key"]:
            mismatch_fields.extend(field for field in fields if field not in mismatch_fields)
            mismatched_receipts.append(
                {
                    "receipt_id": receipt["receipt_id"],
                    "mismatched_fields": fields,
                }
            )

    active = [
        a for a in evaluated_attempts if a["platform_status"] not in TERMINAL_PLATFORM_STATUSES
    ]
    terminal = [a for a in evaluated_attempts if a["platform_status"] in TERMINAL_PLATFORM_STATUSES]
    latest_terminal = None
    if terminal:
        latest_terminal = max(
            terminal, key=lambda a: a.get("ended_at") or a.get("started_at") or ""
        )

    business_outcome: str
    receipt_status: str
    platform_status: str
    reason_code: str | None = None

    if valid_outcome is not None:
        business_outcome = valid_outcome
        receipt_status = "PRESENT"
    elif mismatch_fields or mismatched_receipts:
        business_outcome = "RECONCILIATION_REQUIRED"
        receipt_status = "INVALID"
        reason_code = "IDENTITY_MISMATCH"
    elif not evaluated_attempts:
        deadline = _parse(obligation.get("completion_deadline_at"))
        if deadline is not None and now > deadline:
            business_outcome = "BLOCKED"
            receipt_status = "MISSING"
            reason_code = "DEADLINE_PASSED_NO_ATTEMPT"
        else:
            business_outcome = "PENDING"
            receipt_status = "PENDING"
    elif active:
        business_outcome = "RUNNING"
        receipt_status = "PENDING"
    elif latest_terminal is not None and latest_terminal["platform_status"] == "SUCCEEDED":
        ended = _parse(latest_terminal.get("ended_at"))
        grace_deadline = ended + dt.timedelta(seconds=receipt_grace_sec) if ended else None
        if grace_deadline is not None and now <= grace_deadline:
            business_outcome = "AWAITING_RECEIPT"
            receipt_status = "PENDING"
        else:
            business_outcome = "RECEIPT_MISSING"
            receipt_status = "MISSING"
            reason_code = "PLATFORM_SUCCEEDED_NO_RECEIPT"
    elif latest_terminal is not None and latest_terminal["platform_status"] == "CANCELLED":
        business_outcome = "RETRY_WAIT"
        receipt_status = "MISSING"
        reason_code = "ATTEMPT_CANCELLED"
    else:
        business_outcome = "RETRY_WAIT"
        receipt_status = "MISSING"
        reason_code = "ATTEMPT_FAILED"

    if latest_terminal is not None:
        platform_status = latest_terminal["platform_status"]
    elif active:
        platform_status = "RUNNING"
    elif evaluated_attempts:
        platform_status = evaluated_attempts[-1]["platform_status"]
    else:
        platform_status = "NONE"

    return {
        "evaluated_attempts": evaluated_attempts,
        "valid_receipt": valid_receipt,
        "mismatched_receipts": mismatched_receipts,
        "business_outcome": business_outcome,
        "receipt_status": receipt_status,
        "platform_status": platform_status,
        "reason_code": reason_code,
        "mismatch_fields": mismatch_fields,
    }


def _compute_conflicts(
    registry_tasks: Mapping[str, Mapping[str, Any]],
    store: FactStore,
    now: dt.datetime,
) -> list[dict[str, Any]]:
    """Three independent conflict classes, each backed by computable facts only.

    window_overlap: registered protected/scheduled windows on one node overlap.
    waterline: a host resource snapshot breaches a registered red line.
    mutex: one lock id is held by two distinct holders or attempts.
    Low-load time overlap alone is never reported as a resource conflict.
    """
    conflicts: list[dict[str, Any]] = []

    # 1. Planned window overlaps per node (registry expectations + lease windows).
    windows_by_node: dict[str, list[dict[str, Any]]] = {}
    for task in registry_tasks.values():
        for window in task["expectations"]["windows"]:
            start = _parse(window["start"])
            end = _parse(window["end"])
            if start is None or end is None:
                continue
            if end < now - dt.timedelta(days=7) or start > now + dt.timedelta(days=7):
                continue
            windows_by_node.setdefault(task["node"], []).append(
                {
                    "task_id": task["task_id"],
                    "kind": window["kind"],
                    "start": start,
                    "end": end,
                    "origin": "registry",
                    "window_id": task["task_id"] + ":" + window["kind"],
                }
            )
    for lease in store.facts("window"):
        start = _parse(lease["window_start"])
        end = _parse(lease["window_end"])
        if start is None or end is None:
            continue
        windows_by_node.setdefault(lease["node"], []).append(
            {
                "task_id": lease.get("task_id"),
                "kind": lease["kind"],
                "start": start,
                "end": end,
                "origin": "lease",
                "window_id": lease["window_id"],
            }
        )
    for node, windows in windows_by_node.items():
        windows.sort(key=lambda item: item["start"])
        for index, first in enumerate(windows):
            for second in windows[index + 1 :]:
                if second["start"] >= first["end"]:
                    break
                if first["task_id"] == second["task_id"] and first["origin"] == second["origin"]:
                    continue
                # Overlaps inside one task own schedule are its internal design;
                # conflicts matter across distinct tasks or authorities.
                if first["task_id"] == second["task_id"]:
                    continue
                if first["kind"] == "protected" and second["kind"] == "protected":
                    # A shared protection zone is one red-zone registration, not
                    # a conflict between the tasks inside it.
                    continue
                first_groups = set(
                    registry_tasks.get(str(first["task_id"]), {}).get("conflict_groups", [])
                )
                second_groups = set(
                    registry_tasks.get(str(second["task_id"]), {}).get("conflict_groups", [])
                )
                if first["kind"] == "protected" or second["kind"] == "protected":
                    # Production tasks inside their own protection zone are
                    # designed-in co-occupants: when both tasks belong to one
                    # registered conflict group the zone exists for them, and the
                    # overlap is not a conflict. Temporary/B/D leases outside the
                    # group still surface as conflicts.
                    if first_groups and first_groups & second_groups:
                        continue
                elif first_groups & second_groups:
                    # Same-group scheduled overlap is coordinated co-occupancy of
                    # one production zone; cross-group overlap is what operators
                    # need to see.
                    continue
                overlap_start = max(first["start"], second["start"])
                overlap_end = min(first["end"], second["end"])
                conflicts.append(
                    {
                        "conflict_id": "window:"
                        + _sha256_text(node + first["window_id"] + second["window_id"])[:16],
                        "conflict_type": "window_overlap",
                        "node": node,
                        "tasks": sorted({str(first["task_id"]), str(second["task_id"])}),
                        "window_start": format_timestamp(overlap_start),
                        "window_end": format_timestamp(overlap_end),
                        "evidence": [first["window_id"], second["window_id"]],
                        "detail": "planned windows overlap on " + node,
                    }
                )

    # 2. Waterline breaches: latest snapshot per node vs registered floors.
    latest_by_node: dict[str, dict[str, Any]] = {}
    for obs in store.facts("resource_obs"):
        current = latest_by_node.get(obs["node"])
        if current is None or (obs["observed_at"] or "") > (current["observed_at"] or ""):
            latest_by_node[obs["node"]] = obs
    floors: dict[str, float] = {}
    for task in registry_tasks.values():
        floor = task["resource_contract"].get("disk_floor_bytes")
        if floor:
            floors[task["node"]] = max(floors.get(task["node"], 0.0), float(floor))
    for node, obs in latest_by_node.items():
        floor = floors.get(node)
        disk_free = obs.get("disk_free_bytes")
        if floor and disk_free is not None and float(disk_free) < floor:
            conflicts.append(
                {
                    "conflict_id": "waterline:" + _sha256_text(node + str(obs["snapshot_id"]))[:16],
                    "conflict_type": "waterline",
                    "node": node,
                    "tasks": sorted(
                        {
                            task["task_id"]
                            for task in registry_tasks.values()
                            if task["node"] == node
                        }
                    ),
                    "window_start": obs["observed_at"],
                    "window_end": None,
                    "evidence": [obs["snapshot_id"]],
                    "detail": "disk free "
                    + str(int(disk_free))
                    + " below registered floor "
                    + str(int(floor)),
                }
            )

    # 3. Mutex conflicts: same lock id held by distinct holders or attempts.
    locks_by_id: dict[str, list[dict[str, Any]]] = {}
    for lock in store.facts("lock"):
        if lock["state"] != "held":
            continue
        locks_by_id.setdefault(lock["lock_id"], []).append(lock)
    for lock_id, holders in locks_by_id.items():
        distinct = {(item.get("attempt_id") or item.get("holder") or "?") for item in holders}
        if len(distinct) > 1:
            conflicts.append(
                {
                    "conflict_id": "mutex:" + _sha256_text(lock_id)[:16],
                    "conflict_type": "mutex",
                    "node": holders[0]["node"],
                    "tasks": sorted(
                        {str(item.get("task_id")) for item in holders if item.get("task_id")}
                    ),
                    "window_start": holders[0].get("acquired_at"),
                    "window_end": None,
                    "evidence": [lock_id] + sorted(distinct),
                    "detail": "lock "
                    + lock_id
                    + " held by "
                    + str(len(distinct))
                    + " distinct holders",
                }
            )
    for lock in store.facts("lock"):
        if lock["state"] != "contested":
            continue
        conflicts.append(
            {
                "conflict_id": "mutex:"
                + _sha256_text(lock["lock_id"] + str(lock.get("holder")))[:16],
                "conflict_type": "mutex",
                "node": lock["node"],
                "tasks": [str(lock["task_id"])] if lock.get("task_id") else [],
                "window_start": lock.get("acquired_at"),
                "window_end": None,
                "evidence": [lock["lock_id"]],
                "detail": "lock " + lock["lock_id"] + " reported contested",
            }
        )
    return conflicts


def assemble_projection(
    registry: Mapping[str, Any],
    envelopes: Sequence[Mapping[str, Any]],
    now: dt.datetime | None = None,
    projection_mode: str = "capture",
    projection_label: str | None = None,
) -> dict[str, Any]:
    """Build the read-only projection document.

    projection_mode records how the inputs were produced: "capture" for real
    collector output, "fixture" for the checked-in demonstration dataset. The
    page must display this distinction; fixture output is never live truth.
    """
    now = now or _now_utc()
    ingested_at = now
    tasks_by_id = index_tasks(registry)

    store = FactStore()
    for envelope in envelopes:
        store.add_envelope(envelope)

    attempts = store.facts("attempt")
    receipts = store.facts("receipt")
    alerts = store.facts("alert")
    locks = store.facts("lock")
    intents = store.facts("dispatch_intent")
    timers = store.facts("timer")
    cron_entries = store.facts("cron_entry")
    resource_obs = store.facts("resource_obs")
    windows = store.facts("window")

    linked_attempt_ids: set[str] = set()
    linked_receipt_ids: set[str] = set()

    # Pre-index attempts and receipts by task for the join.
    attempts_by_task: dict[str, list[dict[str, Any]]] = {}
    for attempt in attempts:
        attempts_by_task.setdefault(attempt["task_id"], []).append(attempt)
    receipts_by_task: dict[str, list[dict[str, Any]]] = {}
    for receipt in receipts:
        receipts_by_task.setdefault(receipt["task_id"], []).append(receipt)

    obligations_out: list[dict[str, Any]] = []
    attempts_out: dict[str, dict[str, Any]] = {}
    tasks_out: list[dict[str, Any]] = []
    unlinked: list[dict[str, Any]] = []

    policies = registry["freshness_policies"]

    for task in registry["tasks"]:
        task_id = task["task_id"]
        policy = policies[task["freshness_policy_id"]]
        grace = float(task.get("receipt_grace_sec") or policy["receipt_grace_sec"])
        task_attempts = attempts_by_task.get(task_id, [])
        task_receipts = receipts_by_task.get(task_id, [])
        task_alerts = [alert for alert in alerts if alert.get("task_id") == task_id]
        task_locks = [lock for lock in locks if lock.get("task_id") == task_id]
        task_intents = [intent for intent in intents if intent.get("task_id") == task_id]
        task_timers = [
            timer
            for timer in timers
            if timer["unit"] in (task.get("entrypoint") or "",)
            or timer.get("service_unit") in (task.get("entrypoint") or "",)
        ]
        task_obligation_results: list[dict[str, Any]] = []

        registered_authority = task["authority"]["execution_authority"]
        for obligation in task["obligations"]:
            linked_attempts = [
                attempt
                for attempt in task_attempts
                if _link_key_match(attempt, obligation)
                and attempt["authority"] == registered_authority
            ]
            linked_receipts = [
                receipt
                for receipt in task_receipts
                if (
                    receipt.get("obligation_id")
                    and receipt["obligation_id"] == obligation["obligation_id"]
                )
                or (
                    receipt.get("idempotency_key")
                    and receipt["idempotency_key"] == obligation["idempotency_key"]
                )
            ]
            result = _evaluate_obligation(obligation, linked_attempts, linked_receipts, now, grace)
            for attempt in result["evaluated_attempts"]:
                linked_attempt_ids.add(attempt["attempt_id"])
                attempts_out[attempt["attempt_id"]] = _render_attempt(
                    attempt, obligation, task, alerts, locks, resource_obs
                )
            for receipt in linked_receipts:
                linked_receipt_ids.add(receipt["receipt_id"])
            rendered = {
                "obligation_id": obligation["obligation_id"],
                "task_id": task_id,
                "business_date": obligation.get("business_date"),
                "output_identity": obligation["output_identity"],
                "schedule_slot": obligation.get("schedule_slot"),
                "completion_deadline_at": obligation.get("completion_deadline_at"),
                "hard_cutoff_at": obligation.get("hard_cutoff_at"),
                "is_backfill": obligation["is_backfill"],
                "is_rerun": obligation["is_rerun"],
                "business_admission_epoch": obligation.get("business_admission_epoch"),
                "idempotency_key": obligation["idempotency_key"],
                "business_outcome": result["business_outcome"],
                "receipt_status": result["receipt_status"],
                "platform_status": result["platform_status"],
                "reason_code": result["reason_code"],
                "attempt_ids": [a["attempt_id"] for a in result["evaluated_attempts"]],
                "receipt": _render_receipt(result["valid_receipt"])
                if result["valid_receipt"]
                else None,
                "mismatched_receipts": result["mismatched_receipts"],
                "mismatch_fields": result["mismatch_fields"],
            }
            task_obligation_results.append(rendered)
            obligations_out.append(rendered)

        # Task-level attempts that join no obligation (service continuity,
        # window_only, attempt_only shapes) still belong in the projection:
        # they are the only runtime evidence those tasks legitimately carry.
        for attempt in task_attempts:
            if attempt["attempt_id"] in attempts_out:
                continue
            if task["identity_shape"] == "business_obligation":
                continue
            pseudo_obligation = {
                "obligation_id": None,
                "idempotency_key": None,
                "output_identity": task.get("output_identity"),
            }
            closure_ok, _mismatch = _identity_closure_matches(pseudo_obligation, attempt)
            enriched = dict(attempt)
            enriched["closure_match"] = closure_ok
            enriched.setdefault("receipts", [])
            attempts_out[attempt["attempt_id"]] = _render_attempt(
                enriched, pseudo_obligation, task, alerts, locks, resource_obs
            )
            linked_attempt_ids.add(attempt["attempt_id"])

        tasks_out.append(
            _render_task(
                task,
                task_obligation_results,
                task_attempts,
                task_alerts,
                task_locks,
                task_intents,
                task_timers,
                store,
                now,
            )
        )

    # Unlinked evidence stays visible; it is never guessed into a chain.
    # Only business_obligation tasks can orphan facts: continuity/window tasks
    # legitimately carry no obligations, so their attempts are already
    # accounted for on the task row.
    obligation_task_ids = {
        task["task_id"]
        for task in registry["tasks"]
        if task["identity_shape"] == "business_obligation"
    }
    for attempt in attempts:
        if (
            attempt["task_id"] in obligation_task_ids
            and attempt["attempt_id"] not in linked_attempt_ids
        ):
            owner_task = tasks_by_id.get(attempt["task_id"])
            expected = owner_task["authority"]["execution_authority"] if owner_task else None
            if expected is not None and attempt["authority"] != expected:
                detail = (
                    "attempt authority "
                    + attempt["authority"]
                    + " is not the registered execution authority "
                    + expected
                )
            else:
                detail = "attempt does not match any registered obligation key"
            unlinked.append(
                {
                    "kind": "attempt",
                    "id": attempt["attempt_id"],
                    "task_id": attempt["task_id"],
                    "detail": detail,
                    "source_id": attempt["_source_id"],
                }
            )
    for receipt in receipts:
        if (
            receipt["task_id"] in obligation_task_ids
            and receipt["receipt_id"] not in linked_receipt_ids
        ):
            unlinked.append(
                {
                    "kind": "receipt",
                    "id": receipt["receipt_id"],
                    "task_id": receipt["task_id"],
                    "detail": "receipt does not match any registered obligation key",
                    "source_id": receipt["_source_id"],
                }
            )
    known_task_ids = set(tasks_by_id)
    for attempt in attempts:
        if attempt["task_id"] not in known_task_ids:
            unlinked.append(
                {
                    "kind": "attempt",
                    "id": attempt["attempt_id"],
                    "task_id": attempt["task_id"],
                    "detail": "attempt references an unregistered task_id",
                    "source_id": attempt["_source_id"],
                }
            )

    conflicts = _compute_conflicts(tasks_by_id, store, now)
    freshness = compute_freshness(store.sources, policies, now, ingested_at)

    nodes_out = _render_nodes(resource_obs, locks, registry)
    schedule_out = _render_schedule(registry, timers, cron_entries, windows, now)

    canonical = json.dumps(
        {
            "tasks": tasks_out,
            "obligations": obligations_out,
            "conflicts": conflicts,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )

    return {
        "schema_version": PROJECTION_SCHEMA_VERSION,
        "generated_at": format_timestamp(now),
        "projection_mode": projection_mode,
        "projection_label": projection_label,
        "registry_revision": registry["registry_revision"],
        "projection_digest": _sha256_text(canonical),
        "freshness": freshness,
        "tasks": tasks_out,
        "obligations": obligations_out,
        "attempts": sorted(attempts_out.values(), key=lambda item: item["attempt_id"]),
        "nodes": nodes_out,
        "schedule": schedule_out,
        "conflicts": conflicts,
        "unlinked": unlinked,
    }


def _render_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "receipt_id": receipt["receipt_id"],
        "kind": receipt.get("kind"),
        "business_outcome": receipt.get("business_outcome"),
        "output_identity": receipt.get("output_identity"),
        "output_sha256": receipt.get("output_sha256"),
        "input_manifest_sha256": receipt.get("input_manifest_sha256"),
        "issued_at": receipt.get("issued_at"),
        "receipt_sha256": receipt.get("receipt_sha256"),
        "note": receipt.get("note"),
    }


def _render_attempt(
    attempt: Mapping[str, Any],
    obligation: Mapping[str, Any],
    task: Mapping[str, Any],
    alerts: Sequence[Mapping[str, Any]],
    locks: Sequence[Mapping[str, Any]],
    resource_obs: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    attempt_alerts = [
        {
            "alert_id": alert["alert_id"],
            "rule_id": alert["rule_id"],
            "severity": alert["severity"],
            "summary": alert.get("summary"),
            "sent_at": alert.get("sent_at"),
        }
        for alert in alerts
        if alert.get("attempt_id") == attempt["attempt_id"]
    ]
    attempt_locks = [
        {
            "lock_id": lock["lock_id"],
            "lock_kind": lock["lock_kind"],
            "state": lock["state"],
            "holder": lock.get("holder"),
            "acquired_at": lock.get("acquired_at"),
            "released_at": lock.get("released_at"),
        }
        for lock in locks
        if lock.get("attempt_id") == attempt["attempt_id"]
    ]
    started = _parse(attempt.get("started_at"))
    ended = _parse(attempt.get("ended_at"))
    node_obs = [obs for obs in resource_obs if obs["node"] == attempt["node"]]
    overlapping_obs = []
    for obs in node_obs:
        observed = _parse(obs["observed_at"])
        if observed is None or started is None:
            continue
        window_end = ended or (started + dt.timedelta(hours=1))
        if started - dt.timedelta(minutes=5) <= observed <= window_end + dt.timedelta(minutes=5):
            overlapping_obs.append(
                {
                    "snapshot_id": obs["snapshot_id"],
                    "observed_at": obs["observed_at"],
                    "cpu_utilization": obs.get("cpu_utilization"),
                    "mem_available_bytes": obs.get("mem_available_bytes"),
                    "disk_free_bytes": obs.get("disk_free_bytes"),
                }
            )
    receipts_rendered = [_render_receipt(receipt) for receipt in attempt.get("receipts", [])]
    duration = None
    if started is not None and ended is not None:
        duration = round((ended - started).total_seconds(), 3)
    return {
        "attempt_id": attempt["attempt_id"],
        "task_id": attempt["task_id"],
        "obligation_id": obligation.get("obligation_id"),
        "idempotency_key": obligation.get("idempotency_key"),
        "platform_run_ref": attempt.get("platform_run_ref"),
        "dispatch_intent_id": attempt.get("dispatch_intent_id"),
        "authority": attempt["authority"],
        "platform_status": attempt["platform_status"],
        "started_at": attempt.get("started_at"),
        "ended_at": attempt.get("ended_at"),
        "duration_sec": duration,
        "node": attempt["node"],
        "host_detail": attempt.get("host_detail"),
        "cgroup_path": attempt.get("cgroup_path"),
        "exit_code": attempt.get("exit_code"),
        "failure_class": attempt.get("failure_class"),
        "platform_attempt_generation": attempt.get("platform_attempt_generation"),
        "business_admission_epoch": attempt.get("business_admission_epoch"),
        "input_manifest_sha256": attempt.get("input_manifest_sha256"),
        "code_revision": attempt.get("code_revision"),
        "config_revision": attempt.get("config_revision"),
        "cleanup_confirmed": attempt.get("cleanup_confirmed"),
        "closure_match": attempt.get("closure_match", True),
        "note": attempt.get("note"),
        "receipts": receipts_rendered,
        "alerts": attempt_alerts,
        "locks": attempt_locks,
        "resource_snapshots": overlapping_obs,
        "evidence": {
            "source_id": attempt["_source_id"],
            "observed_at": attempt["_observed_at"],
            "collector_status": attempt["_collector_status"],
        },
    }


def _summarize_task_state(
    task: Mapping[str, Any],
    obligation_results: Sequence[Mapping[str, Any]],
    task_attempts: Sequence[Mapping[str, Any]],
) -> tuple[str, str]:
    """Derive the display state for one task row.

    Returns (state, basis). The state is display sugar only; the per-obligation
    outcomes remain the authoritative facts.
    """
    if task["identity_shape"] != "business_obligation":
        running = [
            a for a in task_attempts if a["platform_status"] not in TERMINAL_PLATFORM_STATUSES
        ]
        if running:
            return ("RUNNING", "active attempt observed")
        if task_attempts:
            latest = max(
                task_attempts, key=lambda a: a.get("ended_at") or a.get("started_at") or ""
            )
            if latest["platform_status"] in {"FAILED", "CRASHED"}:
                return ("DEGRADED", "latest attempt failed")
            return ("HEALTHY", "latest attempt terminal")
        return ("UNVERIFIED", "no attempt facts captured")
    outcomes = [item["business_outcome"] for item in obligation_results]
    if not outcomes:
        return ("PENDING", "no obligations registered")
    priority = [
        "RECONCILIATION_REQUIRED",
        "RECEIPT_MISSING",
        "BLOCKED",
        "RUNNING",
        "AWAITING_RECEIPT",
        "RETRY_WAIT",
        "PENDING",
        "COMPLETE_LATE",
        "COMPLETE_ON_TIME",
        "WAIVED",
    ]
    for candidate in priority:
        if candidate in outcomes:
            return (candidate, "obligation outcome")
    return ("PENDING", "obligation outcome")


def _render_task(
    task: Mapping[str, Any],
    obligation_results: Sequence[Mapping[str, Any]],
    task_attempts: Sequence[Mapping[str, Any]],
    task_alerts: Sequence[Mapping[str, Any]],
    task_locks: Sequence[Mapping[str, Any]],
    task_intents: Sequence[Mapping[str, Any]],
    task_timers: Sequence[Mapping[str, Any]],
    store: FactStore,
    now: dt.datetime,
) -> dict[str, Any]:
    state, state_basis = _summarize_task_state(task, obligation_results, task_attempts)
    recent_failures = [a for a in task_attempts if a["platform_status"] in {"FAILED", "CRASHED"}]
    next_fire = None
    for timer in task_timers:
        if timer.get("next_fire_at") and (next_fire is None or timer["next_fire_at"] < next_fire):
            next_fire = timer["next_fire_at"]
    return {
        "task_id": task["task_id"],
        "task_kind": task["task_kind"],
        "display_name": task["display_name"],
        "category": task["category"],
        "identity_shape": task["identity_shape"],
        "node": task["node"],
        "authority": task["authority"],
        "entrypoint": task.get("entrypoint"),
        "resource_class": task["resource_class"],
        "resource_contract": task["resource_contract"],
        "conflict_groups": task["conflict_groups"],
        "mutex_groups": task["mutex_groups"],
        "expectations": task["expectations"],
        "state": state,
        "state_basis": state_basis,
        "obligation_count": len(obligation_results),
        "obligations": [item["obligation_id"] for item in obligation_results],
        "open_obligations": [
            item["obligation_id"]
            for item in obligation_results
            if item["business_outcome"] not in {"COMPLETE_ON_TIME", "COMPLETE_LATE", "WAIVED"}
        ],
        "recent_failure_count": len(recent_failures),
        "next_fire_at": next_fire,
        "alert_count": len(task_alerts),
        "unverified_fields": task["unverified_fields"],
        "control": task["control"],
        "note": task.get("note"),
        "dispatch_intents": [
            {
                "intent_id": intent["intent_id"],
                "state": intent["state"],
                "platform_run_ref": intent.get("platform_run_ref"),
            }
            for intent in task_intents
        ],
    }


def _render_nodes(
    resource_obs: Sequence[Mapping[str, Any]],
    locks: Sequence[Mapping[str, Any]],
    registry: Mapping[str, Any],
) -> list[dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}
    for task in registry["tasks"]:
        nodes.setdefault(
            task["node"],
            {
                "node": task["node"],
                "task_ids": [],
                "latest_snapshot": None,
                "held_locks": [],
            },
        )
    for task in registry["tasks"]:
        nodes[task["node"]]["task_ids"].append(task["task_id"])
    latest: dict[str, Mapping[str, Any]] = {}
    for obs in resource_obs:
        current = latest.get(obs["node"])
        if current is None or (obs["observed_at"] or "") > (current["observed_at"] or ""):
            latest[obs["node"]] = obs
    for node, obs in latest.items():
        nodes.setdefault(node, {"node": node, "task_ids": [], "held_locks": []})
        nodes[node]["latest_snapshot"] = {
            "snapshot_id": obs["snapshot_id"],
            "observed_at": obs["observed_at"],
            "cpu_utilization": obs.get("cpu_utilization"),
            "mem_available_bytes": obs.get("mem_available_bytes"),
            "mem_total_bytes": obs.get("mem_total_bytes"),
            "disk_free_bytes": obs.get("disk_free_bytes"),
            "io_utilization": obs.get("io_utilization"),
            "active_attempt_ids": obs.get("active_attempt_ids") or [],
        }
    for lock in locks:
        if lock["state"] != "held":
            continue
        nodes.setdefault(
            lock["node"],
            {"node": lock["node"], "task_ids": [], "latest_snapshot": None, "held_locks": []},
        )
        nodes[lock["node"]]["held_locks"].append(
            {
                "lock_id": lock["lock_id"],
                "holder": lock.get("holder"),
                "task_id": lock.get("task_id"),
                "acquired_at": lock.get("acquired_at"),
            }
        )
    return sorted(nodes.values(), key=lambda item: item["node"])


def _render_schedule(
    registry: Mapping[str, Any],
    timers: Sequence[Mapping[str, Any]],
    cron_entries: Sequence[Mapping[str, Any]],
    windows: Sequence[Mapping[str, Any]],
    now: dt.datetime,
) -> dict[str, Any]:
    timer_rows = [
        {
            "timer_id": timer["timer_id"],
            "unit": timer["unit"],
            "service_unit": timer.get("service_unit"),
            "node": timer["node"],
            "state": timer.get("state"),
            "next_fire_at": timer.get("next_fire_at"),
            "last_fire_at": timer.get("last_fire_at"),
            "calendar_expr": timer.get("calendar_expr"),
        }
        for timer in timers
    ]
    cron_rows = [
        {
            "cron_id": entry["cron_id"],
            "node": entry["node"],
            "schedule": entry["schedule"],
            "command": entry["command"],
            "user": entry.get("user"),
        }
        for entry in cron_entries
    ]
    window_rows = []
    for task in registry["tasks"]:
        for window in task["expectations"]["windows"]:
            window_rows.append(
                {
                    "kind": window["kind"],
                    "task_id": task["task_id"],
                    "node": task["node"],
                    "start": window["start"],
                    "end": window["end"],
                    "origin": "registry",
                    "note": window.get("note"),
                }
            )
    for lease in windows:
        window_rows.append(
            {
                "kind": lease["kind"],
                "task_id": lease.get("task_id"),
                "node": lease["node"],
                "start": lease["window_start"],
                "end": lease["window_end"],
                "origin": "lease",
                "owner": lease.get("owner"),
            }
        )
    return {"timers": timer_rows, "cron_entries": cron_rows, "windows": window_rows}
