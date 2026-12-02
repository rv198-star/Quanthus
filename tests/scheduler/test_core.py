from __future__ import annotations

import datetime as dt
import json

import pytest

from quanthus.scheduler import (
    DispatchQueue,
    DuplicateIdentityError,
    ImmutableOutputError,
    LeaseError,
    ProtectedWindow,
    ResourceLimits,
    ResourcePolicy,
    SchedulerError,
    SchedulerLedger,
)

UTC = dt.timezone.utc


def _ledger(tmp_path):
    return SchedulerLedger(tmp_path / "ledger")


def _register(ledger, deadline=None):
    return ledger.register_unit(
        unit_id="p10:2026-11-27",
        task_id="p10-daily-recovery",
        output_key="2026-11-27",
        node="CN02",
        kind="recovery",
        resource_limits=ResourceLimits(100),
        input_manifest_sha256="manifest-a",
        code_revision="code-a",
        config_revision="config-a",
        completion_deadline_at=deadline,
        expected_output={"receipt": "receipt.json"},
    )


def _start(ledger, trigger_id="trigger-1"):
    run = ledger.trigger(
        unit_id="p10:2026-11-27",
        trigger_id=trigger_id,
        source="scheduler",
        dependency_manifest_sha256="manifest-a",
    )
    claimed = ledger.claim(run_id=run["run_id"], owner="test", pid=123)
    return claimed


