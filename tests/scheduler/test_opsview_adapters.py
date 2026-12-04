"""Adapter tests: authority-native readouts map onto validated facts."""

from __future__ import annotations

import pytest

from quanthus.scheduler.opsview.adapters import (
    crontab_facts,
    kernel_job_facts,
    manual_lease_facts,
    prefect_flow_run_facts,
    systemd_service_facts,
    systemd_timer_facts,
)
from quanthus.scheduler.opsview.capture import validate_fact


class TestSystemdAdapters:
    def test_service_success_maps_to_succeeded_attempt(self) -> None:
        fact = systemd_service_facts(
            "cn02-p10-container@daily.service",
            {
                "ActiveState": "inactive",
                "SubState": "dead",
                "ExecMainStatus": 0,
                "ExecMainStartTimestampRealtime": 1780300205000000,
                "ExecMainExitTimestampRealtime": 1780305282000000,
                "InvocationID": "9f2c1a",
                "ControlGroup": "/system.slice/cn02-p10-container@daily.service",
            },
            task_id="p10.daily",
            node="CN02",
            obligation_id="p10-daily:2026-12-03",
        )
        validate_fact(fact, "test")
        assert fact["platform_status"] == "SUCCEEDED"
        assert fact["exit_code"] == 0
        assert fact["authority"] == "systemd_cron"
        assert fact["cgroup_path"].endswith("daily.service")
        assert "9f2c1a" in fact["platform_run_ref"]

    def test_service_failure_maps_to_failed(self) -> None:
        fact = systemd_service_facts(
            "cn02-p10-container@recovery.service",
            {"ActiveState": "failed", "SubState": "failed", "ExecMainStatus": 1},
            task_id="p10.recovery",
            node="CN02",
        )
        assert fact["platform_status"] == "FAILED"
        assert fact["failure_class"] == "platform_exit"

    def test_running_service_has_no_end(self) -> None:
        fact = systemd_service_facts(
            "quanthus-p12-isolated.service",
            {"ActiveState": "active", "SubState": "running"},
            task_id="p12.isolated",
            node="CN02",
        )
        assert fact["platform_status"] == "RUNNING"
        assert fact["ended_at"] is None

    def test_microsecond_epoch_conversion(self) -> None:
        fact = systemd_service_facts(
            "x.service",
            {
                "ActiveState": "inactive",
                "ExecMainStatus": 0,
                "ExecMainStartTimestampRealtime": 1780300205000000,
            },
            task_id="t",
            node="CN02",
        )
        assert fact["started_at"] is not None
        assert fact["started_at"].endswith("Z")

    def test_timer_rows_map_to_timer_facts(self) -> None:
        facts = systemd_timer_facts(
            [
                {
                    "unit": "cn02-p10-daily.timer",
                    "activates": "cn02-p10-container@daily.service",
                    "next": "Thu 2026-12-04 17:30:00 CST",
                    "calendar": "*-*-* 17:30:00",
                },
            ],
            node="CN02",
        )
        validate_fact(facts[0], "test")
        assert facts[0]["service_unit"] == "cn02-p10-container@daily.service"
        # CST (Asia/Shanghai) 17:30 == 09:30 UTC
        assert facts[0]["next_fire_at"] == "2026-12-04T09:30:00Z"

    def test_unknown_timezone_yields_null_not_guess(self) -> None:
        facts = systemd_timer_facts(
            [{"unit": "x.timer", "next": "Thu 2026-12-04 17:30:00 XYZZY"}],
            node="CN02",
        )
        assert facts[0]["next_fire_at"] is None


class TestCrontabAdapter:
    def test_entries_parse_schedule_and_command(self) -> None:
        facts = crontab_facts(
            "# quanthus-task: p11.759.rolling\n"
            "*/5 8-23 * * * /srv/bin/rolling.sh\n"
            "29 9 * * * /srv/bin/seal.sh\n",
            node="CN02",
            user="agentdock",
        )
        assert len(facts) == 2
        validate_fact(facts[0], "test")
        assert facts[0]["schedule"] == "*/5 8-23 * * *"
        assert facts[0]["command"] == "/srv/bin/rolling.sh"
        assert facts[1]["schedule"] == "29 9 * * *"

    def test_comments_and_blanks_are_ignored(self) -> None:
        facts = crontab_facts("# just a comment\n\n   \n", node="CN02")
        assert facts == []


