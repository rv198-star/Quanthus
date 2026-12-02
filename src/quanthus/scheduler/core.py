"""Small, durable scheduler control plane for Quanthus.

The module owns scheduling facts and resource admission. Business modules still own
input qualification and the meaning of their receipts. A run is successful only
when its business receipt and immutable output are bound to the same run.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar, cast

UTC = dt.timezone.utc
ResultT = TypeVar("ResultT")

COMPLETION_STATES = {"RETRY_WAIT", "BLOCKED"}
COMPLETION_OUTCOMES = {"COMPLETE_ON_TIME", "COMPLETE_LATE", "WAIVED"}
RUN_STATES = {"SCHEDULED", "RUNNING", "SUCCEEDED", "FAILED", "CRASHED", "CANCELLED"}
TASK_STATES = {"PENDING", "SCHEDULED", "RUNNING", "DEGRADED", "COMPLETE", "CANCELLED", "WAIVED"}


class SchedulerError(RuntimeError):
    """Base error for invalid scheduler state or an unsafe operation."""


class DuplicateIdentityError(SchedulerError):
    """Raised when a stable identity is reused with different semantic input."""


class LeaseError(SchedulerError):
    """Raised when a writer does not hold the current lease."""


class ImmutableOutputError(SchedulerError):
    """Raised when a published output would be overwritten with different bytes."""


def _now() -> dt.datetime:
    return dt.datetime.now(UTC)


def _timestamp(value: dt.datetime | None = None) -> str:
    value = value or _now()
    if value.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: str | None) -> dt.datetime | None:
    if value is None:
        return None
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(UTC)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()


@contextlib.contextmanager
def _exclusive_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _identity(value: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "task_id",
        "output_key",
        "node",
        "kind",
        "priority",
        "resource_limits",
        "knowledge_cutoff",
        "hard_cutoff_at",
        "completion_deadline_at",
        "input_manifest_sha256",
        "code_revision",
        "config_revision",
        "expected_output",
        "dependencies",
    )
    return {key: value.get(key) for key in keys if value.get(key) is not None}


@dataclass(frozen=True)
class ResourceLimits:
    memory_max_bytes: int
    cpu_quota_percent: float | None = None
    resource_class: str = "default"

    def as_dict(self) -> dict[str, Any]:
        return {
            "memory_max_bytes": self.memory_max_bytes,
            "cpu_quota_percent": self.cpu_quota_percent,
            "resource_class": self.resource_class,
        }


@dataclass(frozen=True)
class ProtectedWindow:
    name: str
    start: dt.time
    end: dt.time

    def contains(self, value: dt.datetime) -> bool:
        local = value
        current = local.timetz().replace(tzinfo=None)
        if self.start <= self.end:
            return self.start <= current < self.end
        return current >= self.start or current < self.end


@dataclass(frozen=True)
class ResourcePolicy:
    """Admission policy for one node.

    The scheduler sums declared MemoryMax values and a fixed production baseline.
    It does not infer capacity from a transient free-memory reading.
    """

    node: str
    total_memory_bytes: int
    baseline_memory_bytes: int = 0
    disk_floor_bytes: int = 0
    protected_windows: tuple[ProtectedWindow, ...] = ()
    timezone: dt.tzinfo = UTC

    def admit(
        self,
        *,
        at: dt.datetime,
        requested_memory_bytes: int,
        active_memory_bytes: int,
        free_disk_bytes: int,
        emergency: bool = False,
    ) -> tuple[bool, str | None]:
        if requested_memory_bytes <= 0:
            return False, "RESOURCE_MEMORY_INVALID"
        if free_disk_bytes < self.disk_floor_bytes:
            return False, "RESOURCE_DISK_FLOOR"
        local_at = at.astimezone(self.timezone)
        if not emergency and any(window.contains(local_at) for window in self.protected_windows):
            return False, "RESOURCE_PROTECTED_WINDOW"
        total = self.baseline_memory_bytes + active_memory_bytes + requested_memory_bytes
        if total > self.total_memory_bytes:
            return False, "RESOURCE_MEMORY_BUDGET"
        return True, None


@dataclass(frozen=True)
class QueueEntry:
    unit_id: str
    priority: int
    enqueued_at: str
    not_before: str | None = None
    emergency: bool = False


class DispatchQueue:
    """Deterministic, append-safe queue projection over a SchedulerLedger."""

    def __init__(self, ledger: SchedulerLedger) -> None:
        self.ledger = ledger

    def enqueue(
        self,
        unit_id: str,
        *,
        priority: int = 100,
        not_before: dt.datetime | None = None,
        emergency: bool = False,
    ) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            unit = self.ledger._unit(state, unit_id)
            existing = state["queue"].get(unit_id)
            if existing is not None:
                return existing, {"action": "queue_deduplicated", "unit_id": unit_id}
            entry = QueueEntry(
                unit_id=unit_id,
                priority=priority,
                enqueued_at=_timestamp(),
                not_before=_timestamp(not_before) if not_before else None,
                emergency=emergency,
            )
            state["queue"][unit_id] = {
                "unit_id": entry.unit_id,
                "priority": entry.priority,
                "enqueued_at": entry.enqueued_at,
                "not_before": entry.not_before,
                "emergency": entry.emergency,
            }
            unit["task_state"] = "SCHEDULED"
            return state["queue"][unit_id], {"action": "queued", "unit_id": unit_id}

        return self.ledger._mutate(mutate)

    def select_next(
        self,
        *,
        at: dt.datetime,
        policy: ResourcePolicy,
        active_memory_bytes: int,
        free_disk_bytes: int,
    ) -> dict[str, Any] | None:
        state = self.ledger.read()
        candidates: list[dict[str, Any]] = []
        for entry in state["queue"].values():
            not_before = _parse_timestamp(entry.get("not_before"))
            if not_before and at < not_before:
                continue
            unit = state["units"].get(entry["unit_id"])
            if unit is None or unit.get("completion_outcome") is not None:
                continue
            limits = unit.get("resource_limits") or {}
            admitted, _reason = policy.admit(
                at=at,
                requested_memory_bytes=int(limits.get("memory_max_bytes", 0)),
                active_memory_bytes=active_memory_bytes,
                free_disk_bytes=free_disk_bytes,
                emergency=bool(entry.get("emergency")),
            )
            if admitted:
                candidates.append(entry)
        candidates.sort(
            key=lambda item: (int(item["priority"]), item["enqueued_at"], item["unit_id"])
        )
        return candidates[0] if candidates else None

    def remove(self, unit_id: str) -> None:
        def mutate(state: dict[str, Any]) -> tuple[None, dict[str, Any]]:
            state["queue"].pop(unit_id, None)
            return None, {"action": "dequeued", "unit_id": unit_id}

        self.ledger._mutate(mutate)


class SchedulerLedger:
    """Append-audited JSON projection with fenced leases and immutable outputs."""

    SCHEMA_VERSION = 1

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.state_path = self.root / "ledger.json"
        self.lock_path = self.root / "ledger.lock"
        self.events_path = self.root / "events.jsonl"
        self.outputs_root = self.root / "outputs"
        self.root.mkdir(parents=True, exist_ok=True)
        with _exclusive_lock(self.lock_path):
            if not self.state_path.exists():
                _atomic_write(self.state_path, _canonical_bytes(self._empty_state()))

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "schema_version": SchedulerLedger.SCHEMA_VERSION,
            "revision": 0,
            "units": {},
            "runs": {},
            "trigger_index": {},
            "retrigger_index": {},
            "queue": {},
            "events": [],
        }

    def read(self) -> dict[str, Any]:
        with self.state_path.open("r", encoding="utf-8") as stream:
            state = json.load(stream)
        if state.get("schema_version") != self.SCHEMA_VERSION:
            raise SchedulerError("unsupported scheduler ledger schema")
        return cast(dict[str, Any], state)

    def _unit(self, state: dict[str, Any], unit_id: str) -> dict[str, Any]:
        try:
            return cast(dict[str, Any], state["units"][unit_id])
        except KeyError as exc:
            raise SchedulerError(f"unknown unit: {unit_id}") from exc

    def _run(self, state: dict[str, Any], run_id: str) -> dict[str, Any]:
        try:
            return cast(dict[str, Any], state["runs"][run_id])
        except KeyError as exc:
            raise SchedulerError(f"unknown run: {run_id}") from exc

    def _mutate(
        self,
        callback: Callable[[dict[str, Any]], tuple[ResultT, dict[str, Any]]],
    ) -> ResultT:
        with _exclusive_lock(self.lock_path):
            state = self.read()
            result, event = callback(state)
            state["revision"] += 1
            event = {
                "event_id": uuid.uuid4().hex,
                "event_at": _timestamp(),
                "ledger_revision": state["revision"],
                **event,
            }
            state["events"].append(event)
            _atomic_write(self.state_path, _canonical_bytes(state))
            with self.events_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            return result

    def register_unit(
        self,
        *,
        unit_id: str,
        task_id: str,
        output_key: str,
        node: str,
        kind: str,
        priority: int = 100,
        resource_limits: ResourceLimits | None = None,
        knowledge_cutoff: str | None = None,
        hard_cutoff_at: dt.datetime | None = None,
        completion_deadline_at: dt.datetime | None = None,
        input_manifest_sha256: str | None = None,
        code_revision: str | None = None,
        config_revision: str | None = None,
        expected_output: Mapping[str, Any] | None = None,
        dependencies: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        values = {
            "unit_id": unit_id,
            "task_id": task_id,
            "output_key": output_key,
            "node": node,
            "kind": kind,
            "priority": priority,
            "resource_limits": resource_limits.as_dict() if resource_limits else None,
            "knowledge_cutoff": knowledge_cutoff,
            "hard_cutoff_at": _timestamp(hard_cutoff_at) if hard_cutoff_at else None,
            "completion_deadline_at": _timestamp(completion_deadline_at)
            if completion_deadline_at
            else None,
            "input_manifest_sha256": input_manifest_sha256,
            "code_revision": code_revision,
            "config_revision": config_revision,
            "expected_output": dict(expected_output or {}),
            "dependencies": [dict(item) for item in dependencies],
        }

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            existing = state["units"].get(unit_id)
            if existing is not None:
                if _identity(existing) != _identity(values):
                    raise DuplicateIdentityError(f"unit identity changed: {unit_id}")
                return existing, {"action": "unit_registration_deduplicated", "unit_id": unit_id}
            unit = {
                **values,
                "task_state": "PENDING",
                "completion_state": None,
                "completion_outcome": None,
                "waiver": None,
                "last_failure": None,
                "runs": [],
                "published_output": None,
                "lease": None,
                "created_at": _timestamp(),
                "updated_at": _timestamp(),
            }
            state["units"][unit_id] = unit
            return unit, {"action": "unit_registered", "unit_id": unit_id}

        return self._mutate(mutate)

    def trigger(
        self,
        *,
        unit_id: str,
        trigger_id: str,
        source: str,
        dependency_manifest_sha256: str | None = None,
        cause_run_id: str | None = None,
        retrigger_event_id: str | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            unit = self._unit(state, unit_id)
            if trigger_id in state["trigger_index"]:
                run = self._run(state, state["trigger_index"][trigger_id])
                if run["unit_id"] != unit_id:
                    raise DuplicateIdentityError("trigger_id is bound to another unit")
                requested_manifest = dependency_manifest_sha256 or unit.get("input_manifest_sha256")
                if (
                    dependency_manifest_sha256 is not None
                    and run.get("dependency_manifest_sha256") != requested_manifest
                ):
                    raise DuplicateIdentityError("trigger input identity changed")
                return {"run_id": run["run_id"], "deduplicated": True, "run": run}, {
                    "action": "trigger_deduplicated",
                    "unit_id": unit_id,
                    "run_id": run["run_id"],
                    "trigger_id": trigger_id,
                }
            if unit["completion_outcome"] is not None:
                raise SchedulerError("completed or waived output cannot be triggered")
            active_runs = [
                state["runs"][run_id]
                for run_id in unit["runs"]
                if state["runs"][run_id]["status"] in {"SCHEDULED", "RUNNING"}
            ]
            if active_runs:
                raise SchedulerError("unit already has an active run")
            if (
                dependency_manifest_sha256
                and unit.get("input_manifest_sha256")
                and dependency_manifest_sha256 != unit["input_manifest_sha256"]
            ):
                raise DuplicateIdentityError("dependency manifest changed")
            run_id = f"run-{uuid.uuid4().hex}"
            run = {
                "run_id": run_id,
                "unit_id": unit_id,
                "trigger_id": trigger_id,
                "retrigger_event_id": retrigger_event_id,
                "cause_run_id": cause_run_id,
                "source": source,
                "dependency_manifest_sha256": dependency_manifest_sha256
                or unit.get("input_manifest_sha256"),
                "status": "SCHEDULED",
                "lease": None,
                "attempts": [],
                "failure": None,
                "receipt": None,
                "created_at": _timestamp(now),
                "updated_at": _timestamp(now),
            }
            state["runs"][run_id] = run
            state["trigger_index"][trigger_id] = run_id
            if retrigger_event_id:
                state["retrigger_index"][retrigger_event_id] = run_id
            unit["runs"].append(run_id)
            unit["task_state"] = "SCHEDULED"
            unit["updated_at"] = _timestamp(now)
            return {"run_id": run_id, "deduplicated": False, "run": run}, {
                "action": "run_triggered",
                "unit_id": unit_id,
                "run_id": run_id,
                "trigger_id": trigger_id,
                "retrigger_event_id": retrigger_event_id,
            }

        return self._mutate(mutate)

    def claim(
        self,
        *,
        run_id: str,
        owner: str,
        pid: int | None = None,
        lease_seconds: int = 900,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            run = self._run(state, run_id)
            unit = self._unit(state, run["unit_id"])
            if run["status"] in {"SUCCEEDED", "CANCELLED"}:
                return run, {"action": "claim_deduplicated", "run_id": run_id}
            existing = run.get("lease")
            existing_expires = _parse_timestamp(existing["expires_at"]) if existing else None
            if existing and existing_expires is not None and existing_expires > now:
                if existing["owner"] != owner:
                    raise LeaseError("run already has an active lease")
                return run, {"action": "claim_deduplicated", "run_id": run_id}
            epoch = int(existing["lease_epoch"]) + 1 if existing else 1
            lease = {
                "lease_id": f"{run_id}:lease:{epoch}",
                "lease_epoch": epoch,
                "owner": owner,
                "pid": pid,
                "acquired_at": _timestamp(now),
                "expires_at": _timestamp(now + dt.timedelta(seconds=lease_seconds)),
                "lease_seconds": lease_seconds,
            }
            attempt = {
                "attempt_id": f"{run_id}:attempt:{len(run['attempts']) + 1}",
                "lease_epoch": epoch,
                "status": "RUNNING",
                "started_at": _timestamp(now),
                "finished_at": None,
                "exit_code": None,
                "failure_code": None,
            }
            run["lease"] = lease
            run["attempts"].append(attempt)
            run["status"] = "RUNNING"
            run["updated_at"] = _timestamp(now)
            unit["lease"] = lease
            unit["task_state"] = "RUNNING"
            unit["updated_at"] = _timestamp(now)
            return run, {"action": "run_claimed", "run_id": run_id, "lease_epoch": epoch}

        return self._mutate(mutate)

    def heartbeat(
        self, *, run_id: str, lease_epoch: int, owner: str, now: dt.datetime | None = None
    ) -> dict[str, Any]:
        now = now or _now()

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            run = self._run(state, run_id)
            lease = run.get("lease")
            if not lease or lease["lease_epoch"] != lease_epoch or lease["owner"] != owner:
                raise LeaseError("stale lease heartbeat")
            lease["heartbeat_at"] = _timestamp(now)
            lease["expires_at"] = _timestamp(
                now + dt.timedelta(seconds=int(lease.get("lease_seconds", 900)))
            )
            run["updated_at"] = _timestamp(now)
            return run, {"action": "lease_heartbeat", "run_id": run_id, "lease_epoch": lease_epoch}

        return self._mutate(mutate)

    def publish_output(
        self,
        *,
        unit_id: str,
        relative_path: str,
        content: bytes,
    ) -> dict[str, Any]:
        if Path(relative_path).is_absolute() or ".." in Path(relative_path).parts:
            raise ValueError("output path must be relative to the ledger output root")

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            unit = self._unit(state, unit_id)
            digest = _sha256_bytes(content)
            target = self.outputs_root / relative_path
            current = unit.get("published_output")
            record = {"relative_path": relative_path, "sha256": digest, "size_bytes": len(content)}
            if current is not None and current != record:
                raise ImmutableOutputError(f"unit output binding changed: {unit_id}")
            existing = target.read_bytes() if target.exists() else None
            if existing is not None:
                if _sha256_bytes(existing) != digest:
                    raise ImmutableOutputError(f"published output changed: {relative_path}")
            else:
                _atomic_write(target, content)
            unit["published_output"] = record
            unit["updated_at"] = _timestamp()
            return record, {"action": "output_published", "unit_id": unit_id, "sha256": digest}

        return self._mutate(mutate)

    def complete(
        self,
        *,
        run_id: str,
        lease_epoch: int,
        receipt: Mapping[str, Any],
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()
        required = {"business_ok", "output_sha256", "delivery_status"}
        missing = required - receipt.keys()
        if missing:
            raise ValueError(f"receipt missing fields: {sorted(missing)}")
        if receipt["business_ok"] is not True:
            raise SchedulerError("business receipt is not successful")

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            run = self._run(state, run_id)
            unit = self._unit(state, run["unit_id"])
            self._assert_lease(run, lease_epoch)
            published = unit.get("published_output")
            if published is None or published["sha256"] != receipt["output_sha256"]:
                raise SchedulerError("business receipt is not bound to the published output")
            deadline = _parse_timestamp(unit.get("completion_deadline_at"))
            outcome = "COMPLETE_ON_TIME" if deadline is None or now <= deadline else "COMPLETE_LATE"
            attempt = run["attempts"][-1]
            attempt.update({"status": "SUCCEEDED", "finished_at": _timestamp(now), "exit_code": 0})
            run.update(
                {
                    "status": "SUCCEEDED",
                    "receipt": dict(receipt),
                    "lease": None,
                    "updated_at": _timestamp(now),
                    "completed_at": _timestamp(now),
                }
            )
            unit.update(
                {
                    "task_state": "COMPLETE",
                    "completion_state": None,
                    "completion_outcome": outcome,
                    "delivery_status": receipt["delivery_status"],
                    "lease": None,
                    "updated_at": _timestamp(now),
                }
            )
            state["queue"].pop(unit["unit_id"], None)
            return {"run_id": run_id, "completion_outcome": outcome, "run": run}, {
                "action": "run_completed",
                "run_id": run_id,
                "unit_id": unit["unit_id"],
                "completion_outcome": outcome,
            }

        return self._mutate(mutate)

    def fail(
        self,
        *,
        run_id: str,
        lease_epoch: int,
        failure_code: str,
        retryable: bool,
        detail: str | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            run = self._run(state, run_id)
            unit = self._unit(state, run["unit_id"])
            self._assert_lease(run, lease_epoch)
            attempt = run["attempts"][-1]
            attempt.update(
                {
                    "status": "FAILED",
                    "finished_at": _timestamp(now),
                    "exit_code": 1,
                    "failure_code": failure_code,
                }
            )
            failure = {
                "failure_code": failure_code,
                "retryable": retryable,
                "detail": detail,
                "at": _timestamp(now),
            }
            run.update(
                {
                    "status": "FAILED",
                    "failure": failure,
                    "lease": None,
                    "updated_at": _timestamp(now),
                }
            )
            unit.update(
                {
                    "task_state": "DEGRADED",
                    "completion_state": "RETRY_WAIT" if retryable else "BLOCKED",
                    "last_failure": failure,
                    "lease": None,
                    "updated_at": _timestamp(now),
                }
            )
            return {"run_id": run_id, "completion_state": unit["completion_state"], "run": run}, {
                "action": "run_failed",
                "run_id": run_id,
                "unit_id": unit["unit_id"],
                "failure_code": failure_code,
                "retryable": retryable,
            }

        return self._mutate(mutate)

    def cancel(self, *, run_id: str, reason: str, now: dt.datetime | None = None) -> dict[str, Any]:
        now = now or _now()

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            run = self._run(state, run_id)
            unit = self._unit(state, run["unit_id"])
            if run["status"] == "SUCCEEDED":
                raise SchedulerError("completed run cannot be cancelled")
            if run["status"] == "CANCELLED":
                return run, {"action": "cancel_deduplicated", "run_id": run_id}
            run.update(
                {
                    "status": "CANCELLED",
                    "cancel_reason": reason,
                    "lease": None,
                    "updated_at": _timestamp(now),
                }
            )
            if unit["completion_outcome"] is None:
                unit["task_state"] = "CANCELLED"
                if unit["completion_state"] is None:
                    unit["completion_state"] = "RETRY_WAIT"
                unit["updated_at"] = _timestamp(now)
            return run, {"action": "run_cancelled", "run_id": run_id, "reason": reason}

        return self._mutate(mutate)

    def waive(
        self, *, unit_id: str, approver: str, reason: str, now: dt.datetime | None = None
    ) -> dict[str, Any]:
        now = now or _now()
        _require_text(approver, "approver")
        _require_text(reason, "reason")

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            unit = self._unit(state, unit_id)
            if unit["completion_outcome"] is not None:
                raise SchedulerError("unit already has a completion outcome")
            if unit["lease"] is not None or any(
                state["runs"][run_id]["status"] in {"SCHEDULED", "RUNNING"}
                for run_id in unit["runs"]
            ):
                raise SchedulerError("cancel active runs before waiving an output")
            unit.update(
                {
                    "task_state": "WAIVED",
                    "completion_state": None,
                    "completion_outcome": "WAIVED",
                    "waiver": {"approver": approver, "reason": reason, "at": _timestamp(now)},
                    "updated_at": _timestamp(now),
                }
            )
            state["queue"].pop(unit_id, None)
            return unit, {"action": "unit_waived", "unit_id": unit_id, "approver": approver}

        return self._mutate(mutate)

    def retrigger(
        self,
        *,
        unit_id: str,
        retrigger_event_id: str,
        source: str,
        resolution_revision: str | None = None,
        now: dt.datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()

        def mutate(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            unit = self._unit(state, unit_id)
            existing_run_id = state["retrigger_index"].get(retrigger_event_id)
            if existing_run_id:
                run = self._run(state, existing_run_id)
                return {"run_id": run["run_id"], "deduplicated": True, "run": run}, {
                    "action": "retrigger_deduplicated",
                    "unit_id": unit_id,
                    "retrigger_event_id": retrigger_event_id,
                }
            if unit["completion_outcome"] is not None:
                raise SchedulerError("cannot retrigger a completed or waived unit")
            if unit["completion_state"] == "BLOCKED" and not resolution_revision:
                raise SchedulerError("blocked unit needs a resolution revision before retrigger")
            if unit["completion_state"] not in {"RETRY_WAIT", "BLOCKED"}:
                raise SchedulerError("unit is not waiting for a retrigger")
            trigger_id = f"retrigger:{retrigger_event_id}"
            run_id = f"run-{uuid.uuid4().hex}"
            run = {
                "run_id": run_id,
                "unit_id": unit_id,
                "trigger_id": trigger_id,
                "retrigger_event_id": retrigger_event_id,
                "cause_run_id": unit["runs"][-1] if unit["runs"] else None,
                "source": source,
                "resolution_revision": resolution_revision,
                "dependency_manifest_sha256": unit.get("input_manifest_sha256"),
                "status": "SCHEDULED",
                "lease": None,
                "attempts": [],
                "failure": None,
                "receipt": None,
                "created_at": _timestamp(now),
                "updated_at": _timestamp(now),
            }
            state["runs"][run_id] = run
            state["trigger_index"][trigger_id] = run_id
            state["retrigger_index"][retrigger_event_id] = run_id
            unit["runs"].append(run_id)
            unit["completion_state"] = None
            unit["task_state"] = "SCHEDULED"
            unit["updated_at"] = _timestamp(now)
            return {"run_id": run_id, "deduplicated": False, "run": run}, {
                "action": "retrigger_requested",
                "unit_id": unit_id,
                "run_id": run_id,
                "retrigger_event_id": retrigger_event_id,
                "resolution_revision": resolution_revision,
            }

        return self._mutate(mutate)

    def reconcile(
        self,
        *,
        now: dt.datetime | None = None,
        process_alive: Callable[[int], bool] | None = None,
    ) -> list[str]:
        now = now or _now()
        process_alive = process_alive or (lambda pid: True)
        crashed: list[str] = []

        def mutate(state: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            for run in state["runs"].values():
                if run["status"] != "RUNNING":
                    continue
                lease = run.get("lease")
                expired = lease is None
                dead = False
                if lease is not None:
                    expires_at = _parse_timestamp(lease["expires_at"])
                    expired = expires_at is None or expires_at <= now
                    pid = lease.get("pid")
                    dead = pid is not None and not process_alive(int(pid))
                if not (expired or dead):
                    continue
                unit = self._unit(state, run["unit_id"])
                run["status"] = "CRASHED"
                run["failure"] = {
                    "failure_code": "WORKER_LOST" if dead else "LEASE_EXPIRED",
                    "retryable": True,
                    "at": _timestamp(now),
                }
                run["lease"] = None
                run["updated_at"] = _timestamp(now)
                if run["attempts"]:
                    run["attempts"][-1].update(
                        {
                            "status": "CRASHED",
                            "finished_at": _timestamp(now),
                            "failure_code": run["failure"]["failure_code"],
                        }
                    )
                unit["task_state"] = "DEGRADED"
                unit["completion_state"] = "RETRY_WAIT"
                unit["last_failure"] = run["failure"]
                unit["lease"] = None
                unit["updated_at"] = _timestamp(now)
                crashed.append(run["run_id"])
            return crashed, {"action": "reconciled", "crashed_run_ids": list(crashed)}

        return self._mutate(mutate)

    @staticmethod
    def _assert_lease(run: Mapping[str, Any], lease_epoch: int) -> None:
        lease = run.get("lease")
        if not lease or lease.get("lease_epoch") != lease_epoch:
            raise LeaseError("stale or missing lease")

    def status(self, unit_id: str | None = None) -> dict[str, Any]:
        state = self.read()
        if unit_id is None:
            return state
        return self._unit(state, unit_id)


# Minimal CLI for operators and isolated shadow runs. It intentionally has no
# daemon or remote execution authority.
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m quanthus.scheduler")
    parser.add_argument("--root", required=True, help="absolute or relative ledger root")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    status = sub.add_parser("status")
    status.add_argument("--unit-id")
    reconcile = sub.add_parser("reconcile")
    reconcile.add_argument("--at")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    ledger = SchedulerLedger(args.root)
    if args.command == "init":
        print(json.dumps(ledger.read(), ensure_ascii=False, sort_keys=True, indent=2))
        return 0
    if args.command == "status":
        print(json.dumps(ledger.status(args.unit_id), ensure_ascii=False, sort_keys=True, indent=2))
        return 0
    if args.command == "reconcile":
        now = _parse_timestamp(args.at) if args.at else _now()
        print(json.dumps({"crashed_run_ids": ledger.reconcile(now=now)}, ensure_ascii=False))
        return 0
    raise AssertionError(args.command)
