"""Focused schema tests for the ops view registry and capture contracts."""

from __future__ import annotations

import copy

import pytest

from quanthus.scheduler.opsview.capture import (
    CAPTURE_SCHEMA_VERSION,
    CaptureValidationError,
    validate_envelope,
)
from quanthus.scheduler.opsview.registry import (
    REGISTRY_SCHEMA_VERSION,
    RegistryValidationError,
    validate_registry,
)


def _base_registry() -> dict:
    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "registry_revision": "test-r1",
        "issued_at": "2026-12-04T00:00:00Z",
        "freshness_policies": {
            "default": {"fresh_sec": 60, "stale_sec": 180, "receipt_grace_sec": 1800},
        },
        "tasks": [
            {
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
                        "output_identity": "out",
                        "idempotency_key": "k1",
                    },
                ],
            },
        ],
    }


def _base_envelope() -> dict:
    return {
        "schema_version": CAPTURE_SCHEMA_VERSION,
        "source": {
            "source_id": "s1",
            "source_type": "systemd_timers",
            "node": "CN02",
            "collector_status": "ok",
            "observed_at": "2026-12-04T05:59:00Z",
        },
        "facts": [],
    }


class TestRegistrySchema:
    def test_valid_minimal_registry(self) -> None:
        registry = validate_registry(_base_registry(), "test")
        assert len(registry["tasks"]) == 1
        assert registry["tasks"][0]["freshness_policy_id"] == "default"

    def test_prefect_must_not_own_category_a(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["authority"]["execution_authority"] = "prefect"
        with pytest.raises(RegistryValidationError, match="prefect"):
            validate_registry(payload, "test")

    @pytest.mark.parametrize("category", ["C", "D", "E", "F", "G"])
    def test_prefect_forbidden_categories(self, category: str) -> None:
        payload = _base_registry()
        payload["tasks"][0]["category"] = category
        payload["tasks"][0]["identity_shape"] = "attempt_only"
        payload["tasks"][0]["obligations"] = []
        payload["tasks"][0]["authority"]["execution_authority"] = "prefect"
        with pytest.raises(RegistryValidationError):
            validate_registry(payload, "test")

    def test_prefect_allowed_for_category_b(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["category"] = "B"
        payload["tasks"][0]["authority"]["execution_authority"] = "prefect"
        registry = validate_registry(payload, "test")
        assert registry["tasks"][0]["authority"]["execution_authority"] == "prefect"

    def test_conflicting_authority_for_same_kind_rejected(self) -> None:
        payload = _base_registry()
        second = copy.deepcopy(payload["tasks"][0])
        second["task_id"] = "t.daily.shadow"
        second["authority"]["execution_authority"] = "prefect"
        second["category"] = "B"
        payload["tasks"].append(second)
        with pytest.raises(RegistryValidationError, match="conflicting"):
            validate_registry(payload, "test")

    def test_identical_kind_binding_is_accepted(self) -> None:
        payload = _base_registry()
        second = copy.deepcopy(payload["tasks"][0])
        second["task_id"] = "t.daily.shadow"
        payload["tasks"].append(second)
        registry = validate_registry(payload, "test")
        assert len(registry["tasks"]) == 2

    def test_business_obligation_tasks_need_obligations(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["obligations"] = []
        with pytest.raises(RegistryValidationError, match="obligation"):
            validate_registry(payload, "test")

    def test_duplicate_task_id_rejected(self) -> None:
        payload = _base_registry()
        payload["tasks"].append(copy.deepcopy(payload["tasks"][0]))
        with pytest.raises(RegistryValidationError, match="duplicate"):
            validate_registry(payload, "test")

    def test_unknown_execution_authority_rejected(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["authority"]["execution_authority"] = "rogue-agent"
        with pytest.raises(RegistryValidationError):
            validate_registry(payload, "test")

    def test_unknown_freshness_policy_reference_rejected(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["freshness_policy_id"] = "nonexistent"
        with pytest.raises(RegistryValidationError, match="freshness_policy"):
            validate_registry(payload, "test")

    def test_window_end_before_start_rejected(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["expectations"] = {
            "windows": [
                {
                    "kind": "protected",
                    "start": "2026-12-04T10:00:00Z",
                    "end": "2026-12-04T09:00:00Z",
                },
            ],
        }
        with pytest.raises(RegistryValidationError, match="precedes"):
            validate_registry(payload, "test")

    def test_control_entries_carry_no_write_enabled_flag(self) -> None:
        payload = _base_registry()
        payload["tasks"][0]["control"] = [
            {
                "action_id": "a",
                "label": "触发",
                "authority": "systemd_cron",
                "prerequisites": [],
                "write_enabled": True,
            },
        ]
        registry = validate_registry(payload, "test")
        # any caller-supplied write_enabled is forced false: control seam is display-only
        assert registry["tasks"][0]["control"][0]["write_enabled"] is False


class TestCaptureSchema:
    def test_valid_envelope(self) -> None:
        envelope = validate_envelope(_base_envelope(), "test")
        assert envelope["source"]["source_id"] == "s1"

    def test_wrong_schema_version_rejected(self) -> None:
        payload = _base_envelope()
        payload["schema_version"] = "v0"
        with pytest.raises(CaptureValidationError, match="schema_version"):
            validate_envelope(payload, "test")

    def test_unknown_source_type_rejected(self) -> None:
        payload = _base_envelope()
        payload["source"]["source_type"] = "telemetry-fuzz"
        with pytest.raises(CaptureValidationError, match="source_type"):
            validate_envelope(payload, "test")

    def test_unknown_fact_type_rejected(self) -> None:
        payload = _base_envelope()
        payload["facts"] = [{"fact_type": "mind-reading", "id": "x"}]
        with pytest.raises(CaptureValidationError, match="fact_type"):
            validate_envelope(payload, "test")

    def test_naive_timestamp_rejected(self) -> None:
        payload = _base_envelope()
        payload["source"]["observed_at"] = "2026-12-04 05:59:00"
        with pytest.raises(CaptureValidationError, match="timezone"):
            validate_envelope(payload, "test")

    def test_attempt_requires_core_identity(self) -> None:
        payload = _base_envelope()
        payload["facts"] = [
            {
                "fact_type": "attempt",
                "task_id": "t.daily",
                "authority": "systemd_cron",
                "platform_status": "RUNNING",
                "node": "CN02",
            },
        ]
        with pytest.raises(CaptureValidationError, match="attempt_id"):
            validate_envelope(payload, "test")

    def test_invalid_platform_status_rejected(self) -> None:
        payload = _base_envelope()
        payload["facts"] = [
            {
                "fact_type": "attempt",
                "attempt_id": "a1",
                "task_id": "t.daily",
                "authority": "systemd_cron",
                "platform_status": "GREEN",
                "node": "CN02",
            },
        ]
        with pytest.raises(CaptureValidationError, match="platform_status"):
            validate_envelope(payload, "test")

    def test_dispatch_intent_state_whitelist(self) -> None:
        payload = _base_envelope()
        payload["facts"] = [
            {
                "fact_type": "dispatch_intent",
                "intent_id": "i1",
                "state": "RETYING_FOREVER",
            },
        ]
        with pytest.raises(CaptureValidationError, match="intent state"):
            validate_envelope(payload, "test")

    def test_attempt_end_before_start_rejected(self) -> None:
        payload = _base_envelope()
        payload["facts"] = [
            {
                "fact_type": "attempt",
                "attempt_id": "a1",
                "task_id": "t",
                "authority": "systemd_cron",
                "platform_status": "SUCCEEDED",
                "node": "CN02",
                "started_at": "2026-12-04T10:00:00Z",
                "ended_at": "2026-12-04T09:00:00Z",
            },
        ]
        with pytest.raises(CaptureValidationError, match="precedes"):
            validate_envelope(payload, "test")

    def test_missing_observed_at_rejected(self) -> None:
        payload = _base_envelope()
        del payload["source"]["observed_at"]
        with pytest.raises(CaptureValidationError, match="observed_at"):
            validate_envelope(payload, "test")