def test_trigger_is_idempotent_and_input_identity_is_frozen(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    first = ledger.trigger(
        unit_id="p10:2026-11-27",
        trigger_id="same",
        source="timer",
        dependency_manifest_sha256="manifest-a",
    )
    duplicate = ledger.trigger(
        unit_id="p10:2026-11-27",
        trigger_id="same",
        source="manual",
        dependency_manifest_sha256="manifest-a",
    )
    assert duplicate["deduplicated"] is True
    assert duplicate["run_id"] == first["run_id"]
    ledger.cancel(run_id=first["run_id"], reason="identity test")
    with pytest.raises(DuplicateIdentityError):
        ledger.trigger(
            unit_id="p10:2026-11-27",
            trigger_id="different",
            source="timer",
            dependency_manifest_sha256="manifest-b",
        )


def test_trigger_id_cannot_cross_units_or_change_manifest(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    ledger.register_unit(
        unit_id="p10:2026-11-28",
        task_id="p10-daily-recovery",
        output_key="2026-11-28",
        node="CN02",
        kind="recovery",
        resource_limits=ResourceLimits(100),
        input_manifest_sha256="manifest-b",
    )
    ledger.trigger(
        unit_id="p10:2026-11-27",
        trigger_id="shared-trigger",
        source="timer",
        dependency_manifest_sha256="manifest-a",
    )
    with pytest.raises(DuplicateIdentityError):
        ledger.trigger(
            unit_id="p10:2026-11-27",
            trigger_id="shared-trigger",
            source="timer",
            dependency_manifest_sha256="manifest-b",
        )
    with pytest.raises(DuplicateIdentityError):
        ledger.trigger(
            unit_id="p10:2026-11-28",
            trigger_id="shared-trigger",
            source="timer",
            dependency_manifest_sha256="manifest-b",
        )


def test_second_trigger_cannot_create_a_parallel_writer(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    _start(ledger)
    with pytest.raises(SchedulerError, match="active run"):
        ledger.trigger(
            unit_id="p10:2026-11-27",
            trigger_id="second",
            source="manual",
            dependency_manifest_sha256="manifest-a",
        )


def test_heartbeat_extends_the_current_lease(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    at = dt.datetime(2026, 12, 2, 0, 20, tzinfo=UTC)
    heartbeat = ledger.heartbeat(run_id=claimed["run_id"], lease_epoch=1, owner="test", now=at)
    assert heartbeat["lease"]["expires_at"] == "2026-12-02T00:35:00Z"


def test_output_is_atomic_and_complete_requires_business_receipt(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    published = ledger.publish_output(
        unit_id="p10:2026-11-27", relative_path="2026-11-27/receipt.json", content=b"receipt"
    )
    with pytest.raises(SchedulerError):
        ledger.complete(
            run_id=claimed["run_id"],
            lease_epoch=1,
            receipt={
                "business_ok": False,
                "output_sha256": published["sha256"],
                "delivery_status": "PUBLISHED",
            },
        )
    completed = ledger.complete(
        run_id=claimed["run_id"],
        lease_epoch=1,
        receipt={
            "business_ok": True,
            "output_sha256": published["sha256"],
            "delivery_status": "PUBLISHED",
        },
    )
    assert completed["completion_outcome"] == "COMPLETE_ON_TIME"
    assert ledger.status("p10:2026-11-27")["completion_outcome"] == "COMPLETE_ON_TIME"
    with pytest.raises(ImmutableOutputError):
        ledger.publish_output(
            unit_id="p10:2026-11-27",
            relative_path="2026-11-27/receipt.json",
            content=b"changed",
        )


def test_late_completion_is_marked_without_rewriting_input_clock(tmp_path):
    deadline = dt.datetime(2026, 12, 2, 22, 30, tzinfo=UTC)
    finish_at = dt.datetime(2026, 12, 2, 22, 31, tzinfo=UTC)
    ledger = _ledger(tmp_path)
    _register(ledger, deadline=deadline)
    claimed = _start(ledger)
    published = ledger.publish_output(unit_id="p10:2026-11-27", relative_path="out", content=b"x")
    result = ledger.complete(
        run_id=claimed["run_id"],
        lease_epoch=1,
        receipt={
            "business_ok": True,
            "output_sha256": published["sha256"],
            "delivery_status": "SEALED",
        },
        now=finish_at,
    )
    assert result["completion_outcome"] == "COMPLETE_LATE"
    assert ledger.status("p10:2026-11-27")["completion_deadline_at"] == "2026-12-02T22:30:00Z"


def test_failure_retrigger_is_bounded_and_cancel_does_not_close_obligation(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    failed = ledger.fail(
        run_id=claimed["run_id"], lease_epoch=1, failure_code="HTTP_502", retryable=True
    )
    assert failed["completion_state"] == "RETRY_WAIT"
    retriggered = ledger.retrigger(
        unit_id="p10:2026-11-27", retrigger_event_id="recovery-1", source="scheduler"
    )
    duplicate = ledger.retrigger(
        unit_id="p10:2026-11-27", retrigger_event_id="recovery-1", source="scheduler"
    )
    assert duplicate["deduplicated"] is True
    assert duplicate["run_id"] == retriggered["run_id"]
    ledger.cancel(run_id=retriggered["run_id"], reason="window closed")
    unit = ledger.status("p10:2026-11-27")
    assert unit["completion_outcome"] is None
    assert unit["task_state"] == "CANCELLED"
    assert unit["completion_state"] == "RETRY_WAIT"
    retriggered_again = ledger.retrigger(
        unit_id="p10:2026-11-27", retrigger_event_id="recovery-2", source="scheduler"
    )
    assert retriggered_again["deduplicated"] is False


def test_completed_run_cannot_be_cancelled(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    published = ledger.publish_output(unit_id="p10:2026-11-27", relative_path="out", content=b"x")
    ledger.complete(
        run_id=claimed["run_id"],
        lease_epoch=1,
        receipt={
            "business_ok": True,
            "output_sha256": published["sha256"],
            "delivery_status": "PUBLISHED",
        },
    )
    with pytest.raises(SchedulerError, match="completed run"):
        ledger.cancel(run_id=claimed["run_id"], reason="late operator action")


def test_blocked_requires_resolution_revision_and_waive_is_named(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    ledger.fail(run_id=claimed["run_id"], lease_epoch=1, failure_code="SCHEMA", retryable=False)
    with pytest.raises(SchedulerError):
        ledger.retrigger(
            unit_id="p10:2026-11-27", retrigger_event_id="blocked-1", source="scheduler"
        )
    retriggered = ledger.retrigger(
        unit_id="p10:2026-11-27",
        retrigger_event_id="blocked-1",
        source="scheduler",
        resolution_revision="code-b",
    )
    assert retriggered["deduplicated"] is False
    with pytest.raises(SchedulerError, match="active runs"):
        ledger.waive(unit_id="p10:2026-11-27", approver="owner", reason="source retired")
    ledger.cancel(run_id=retriggered["run_id"], reason="manual close")
    ledger.waive(unit_id="p10:2026-11-27", approver="owner", reason="source retired")
    assert ledger.status("p10:2026-11-27")["completion_outcome"] == "WAIVED"


def test_crash_reconciliation_fences_lost_worker(tmp_path):
    ledger = _ledger(tmp_path)
    _register(ledger)
    claimed = _start(ledger)
    crashed = ledger.reconcile(process_alive=lambda pid: False)
    assert crashed == [claimed["run_id"]]
    unit = ledger.status("p10:2026-11-27")
    assert unit["completion_state"] == "RETRY_WAIT"
    with pytest.raises(LeaseError):
        ledger.heartbeat(run_id=claimed["run_id"], lease_epoch=1, owner="test")


def test_resource_queue_obeys_priority_budget_and_protected_window(tmp_path):
    ledger = _ledger(tmp_path)
    for unit_id, priority, memory in (("low", 20, 500), ("high", 1, 500)):
        ledger.register_unit(
            unit_id=unit_id,
            task_id=unit_id,
            output_key="one",
            node="CN02",
            kind="research",
            priority=priority,
            resource_limits=ResourceLimits(memory),
        )
    queue = DispatchQueue(ledger)
    queue.enqueue("low", priority=20)
    queue.enqueue("high", priority=1)
    policy = ResourcePolicy(
        node="CN02",
        total_memory_bytes=2000,
        baseline_memory_bytes=500,
        protected_windows=(ProtectedWindow("daily", dt.time(17, 30), dt.time(22, 30)),),
    )
    blocked = queue.select_next(
        at=dt.datetime(2026, 12, 3, 18, 0, tzinfo=UTC),
        policy=policy,
        active_memory_bytes=0,
        free_disk_bytes=100,
    )
    assert blocked is None
    selected = queue.select_next(
        at=dt.datetime(2026, 12, 3, 23, 0, tzinfo=UTC),
        policy=policy,
        active_memory_bytes=0,
        free_disk_bytes=100,
    )
    assert selected and selected["unit_id"] == "high"
    assert (
        queue.select_next(
            at=dt.datetime(2026, 12, 3, 23, 0, tzinfo=UTC),
            policy=policy,
            active_memory_bytes=1600,
            free_disk_bytes=100,
        )
        is None
    )


def test_cli_state_is_valid_json(tmp_path, capsys):
    ledger = _ledger(tmp_path)
    assert ledger.read()["schema_version"] == 1
    assert json.loads(json.dumps(ledger.status()))["units"] == {}
