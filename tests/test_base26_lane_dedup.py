"""Directed tests for lane-projection deduplication v2 (dispatch materialization-capacity).

Covers: reference/drop/filter classification with byte counters, no re-encoding of
pure members, foreign drops, vacuous references, movable filtered members forwarded
by rename, tamper fail-closed, whole-table-empty placeholder derivation.
"""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    LaneProjectionTransfer,
    lane_project_composition,
)
from quanthus.pipelines.securities_warehouse.base_build_inputs import file_sha

LIN = {"record_source": "src", "source_revision": "rev", "source_artifact_sha256": "art"}


class _ShimBudget:
    """duckdb-connection shim: lane lineage recomputation needs destination/check only."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._connections = []

    def destination(self, path):
        return Path(path)

    def check(self, reserve=0, extra_rss=0):
        return None


def _bar_schema():
    return pa.schema([
        ("interval_size", pa.string()),
        ("security_id", pa.string()),
        ("close", pa.float64()),
        ("record_source", pa.string()),
        ("source_revision", pa.string()),
        ("source_artifact_sha256", pa.string()),
    ])


def _write_bars(path: Path, freqs: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if freqs:
        rows = [dict(interval_size=f, security_id="000001", close=float(i), **LIN) for i, f in enumerate(freqs)]
        pq.write_table(pa.Table.from_pylist(rows, schema=_bar_schema()), path)
    else:
        pq.write_table(pa.Table.from_batches([], schema=_bar_schema()), path)


def _write_ref(path: Path, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = [dict(key=i, **LIN) for i in range(rows)]
    pq.write_table(pa.Table.from_pylist(data), path)


def _item(path: Path, name: str, table: str, partition: str, rows: int, source_id: str = "predecessor") -> dict:
    return {
        "path": name, "table": table, "partition": partition, "rows": rows,
        "size_bytes": path.stat().st_size, "sha256": file_sha(path), "source_id": source_id,
    }


def _fixture(tmp_path: Path):
    pred = tmp_path / "pred"
    delta = tmp_path / "delta"
    proj = tmp_path / "proj"
    pred.mkdir()
    delta.mkdir()
    _write_bars(pred / "pure-lane.parquet", ["1d"] * 4)
    _write_bars(pred / "pure-foreign.parquet", ["5m"] * 6)
    _write_bars(pred / "mixed.parquet", ["1d", "5m", "1d", "5m"])
    _write_bars(pred / "vacuous.parquet", [])
    _write_ref(pred / "ref.parquet", 3)
    bars = [
        _item(pred / "pure-lane.parquet", "pure-lane.parquet", "dwd_security_bar", "interval_size=1d", 4),
        _item(pred / "pure-foreign.parquet", "pure-foreign.parquet", "dwd_security_bar", "interval_size=5m", 6),
        _item(pred / "mixed.parquet", "mixed.parquet", "dwd_security_bar", "interval_size=1d", 4),
        _item(pred / "vacuous.parquet", "vacuous.parquet", "dwd_security_bar", "interval_size=1d", 0),
    ]
    refs = [_item(pred / "ref.parquet", "ref.parquet", "dwd_security", "all", 3)]
    plan = {
        "purpose": "x", "through_date": "2026-10-13", "timezone": "Asia/Shanghai",
        "sources": {"predecessor": {"root": str(pred), "descriptor": "MATERIALIZATION.json",
                                    "descriptor_sha256": "sha256:" + "0" * 63 + "1",
                                    "role": "retained_native", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"}},
        "tables": {
            "dwd_security_bar": {
                "source_ids": ["predecessor"], "files": bars,
                "expected_partition_rows": {"interval_size=1d": 8, "interval_size=5m": 6},
                "rows": 14, "admitted_lineage": [["src", "rev", "art"]],
                "lineage_by_source": {"predecessor": [["src", "rev", "art"]]},
            },
            "dwd_security": {
                "source_ids": ["predecessor"], "files": refs,
                "expected_partition_rows": {"all": 3}, "rows": 3,
                "admitted_lineage": [["src", "rev", "art"]],
                "lineage_by_source": {"predecessor": [["src", "rev", "art"]]},
            },
        },
        "table_dispositions": {},
    }
    return pred, delta, proj, plan


def test_pure_members_referenced_without_reencode(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    bar = out["tables"]["dwd_security_bar"]
    pure = next(i for i in bar["files"] if i["path"] == "pure-lane.parquet")
    assert pure["source_id"] == "predecessor"
    assert pure["lane_projection"] == "referenced_pure_lane_rows"
    assert pure["sha256"] == file_sha(pred / "pure-lane.parquet")
    # only the mixed member is written into the projection root
    written = sorted(str(p.relative_to(proj)) for p in proj.rglob("*.parquet"))
    assert written == ["dwd_security_bar/dwd_security_bar-2.parquet"]
    assert out["lane_projection_counters"]["referenced_pure_lane"]["files"] == 1
    assert out["lane_projection_counters"]["dropped_pure_foreign"]["files"] == 1
    assert out["lane_projection_counters"]["dropped_pure_foreign"]["bytes"] == (pred / "pure-foreign.parquet").stat().st_size


def test_foreign_partition_dropped_from_census(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    bar = out["tables"]["dwd_security_bar"]
    assert "interval_size=5m" not in bar["expected_partition_rows"]
    assert bar["rows"] == 4 + 2  # pure lane rows + mixed lane rows
    assert not any(i["path"] == "pure-foreign.parquet" for i in bar["files"])


def test_mixed_member_filtered_with_upstream_identity(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    bar = out["tables"]["dwd_security_bar"]
    filtered = next(i for i in bar["files"] if i["source_id"] == "lane_projection")
    assert filtered["rows"] == 2
    assert filtered["upstream_path"] == "mixed.parquet"
    assert filtered["upstream_sha256"] == file_sha(pred / "mixed.parquet")
    assert filtered["job_local_movable"] is True
    table = pq.read_table(proj / filtered["path"])
    assert set(table.column("interval_size").to_pylist()) == {"1d"}


def test_interval_free_and_vacuous_referenced(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    ref = out["tables"]["dwd_security"]["files"][0]
    assert ref["source_id"] == "predecessor"
    assert ref["lane_projection"] == "referenced_no_interval_column"
    bar = out["tables"]["dwd_security_bar"]
    vacuous = next(i for i in bar["files"] if i["path"] == "vacuous.parquet")
    assert vacuous["lane_projection"] == "referenced_vacuous_zero_rows"
    assert vacuous["source_id"] == "predecessor"


def test_lane_projection_transfer_moves_instead_of_copy(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    output = tmp_path / "attempt" / "DWD"
    transfer = LaneProjectionTransfer(root=proj, plan=out, output=output)
    filtered = next(i for i in out["tables"]["dwd_security_bar"]["files"] if i["source_id"] == "lane_projection")
    source_path = proj / filtered["path"]
    target_dir = tmp_path / "attempt" / "DWD" / "payload" / "dwd_security_bar" / "interval_size=1d"
    target_dir.mkdir(parents=True)
    target = target_dir / "part-000000.parquet"
    assert transfer.move(filtered, target) is True
    assert target.exists() and file_sha(target) == filtered["sha256"]
    assert not source_path.exists()  # renamed, not copied
    # a non-movable reference is never moved
    ref = out["tables"]["dwd_security"]["files"][0]
    assert transfer.move(ref, target_dir / "part-000001.parquet") is False


def test_lane_projection_transfer_refuses_tampered_member(tmp_path):
    pred, delta, proj, plan = _fixture(tmp_path)
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    filtered = next(i for i in out["tables"]["dwd_security_bar"]["files"] if i["source_id"] == "lane_projection")
    target = proj / filtered["path"]
    original = target.read_bytes()
    target.write_bytes(original + b"tamper")
    with pytest.raises(BoundedError):
        LaneProjectionTransfer(root=proj, plan=out, output=tmp_path / "attempt" / "DWD")
    target.write_bytes(original)  # restore for hygiene


def test_empty_table_placeholder_from_foreign_schema(tmp_path):
    pred = tmp_path / "pred"
    delta = tmp_path / "delta"
    proj = tmp_path / "proj"
    pred.mkdir()
    delta.mkdir()
    _write_bars(pred / "foreign-only.parquet", ["5m"] * 3)
    files = [_item(pred / "foreign-only.parquet", "foreign-only.parquet", "dwd_index_bar", "interval_size=5m", 3)]
    plan = {
        "purpose": "x", "through_date": "2026-10-13", "timezone": "Asia/Shanghai",
        "sources": {"predecessor": {"root": str(pred), "descriptor": "MATERIALIZATION.json",
                                    "descriptor_sha256": "sha256:" + "0" * 63 + "1",
                                    "role": "retained_native", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"}},
        "tables": {
            "dwd_index_bar": {
                "source_ids": ["predecessor"], "files": files,
                "expected_partition_rows": {"interval_size=5m": 3}, "rows": 3,
                "admitted_lineage": [["src", "rev", "art"]],
                "lineage_by_source": {"predecessor": [["src", "rev", "art"]]},
            },
        },
        "table_dispositions": {},
    }
    out = lane_project_composition(predecessor=pred, delta=delta, plan=plan, frequency="1d",
                                   projection_root=proj, rules={}, budget=_ShimBudget(tmp_path / "jr"))
    entry = out["tables"]["dwd_index_bar"]
    assert entry["rows"] == 0
    assert entry["expected_partition_rows"] == {"empty": 0}
    assert len(entry["files"]) == 1
    placeholder = entry["files"][0]
    assert placeholder["partition"] == "empty"
    assert placeholder["rows"] == 0
    # schema-carrying empty parquet exists either as reference or projection write
    assert placeholder["size_bytes"] > 0

