"""Reference merge injection tests: full seam from selection evidence to rewired plan.

Synthetic structural fixtures with real parquet bytes - the merge math runs in
duckdb exactly as the production path does, only the trees are tiny.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pyarrow as pa
import pyarrow.parquet as pq

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
    inject_hist1d_reference_merge,
)

TS = pa.timestamp("us", tz="UTC")


def _ts(y, m=1, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def _row(key_id, eff, *, value="v", method="M", src="srcA", rev="revA", art="artifact-sha", kf=None):
    return {
        "record_source": src,
        "source_record_id": key_id + "-rec",
        "source_revision": rev,
        "source_artifact_sha256": art,
        "knowledge_from": kf or _ts(2026, 8, 4),
        "knowledge_to": None,
        "effective_from": eff,
        "effective_to": None,
        "business_id": key_id,
        "adjustment_method": method,
        "factor_value": value,
    }


def _schema():
    return pa.schema([
        ("record_source", pa.string()),
        ("source_record_id", pa.string()),
        ("source_revision", pa.string()),
        ("source_artifact_sha256", pa.string()),
        ("knowledge_from", TS),
        ("knowledge_to", TS),
        ("effective_from", TS),
        ("effective_to", TS),
        ("business_id", pa.string()),
        ("adjustment_method", pa.string()),
        ("factor_value", pa.string()),
    ])


def write_parquet(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=_schema()), path, compression="zstd")
    return path


def write_table(root: Path, table: str, rows) -> list[dict]:
    target = root / "payload" / table / "all" / "part-000000.parquet"
    write_parquet(target, rows)
    data = target.read_bytes()
    return [{
        "path": target.relative_to(root).as_posix(),
        "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
    }]


def build_predecessor(root: Path, tables: dict[str, list]) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    layout = {}
    for table, rows in tables.items():
        files = write_table(root, table, rows)
        out = []
        for row in files:
            nrows = pq.ParquetFile(root / row["path"]).metadata.num_rows
            out.append({
                "path": row["path"], "table": table, "partition": "all",
                "rows": nrows, "size_bytes": row["size_bytes"], "sha256": row["sha256"],
                "source_id": "predecessor",
            })
        layout[table] = {"files": out, "expected_partition_rows": {"all": sum(f["rows"] for f in out)}}
    record = {"layout": layout}
    (root / "MATERIALIZATION.json").write_text(json.dumps(record))
    (root / "manifest.json").write_text(json.dumps({"kind": "x"}))
    return record


def build_hist(root: Path, tables: dict[str, list]) -> list[dict]:
    root.mkdir(parents=True, exist_ok=True)
    files = []
    for table, rows in tables.items():
        files.extend(write_table(root, table, rows))
    # control documents required by read_hist1d_lineage
    controls = {
        "PROVENANCE.json": {
            "release_code_revision": "a" * 40,
            "hist_manifest_sha256": "7" * 64,
            "hist_revision": "0824ed0bcec6b979777a387a41ca3a8c0e491098",
            "base251_manifest_sha256": "8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef",
            "base251_revision": "1923c874b43d47e69190a6dc9546e6fd8f3d1ca3",
        },
        "contract.json": {
            "parents": {
                "historical": {"revision": "x", "manifest_sha256": "7" * 64},
                "modern": {"revision": "y", "manifest_sha256": "8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef"},
            },
            "scope": {"business_through": "2026-10-31", "cutover": "2020-01-01"},
        },
        "QUALITY.json": {"scope": {"first_date": "1990-12-19", "last_date": "2026-10-30", "row_count": 5}, "table_rows": {}},
        "MATERIALIZATION.json": {"table_rows": {}, "source_bar_bytes_preserved": True},
    }
    members = []
    for name, body in controls.items():
        data = json.dumps(body).encode()
        (root / name).write_bytes(data)
        members.append({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    for row in files:
        members.append({"path": row["path"], "bytes": row["size_bytes"], "sha256": row["sha256"].removeprefix("sha256:")})
    manifest = {"schema_version": "quanthus.hist-1d.manifest.v1", "members": members}
    (root / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
    return files


class _FakeInputs:
    def __init__(self, selection, roots):
        self.frozen = {"content": {"selection": selection}}
        self.roots = roots


class _BudgetShim:
    def __init__(self, root: Path):
        self.root = root
        self._connections = []

    def destination(self, path: Path) -> Path:
        return Path(path)

    def begin_stage(self, name: str) -> None:
        return None


T = "dwd_security_status_interval"
F = "dwd_adjustment_factor"
PRED_SHA = "sha256:8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef"


def _assembly(tmp_path):
    base_rows = [_row("k1", _ts(2020), value="1.0")]
    hist_rows = base_rows + [_row("k1", _ts(1997), value="0.5", rev="revB")]
    fb = [_row("k1", _ts(2018), value="1.0", method="BACK_ADJUSTMENT")]
    fh = [_row("k2", _ts(2014), value="0.9", method="PROVIDER_ADJUST_FACTOR")]
    pred = tmp_path / "pred"
    record = build_predecessor(pred, {T: base_rows, F: fb})
    hist = tmp_path / "hist"
    hist_files = build_hist(hist, {T: hist_rows, F: fh})
    selection = {
        "packages": [{"id": "base-dwd", "role": "dwd", "day": None, "manifest_sha256": PRED_SHA}],
        "evidence": [{"id": "hist1d-v2", "purpose": "historical_input", "files": hist_files, "parent_manifests": [PRED_SHA]}],
    }
    inputs = _FakeInputs(selection, {"base-dwd": str(pred), "hist1d-v2": str(hist)})
    binding = {"predecessor_manifest_sha256": PRED_SHA, "predecessor_through": "2026-10-31"}
    plan = {
        "purpose": "x", "through_date": "2026-11-30", "timezone": "Asia/Shanghai",
        "sources": {"predecessor": {"root": str(pred), "descriptor": "MATERIALIZATION.json", "descriptor_sha256": "sha256:" + "0" * 64, "role": "retained_native", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"}},
        "tables": {},
        "table_dispositions": {},
    }
    for table in (T, F):
        files = [dict(item) for item in record["layout"][table]["files"]]
        counts = {}
        for item in files:
            counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
        plan["tables"][table] = {
            "source_ids": ["predecessor"], "files": files,
            "expected_partition_rows": counts, "rows": sum(counts.values()),
            "admitted_lineage": [], "lineage_by_source": {"predecessor": []},
        }
        plan["table_dispositions"][table] = {}
    rules = {"tables": {T: {"business_key": ["business_id", "effective_from"]}, F: {"business_key": ["business_id", "effective_from"]}}}
    return inputs, binding, plan, rules, hist, pred


def test_reference_merge_end_to_end(tmp_path):
    inputs, binding, plan, rules, hist, pred = _assembly(tmp_path)
    budget = _BudgetShim(tmp_path / "jobwork")
    (tmp_path / "jobwork").mkdir()
    merge_root = tmp_path / "jobwork" / "merge"
    out = inject_hist1d_reference_merge(
        plan, inputs=inputs, binding=binding, merge_root=merge_root, rules=rules, budget=budget,
    )
    st = out["tables"][T]
    assert st["source_ids"] == ["hist1d"]
    assert st["rows"] == 2
    assert st["reference_merge"]["class"] == "HIST_SUPERSET_REPLACEMENT"
    assert st["reference_merge"]["predecessor_rows_contained"] == 1
    fa = out["tables"][F]
    assert fa["source_ids"] == ["hist_reference_merge"]
    assert fa["rows"] == 2
    merged = merge_root / fa["files"][0]["path"]
    assert merged.is_file()
    # merge manifest written and hash-pinned
    assert (merge_root / "MERGE-MANIFEST.json").is_file()
    src = out["sources"]["hist_reference_merge"]
    assert src["descriptor"] == "MERGE-MANIFEST.json"
    assert src["descriptor_sha256"].startswith("sha256:")
    assert src["role"] == "qualified_domain_output"
    # lineage recomputed from physical bytes
    lineage = st["lineage_by_source"]["hist1d"]
    assert any(row[0] == "srcA" for row in lineage)
    merged_rows = pq.ParquetFile(merged).read().to_pylist()
    assert sorted(r["business_id"] for r in merged_rows) == ["k1", "k2"]


def test_reference_merge_fails_on_wrong_parent(tmp_path):
    inputs, binding, plan, rules, hist, pred = _assembly(tmp_path)
    binding = dict(binding, predecessor_manifest_sha256="sha256:" + "9" * 64)
    budget = _BudgetShim(tmp_path / "jobwork")
    (tmp_path / "jobwork").mkdir()
    with pytest.raises(BoundedError, match="BASE26_HIST1D_PARENT_MANIFEST_MISMATCH"):
        inject_hist1d_reference_merge(
            plan, inputs=inputs, binding=binding, merge_root=tmp_path / "jobwork" / "merge", rules=rules, budget=budget,
        )
