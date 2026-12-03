"""Read-only HTTP interface tests: G1 gate evidence.

The server implements GET/HEAD only. Every write-ish method must be
rejected with 405, unknown routes 404, and no route exists that could
trigger, rerun, pause, cancel or tune anything.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from quanthus.scheduler.opsview.assemble import assemble_projection
from quanthus.scheduler.opsview.capture import load_capture_bundle
from quanthus.scheduler.opsview.registry import load_registry
from quanthus.scheduler.opsview.server import OpsViewApplication, ProjectionStore

UTC = dt.timezone.utc
REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = REPO_ROOT / "config" / "scheduler-ops" / "task-registry.v1.json"
DEMO_BUNDLE = REPO_ROOT / "tests" / "scheduler" / "fixtures" / "opsview" / "demo"


@pytest.fixture()
def demo_projection(tmp_path: Path) -> Path:
    registry = load_registry(REGISTRY_PATH)
    envelopes = load_capture_bundle(DEMO_BUNDLE)
    now = dt.datetime(2026, 12, 4, 6, 0, 0, tzinfo=UTC)
    projection = assemble_projection(registry, envelopes, now=now, projection_mode="fixture")
    path = tmp_path / "projection.json"
    path.write_text(json.dumps(projection), encoding="utf-8")
    return path


def _request(
    app: OpsViewApplication, method: str, path: str, query: str = ""
) -> tuple[int, dict | bytes]:
    status_holder: list[str] = []

    def start_response(status: str, headers: list) -> None:
        status_holder.append(status)

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
    }
    body = b"".join(app(environ, start_response))
    code = int(status_holder[0].split()[0])
    try:
        return code, json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return code, body


class TestReadOnlyG1:
    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    def test_write_methods_rejected_everywhere(self, demo_projection: Path, method: str) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        for path in [
            "/ops/v1/tasks",
            "/ops/v1/obligations",
            "/ops/v1/attempts/x",
            "/ops/v1/resources-and-locks",
        ]:
            code, payload = _request(app, method, path)
            assert code == 405, (method, path, code)
            assert "read-only" in payload["error"]

    def test_no_trigger_routes_exist(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        for path in [
            "/ops/v1/tasks/p10.daily/trigger",
            "/ops/v1/rerun",
            "/ops/v1/dispatch",
            "/ops/v1/control",
            "/ops/v1/pause",
        ]:
            code, _payload = _request(app, "GET", path)
            assert code == 404, path

    def test_loopback_only_enforced_by_cli(self) -> None:
        from quanthus.scheduler.opsview.cli import main

        code = main(["serve", "--projection", "x.json", "--host", "0.0.0.0"])
        assert code == 2


class TestQueryEntries:
    def test_tasks_entry(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/tasks")
        assert code == 200
        assert payload["count"] >= 15
        kinds = {task["task_kind"] for task in payload["tasks"]}
        assert "p10.daily" in kinds
        assert "base26.f4_release_set" in kinds

    def test_tasks_filter_by_node_and_state(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/tasks", "node=OCI-US")
        assert code == 200
        assert all(task["node"] == "OCI-US" for task in payload["tasks"])
        assert payload["count"] >= 3

    def test_obligations_entry_and_backfill_filter(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/obligations", "backfill=true")
        assert code == 200
        ids = {item["obligation_id"] for item in payload["obligations"]}
        assert "p10-late-backfill:2026-12-02" in ids
        assert all(item["is_backfill"] or item["is_rerun"] for item in payload["obligations"])

    def test_obligations_outcome_filter(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(
            app, "GET", "/ops/v1/obligations", "business_outcome=COMPLETE_LATE"
        )
        assert payload["count"] == 1
        assert payload["obligations"][0]["receipt"]["receipt_id"] == "r4-final-receipt"

    def test_attempt_detail_with_evidence_chain(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/attempts/p10-late-backfill-20261202-r4")
        assert code == 200
        assert payload["platform_status"] == "SUCCEEDED"
        assert payload["receipts"][0]["receipt_id"] == "r4-final-receipt"
        assert payload["locks"]
        assert payload["evidence"]["source_id"]
        assert payload["input_manifest_sha256"].startswith("c01369e7")

    def test_attempt_unknown_404(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, _payload = _request(app, "GET", "/ops/v1/attempts/nonexistent")
        assert code == 404

    def test_resources_and_locks_entry(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/resources-and-locks")
        assert code == 200
        nodes = {node["node"] for node in payload["nodes"]}
        assert "CN02" in nodes and "OCI-US" in nodes
        oci = [node for node in payload["nodes"] if node["node"] == "OCI-US"][0]
        assert any(lock["lock_id"] == "BUILD.lock" for lock in oci["held_locks"])
        assert payload["conflicts"]
        assert payload["schedule"]["timers"]

    def test_sources_entry_reports_degraded_collectors(self, demo_projection: Path) -> None:
        app = OpsViewApplication(ProjectionStore(demo_projection))
        code, payload = _request(app, "GET", "/ops/v1/sources")
        assert code == 200
        statuses = {s["source_id"]: s["freshness"] for s in payload["sources"]}
        assert statuses["kernel-pg-20261204T0558"] == "UNVERIFIED"
        assert statuses["prefect-api-20261204T0558"] == "UNVERIFIED"


class TestDemoGolden:
    """The checked-in demo fixture must keep its documented shape."""

    def test_key_obligation_outcomes(self, demo_projection: Path) -> None:
        document = json.loads(demo_projection.read_text())
        outcomes = {
            item["obligation_id"]: item["business_outcome"] for item in document["obligations"]
        }
        assert outcomes["p10-daily:2026-12-03"] == "COMPLETE_ON_TIME"
        assert outcomes["p10-recovery:2026-12-03"] == "RETRY_WAIT"
        assert outcomes["p10-late-backfill:2026-12-02"] == "COMPLETE_LATE"
        assert outcomes["p12-daily:2026-12-03"] == "RETRY_WAIT"
        assert outcomes["p11-759-control:2026-12-04:05:55"] == "COMPLETE_ON_TIME"
        assert outcomes["p11-759-seal:2026-12-04"] == "PENDING"

    def test_recovery_receipt_missing_flag(self, demo_projection: Path) -> None:
        document = json.loads(demo_projection.read_text())
        recovery = [
            item
            for item in document["obligations"]
            if item["obligation_id"] == "p10-recovery:2026-12-03"
        ][0]
        assert recovery["receipt_status"] == "MISSING"
        assert recovery["platform_status"] == "FAILED"

    def test_backfill_groups_attempts_under_one_obligation(self, demo_projection: Path) -> None:
        document = json.loads(demo_projection.read_text())
        backfill = [
            item
            for item in document["obligations"]
            if item["obligation_id"] == "p10-late-backfill:2026-12-02"
        ][0]
        assert sorted(backfill["attempt_ids"]) == [
            "p10-late-backfill-20261202-r3",
            "p10-late-backfill-20261202-r4",
        ]
        assert backfill["is_backfill"] is True

    def test_conflict_fixture_visible(self, demo_projection: Path) -> None:
        document = json.loads(demo_projection.read_text())
        overlap = [c for c in document["conflicts"] if c["conflict_type"] == "window_overlap"]
        assert overlap
        assert any("p12.smoke_drill" in c["tasks"] for c in overlap)

    def test_no_write_surface_in_control_entries(self, demo_projection: Path) -> None:
        document = json.loads(demo_projection.read_text())
        for task in document["tasks"]:
            for entry in task["control"]:
                assert entry["write_enabled"] is False
                assert "endpoint" not in entry
                assert "url" not in entry