class TestManualLeaseAdapter:
    def test_lease_emits_window_attempt_and_locks(self) -> None:
        facts = manual_lease_facts(
            {
                "lease_id": "lease-1",
                "task_id": "p12.smoke_drill",
                "window_start": "2026-12-04T00:00:00Z",
                "window_end": "2026-12-04T00:30:00Z",
                "owner": "P12 Owner",
                "run": {
                    "attempt_id": "smoke-1",
                    "platform_status": "RUNNING",
                    "started_at": "2026-12-04T00:01:00Z",
                },
                "locks": [
                    {"lock_id": "drill.lock", "state": "held", "holder": "smoke-1"},
                ],
            },
            node="CN02",
        )
        types = sorted(fact["fact_type"] for fact in facts)
        assert types == ["attempt", "lock", "window"]
        for fact in facts:
            validate_fact(fact, "test")

    def test_lease_requires_id(self) -> None:
        with pytest.raises(ValueError, match="lease_id"):
            manual_lease_facts({"task_id": "x"}, node="CN02")


class TestKernelAdapter:
    def test_kernel_run_preserves_pg_identity(self) -> None:
        facts = kernel_job_facts(
            [
                {
                    "run_id": "job_abc123",
                    "job_kind": "replay",
                    "status": "running",
                    "worker_id": "worker-1",
                    "claim_generation": 5,
                },
            ],
            node="CN02",
            task_id_map={"replay": "kernel.replay"},
        )
        validate_fact(facts[0], "test")
        assert facts[0]["authority"] == "platform_kernel_pg"
        assert facts[0]["platform_run_ref"] == "pg:job_abc123"
        assert facts[0]["task_id"] == "kernel.replay"
        assert facts[0]["platform_attempt_generation"] == 5

    def test_unmapped_job_kind_keeps_visible_identity(self) -> None:
        facts = kernel_job_facts(
            [{"run_id": "r1", "job_kind": "mystery", "status": "succeeded"}],
            node="CN02",
            task_id_map={},
        )
        assert facts[0]["task_id"] == "kernel.mystery"


class TestPrefectWhitelist:
    def test_registered_b_kind_run_uses_prefect_authority(self) -> None:
        facts = prefect_flow_run_facts(
            [
                {
                    "id": "run-1",
                    "deployment_name": "p10-recovery-manual",
                    "task_kind": "p10.recovery",
                    "state_type": "completed",
                },
            ],
            node="CN02",
            task_id_map={"p10-recovery-manual": "p10.recovery"},
            registered_prefect_kinds=["p10.recovery"],
        )
        assert facts[0]["authority"] == "prefect"
        assert facts[0]["platform_status"] == "SUCCEEDED"

    def test_unregistered_run_is_marked_violation_not_adopted(self) -> None:
        facts = prefect_flow_run_facts(
            [
                {
                    "id": "run-rogue",
                    "deployment_name": "p12-daily-rogue",
                    "task_kind": "p12.daily",
                    "state_type": "completed",
                },
            ],
            node="CN02",
            task_id_map={"p12-daily-rogue": "p12.daily"},
            registered_prefect_kinds=["p10.recovery"],
        )
        assert facts[0]["authority"] == "prefect_unregistered"
        assert facts[0]["note"] is not None

    def test_unmapped_deployment_is_not_adopted(self) -> None:
        facts = prefect_flow_run_facts(
            [{"id": "run-x", "deployment_name": "unknown", "state_type": "running"}],
            node="CN02",
            task_id_map={},
            registered_prefect_kinds=["p10.recovery"],
        )
        assert facts[0]["authority"] == "prefect_unregistered"
        assert facts[0]["task_id"].startswith("prefect.unmapped:")
