"""Golden assembly tests for the read-only ops view projection.

These tests implement the G3/G5 evidence chain gates: identity-based
linkage, platform/business state separation, receipt observation states,
authority whitelists, unlinked evidence and backfill/rerun grouping.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from quanthus.scheduler.opsview.assemble import assemble_projection
from quanthus.scheduler.opsview.capture import validate_envelope
from quanthus.scheduler.opsview.registry import validate_registry

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 4, 6, 0, 0, tzinfo=UTC)


def registry_with(tasks: list[dict]) -> dict:
    return validate_registry(
        {
            "schema_version": "scheduler-ops-registry.v1",
            "registry_revision": "test-r1",
            "issued_at": "2026-12-04T00:00:00Z",
            "freshness_policies": {
                "default": {"fresh_sec": 60, "stale_sec": 180, "receipt_grace_sec": 1800},
            },
            "tasks": tasks,
        },
        "test",
    )


def obligation_task(**overrides: Any) -> dict:
    task: dict[str, Any] = {
        "task_id": "t.daily",
        "task_kind": "t.daily",
        "display_name": "测试日更",
        "category": "A",
        "identity_shape": "business_obligation",
        "node": "CN02",
        "authority": {
            "execution_authority": "systemd_cron",
            "queue_authority": "systemd",
            "worker_authority": "svc",
            "trigger_source": "t.timer",
            "business_receipt_owner": "owner",
        },
        "obligations": [
            {
                "obligation_id": "t:2026-12-03",
                "output_identity": "out.x",
                "idempotency_key": "k1",
                "input_manifest_sha256": "m" * 64,
                "completion_deadline_at": "2026-12-04T08:00:00Z",
            },
        ],
    }
    task.update(overrides)
    return task


def capture(facts: Sequence[Mapping[str, Any]], **source_overrides: Any) -> dict:
    source: dict[str, Any] = {
        "source_id": "s1",
        "source_type": "systemd_timers",
        "node": "CN02",
        "collector_status": "ok",
        "observed_at": "2026-12-04T05:59:40Z",
    }
    source.update(source_overrides)
    return validate_envelope(
        {
            "schema_version": "scheduler-ops-capture.v1",
            "source": source,
            "facts": list(facts),
        },
        "test",
    )


def attempt(**overrides: Any) -> dict:
    fact: dict[str, Any] = {
        "fact_type": "attempt",
        "attempt_id": "a1",
        "task_id": "t.daily",
        "obligation_id": "t:2026-12-03",
        "idempotency_key": "k1",
        "authority": "systemd_cron",
        "platform_status": "SUCCEEDED",
        "node": "CN02",
        "started_at": "2026-12-03T10:00:00Z",
        "ended_at": "2026-12-03T10:30:00Z",
        "input_manifest_sha256": "m" * 64,
    }
    fact.update(overrides)
    return fact


def receipt(**overrides: Any) -> dict:
    fact: dict[str, Any] = {
        "fact_type": "receipt",
        "receipt_id": "r1",
        "task_id": "t.daily",
        "obligation_id": "t:2026-12-03",
        "idempotency_key": "k1",
        "attempt_id": "a1",
        "business_outcome": "COMPLETE_ON_TIME",
        "output_identity": "out.x",
        "input_manifest_sha256": "m" * 64,
        "issued_at": "2026-12-03T10:35:00Z",
    }
    fact.update(overrides)
    return fact


def build(tasks: list[dict], facts: Sequence[Mapping[str, Any]], **capture_kw: Any) -> dict:
    registry = registry_with(tasks)
    envelope = capture(facts, **capture_kw)
    return assemble_projection(registry, [envelope], now=NOW)


def outcome(projection: dict, obligation_id: str = "t:2026-12-03") -> dict:
    for item in projection["obligations"]:
        if item["obligation_id"] == obligation_id:
            return item
    raise AssertionError("obligation missing: " + obligation_id)


class TestLinkage:
    def test_complete_on_time_with_matching_closure(self) -> None:
        projection = build([obligation_task()], [attempt(), receipt()])
        result = outcome(projection)
        assert result["business_outcome"] == "COMPLETE_ON_TIME"
        assert result["receipt_status"] == "PRESENT"
        assert result["platform_status"] == "SUCCEEDED"
        assert result["attempt_ids"] == ["a1"]
        assert result["receipt"]["receipt_id"] == "r1"

    def test_platform_success_without_receipt_inside_grace_is_pending(self) -> None:
        late = attempt(ended_at="2026-12-04T05:50:00Z")  # 10 minutes before NOW, grace 30min
        projection = build([obligation_task()], [late])
        result = outcome(projection)
        assert result["receipt_status"] == "PENDING"
        assert result["business_outcome"] == "AWAITING_RECEIPT"

    def test_platform_success_without_receipt_after_grace_is_missing(self) -> None:
        projection = build([obligation_task()], [attempt()])
        result = outcome(projection)
        assert result["receipt_status"] == "MISSING"
        assert result["business_outcome"] == "RECEIPT_MISSING"
        assert result["reason_code"] == "PLATFORM_SUCCEEDED_NO_RECEIPT"
        # platform success must never be presented as business completion
        assert result["platform_status"] == "SUCCEEDED"

    def test_manifest_mismatch_marks_receipt_invalid_and_reconciliation(self) -> None:
        bad_receipt = receipt(input_manifest_sha256="x" * 64)
        projection = build([obligation_task()], [attempt(), bad_receipt])
        result = outcome(projection)
        assert result["business_outcome"] == "RECONCILIATION_REQUIRED"
        assert result["receipt_status"] == "INVALID"
        assert "input_manifest_sha256" in result["mismatch_fields"]

    def test_output_identity_mismatch_is_reconciliation(self) -> None:
        bad_receipt = receipt(output_identity="out.other")
        projection = build([obligation_task()], [attempt(), bad_receipt])
        result = outcome(projection)
        assert result["business_outcome"] == "RECONCILIATION_REQUIRED"
        assert "output_identity" in result["mismatch_fields"]

    def test_receipt_for_wrong_attempt_is_invalid(self) -> None:
        wrong = receipt(attempt_id="a999")
        projection = build([obligation_task()], [attempt(), wrong])
        result = outcome(projection)
        # receipt names an attempt that does not exist: identity mismatch
        assert result["receipt_status"] in {"INVALID", "MISSING"}

    def test_failed_attempt_yields_retry_wait_not_completion(self) -> None:
        failed = attempt(platform_status="FAILED", failure_class="platform_exit")
        projection = build([obligation_task()], [failed])
        result = outcome(projection)
        assert result["business_outcome"] == "RETRY_WAIT"
        assert result["receipt_status"] == "MISSING"

    def test_cancelled_attempt_does_not_close_obligation(self) -> None:
        cancelled = attempt(platform_status="CANCELLED")
        projection = build([obligation_task()], [cancelled])
        result = outcome(projection)
        assert result["business_outcome"] == "RETRY_WAIT"
        assert result["reason_code"] == "ATTEMPT_CANCELLED"

    def test_running_attempt_shows_running(self) -> None:
        running = attempt(platform_status="RUNNING", ended_at=None)
        projection = build([obligation_task()], [running])
        result = outcome(projection)
        assert result["business_outcome"] == "RUNNING"

    def test_deadline_passed_without_attempt_is_blocked(self) -> None:
        task = obligation_task()
        task["obligations"][0]["completion_deadline_at"] = "2026-12-04T05:00:00Z"
        projection = build([task], [])
        result = outcome(projection)
        assert result["business_outcome"] == "BLOCKED"
        assert result["reason_code"] == "DEADLINE_PASSED_NO_ATTEMPT"

    def test_future_deadline_without_attempt_is_pending(self) -> None:
        projection = build([obligation_task()], [])
        result = outcome(projection)
        assert result["business_outcome"] == "PENDING"

    def test_unlinked_attempt_stays_visible(self) -> None:
        orphan = attempt(
            attempt_id="a-orphan", obligation_id="t:other", idempotency_key="other-key"
        )
        projection = build([obligation_task()], [orphan])
        kinds = {(u["kind"], u["id"]) for u in projection["unlinked"]}
        assert ("attempt", "a-orphan") in kinds
        # the registered obligation is unaffected by the orphan
        assert outcome(projection)["business_outcome"] == "PENDING"

    def test_authority_mismatch_attempt_cannot_close_obligation(self) -> None:
        rogue = attempt(authority="prefect_unregistered")
        valid_receipt = receipt()
        projection = build([obligation_task()], [rogue, valid_receipt])
        result = outcome(projection)
        assert result["attempt_ids"] == []
        assert result["business_outcome"] != "COMPLETE_ON_TIME"
        details = [u["detail"] for u in projection["unlinked"] if u["id"] == "a1"]
        assert details and "authority" in details[0]


class TestBackfillGrouping:
    def test_one_obligation_multiple_attempts_counts_once(self) -> None:
        r3 = attempt(attempt_id="a-r3", platform_status="FAILED", business_admission_epoch=3)
        r4 = attempt(
            attempt_id="a-r4",
            platform_status="SUCCEEDED",
            business_admission_epoch=4,
            started_at="2026-12-03T12:00:00Z",
            ended_at="2026-12-03T12:40:00Z",
        )
        late_receipt = receipt(attempt_id="a-r4", business_outcome="COMPLETE_LATE")
        projection = build([obligation_task()], [r3, r4, late_receipt])
        result = outcome(projection)
        assert result["business_outcome"] == "COMPLETE_LATE"
        assert sorted(result["attempt_ids"]) == ["a-r3", "a-r4"]
        # one obligation row regardless of retry count: no double counting
        assert len(projection["obligations"]) == 1

    def test_orphan_receipt_without_attempt_can_close_with_valid_identity(self) -> None:
        orphan_receipt = receipt(attempt_id=None)
        projection = build([obligation_task()], [orphan_receipt])
        result = outcome(projection)
        assert result["business_outcome"] == "COMPLETE_ON_TIME"

    def test_business_admission_epoch_and_platform_generation_stay_separate(self) -> None:
        att = attempt(platform_attempt_generation=7, business_admission_epoch=4)
        projection = build([obligation_task()], [att, receipt()])
        attempt_doc = projection["attempts"][0]
        assert attempt_doc["platform_attempt_generation"] == 7
        assert attempt_doc["business_admission_epoch"] == 4


class TestFreshnessG4:
    def test_fresh_source_within_threshold(self) -> None:
        projection = build([obligation_task()], [], observed_at="2026-12-04T05:59:40Z")
        assert projection["freshness"]["sources"][0]["freshness"] == "FRESH"
        assert projection["freshness"]["worst"] == "FRESH"

    def test_stale_after_fresh_threshold(self) -> None:
        projection = build([obligation_task()], [], observed_at="2026-12-04T05:58:00Z")
        assert projection["freshness"]["sources"][0]["freshness"] == "STALE"

    def test_unverified_after_stale_threshold(self) -> None:
        projection = build([obligation_task()], [], observed_at="2026-12-04T05:50:00Z")
        assert projection["freshness"]["sources"][0]["freshness"] == "UNVERIFIED"

    def test_collector_error_forces_unverified_even_when_recent(self) -> None:
        projection = build(
            [obligation_task()],
            [],
            collector_status="error",
            collector_detail="read failed",
            observed_at="2026-12-04T05:59:55Z",
        )
        entry = projection["freshness"]["sources"][0]
        assert entry["freshness"] == "UNVERIFIED"
        assert entry["collector_detail"] == "read failed"
        assert projection["freshness"]["worst"] == "UNVERIFIED"

    def test_stale_collector_status_is_at_least_stale(self) -> None:
        projection = build(
            [obligation_task()],
            [],
            collector_status="stale",
            observed_at="2026-12-04T05:59:55Z",
        )
        assert projection["freshness"]["sources"][0]["freshness"] == "STALE"


class TestConflictClassesG5:
    @staticmethod
    def _windowed_task(task_id: str, groups: list[str], windows: list[dict]) -> dict:
        task = obligation_task()
        task["task_id"] = task_id
        task["task_kind"] = task_id
        task["obligations"] = []
        task["identity_shape"] = "attempt_only"
        task["conflict_groups"] = groups
        task["expectations"] = {"windows": windows, "timezone": "Asia/Shanghai"}
        return task

    def test_same_protection_zone_shared_group_is_not_a_conflict(self) -> None:
        protected = {
            "kind": "protected",
            "start": "2026-12-04T09:30:00Z",
            "end": "2026-12-04T14:30:00Z",
        }
        scheduled = {
            "kind": "scheduled",
            "start": "2026-12-04T10:00:00Z",
            "end": "2026-12-04T11:00:00Z",
        }
        first = self._windowed_task("t.one", ["evening"], [protected, scheduled])
        second = self._windowed_task("t.two", ["evening"], [scheduled])
        projection = build([first, second], [])
        assert projection["conflicts"] == []

    def test_scheduled_overlap_across_groups_is_window_conflict(self) -> None:
        win_a = {
            "kind": "scheduled",
            "start": "2026-12-04T10:00:00Z",
            "end": "2026-12-04T12:00:00Z",
        }
        win_b = {
            "kind": "scheduled",
            "start": "2026-12-04T11:00:00Z",
            "end": "2026-12-04T13:00:00Z",
        }
        first = self._windowed_task("t.one", [], [win_a])
        second = self._windowed_task("t.two", [], [win_b])
        projection = build([first, second], [])
        kinds = [c["conflict_type"] for c in projection["conflicts"]]
        assert "window_overlap" in kinds

    def test_lease_inside_protected_zone_without_group_is_conflict(self) -> None:
        protected = {
            "kind": "protected",
            "start": "2026-12-04T09:30:00Z",
            "end": "2026-12-04T14:30:00Z",
        }
        first = self._windowed_task("t.prod", ["evening"], [protected])
        lease = {
            "fact_type": "window",
            "window_id": "lease-1",
            "kind": "lease",
            "task_id": "t.drill",
            "node": "CN02",
            "window_start": "2026-12-04T10:00:00Z",
            "window_end": "2026-12-04T11:00:00Z",
        }
        projection = build([first], [lease])
        kinds = [c["conflict_type"] for c in projection["conflicts"]]
        assert "window_overlap" in kinds

    def test_disk_waterline_breach(self) -> None:
        task = obligation_task()
        task["resource_contract"] = {
            "disk_floor_bytes": 1000.0,
            "memory_max_bytes": None,
            "cpu_quota_percent": None,
        }
        obs = {
            "fact_type": "resource_obs",
            "snapshot_id": "snap-1",
            "node": "CN02",
            "observed_at": "2026-12-04T05:59:00Z",
            "disk_free_bytes": 500.0,
        }
        projection = build([task], [obs])
        kinds = [c["conflict_type"] for c in projection["conflicts"]]
        assert "waterline" in kinds

    def test_disk_above_floor_is_not_a_conflict(self) -> None:
        task = obligation_task()
        task["resource_contract"] = {
            "disk_floor_bytes": 1000.0,
            "memory_max_bytes": None,
            "cpu_quota_percent": None,
        }
        obs = {
            "fact_type": "resource_obs",
            "snapshot_id": "snap-1",
            "node": "CN02",
            "observed_at": "2026-12-04T05:59:00Z",
            "disk_free_bytes": 5000.0,
        }
        projection = build([task], [obs])
        assert [c for c in projection["conflicts"] if c["conflict_type"] == "waterline"] == []

    def test_mutex_conflict_two_holders_one_lock(self) -> None:
        first = {
            "fact_type": "lock",
            "lock_id": "l1",
            "holder": "h1",
            "node": "CN02",
            "state": "held",
            "attempt_id": "a1",
            "task_id": "t.daily",
        }
        second = {
            "fact_type": "lock",
            "lock_id": "l1",
            "holder": "h2",
            "node": "CN02",
            "state": "held",
            "attempt_id": "a2",
            "task_id": "t.daily",
        }
        projection = build([obligation_task()], [first, second])
        mutex = [c for c in projection["conflicts"] if c["conflict_type"] == "mutex"]
        assert len(mutex) == 1
        assert "l1" in mutex[0]["evidence"]

    def test_released_locks_are_not_mutex_conflicts(self) -> None:
        lock = {
            "fact_type": "lock",
            "lock_id": "l1",
            "holder": "h1",
            "node": "CN02",
            "state": "released",
        }
        projection = build([obligation_task()], [lock])
        assert [c for c in projection["conflicts"] if c["conflict_type"] == "mutex"] == []

    def test_low_load_time_overlap_alone_is_not_resource_conflict(self) -> None:
        # two running attempts overlapping in time with plenty of resources: no conflict rows
        a1 = attempt(attempt_id="a1", platform_status="RUNNING", ended_at=None)
        a2 = attempt(attempt_id="a2", platform_status="RUNNING", ended_at=None)
        obs = {
            "fact_type": "resource_obs",
            "snapshot_id": "s",
            "node": "CN02",
            "observed_at": "2026-12-04T05:59:00Z",
            "cpu_utilization": 0.1,
            "disk_free_bytes": 10**12,
        }
        projection = build([obligation_task()], [a1, a2, obs])
        assert projection["conflicts"] == []


class TestTaskStateAndContinuity:
    def test_service_continuity_running(self) -> None:
        task = obligation_task()
        task["identity_shape"] = "service_continuity"
        task["category"] = "C"
        task["obligations"] = []
        running = attempt(platform_status="RUNNING", ended_at=None)
        projection = build([task], [running])
        assert projection["tasks"][0]["state"] == "RUNNING"
        # continuity attempts are not unlinked evidence
        assert projection["unlinked"] == []

    def test_service_continuity_without_facts_is_unverified(self) -> None:
        task = obligation_task()
        task["identity_shape"] = "service_continuity"
        task["category"] = "C"
        task["obligations"] = []
        projection = build([task], [])
        assert projection["tasks"][0]["state"] == "UNVERIFIED"

    def test_attempt_evidence_carries_source_and_collection_clock(self) -> None:
        projection = build([obligation_task()], [attempt(), receipt()])
        evidence = projection["attempts"][0]["evidence"]
        assert evidence["source_id"] == "s1"
        assert evidence["observed_at"] == "2026-12-04T05:59:40Z"
        assert evidence["collector_status"] == "ok"


class TestProjectionDocument:
    def test_digest_is_stable_for_same_inputs(self) -> None:
        first = build([obligation_task()], [attempt(), receipt()])
        second = build([obligation_task()], [attempt(), receipt()])
        assert first["projection_digest"] == second["projection_digest"]

    def test_digest_changes_with_content(self) -> None:
        first = build([obligation_task()], [attempt(), receipt()])
        second = build([obligation_task()], [attempt(), receipt(business_outcome="COMPLETE_LATE")])
        assert first["projection_digest"] != second["projection_digest"]

    def test_projection_mode_and_label_propagate(self) -> None:
        registry = registry_with([obligation_task()])
        envelope = capture([])
        projection = assemble_projection(
            registry,
            [envelope],
            now=NOW,
            projection_mode="fixture",
            projection_label="demo",
        )
        assert projection["projection_mode"] == "fixture"
        assert projection["projection_label"] == "demo"
