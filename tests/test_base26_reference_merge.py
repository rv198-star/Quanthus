"""Reference merge directed tests: containment, byte-inheritance, union and negatives.

Synthetic structural fixtures only - tiny parquet trees with warehouse-shaped
columns, no market rows.  Real-input proof runs in the pinned Linux container.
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
from quanthus.pipelines.securities_warehouse.base26_reference_merge import (
    BYTE_INHERITED_TABLES,
    classify_hist_reference_tables,
    hist_reference_files,
    merge_union_table,
    recompute_lineage,
    rewire_reference_tables,
)

TS = pa.timestamp("us", tz="UTC")


def _ts(y, m=1, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def _row(key_id, eff, *, value="v", method=None, src="srcA", rev="revA", art="a" * 8, kf=None, kt=None, eff_to=None):
    return {
        "record_source": src,
        "source_record_id": key_id + "-rec",
        "source_revision": rev,
        "source_artifact_sha256": art,
        "knowledge_from": kf or _ts(2026, 8, 4),
        "knowledge_to": kt,
        "effective_from": eff,
        "effective_to": eff_to,
        "business_id": key_id,
        "adjustment_method": method if method is not None else "M",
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
    table = pa.Table.from_pylist(rows, schema=_schema())
    pq.write_table(table, path, compression="zstd")
    return path


def hist_row(path: Path, rel: str):
    return {
        "path": rel,
        "sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        "size_bytes": path.stat().st_size,
    }


def table_files(root: Path, table: str):
    base = root / "payload" / table
    rows = []
    for p in sorted(base.rglob("*.parquet")):
        rel = p.relative_to(root).as_posix()
        rows.append(hist_row(p, rel))
    return rows


def make_input(root: Path, table: str, rows) -> list[dict]:
    target = root / "payload" / table / "all" / "part-000000.parquet"
    write_parquet(target, rows)
    return table_files(root, table)


def layout_for(root: Path, table: str) -> dict:
    files = []
    for row in table_files(root, table):
        nrows = pq.ParquetFile(root / row["path"]).metadata.num_rows
        files.append({
            "path": row["path"], "table": table, "partition": "all",
            "rows": nrows, "size_bytes": row["size_bytes"], "sha256": row["sha256"],
        })
    return {"files": files, "expected_partition_rows": {"all": sum(f["rows"] for f in files)}}


import duckdb


def connection():
    con = duckdb.connect()
    yield con
    con.close()


@pytest.fixture
def conn():
    con = duckdb.connect()
    try:
        yield con
    finally:
        con.close()


T = "dwd_security_status_interval"
F = "dwd_adjustment_factor"


def test_superset_containment_classifies(tmp_path, conn):
    base_rows = [_row("k1", _ts(2020), value="1.0"), _row("k2", _ts(2021), value="2.0")]
    hist_rows = base_rows + [_row("k1", _ts(1997), value="0.5")]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hf = make_input(hist, T, hist_rows)
    layout = {T: layout_for(base, T) if make_input(base, T, base_rows) else None}
    census = classify_hist_reference_tables(
        hist_root=hist,
        by_table=hist_reference_files(hf),
        predecessor=base,
        predecessor_layout=layout,
        connection=conn,
    )
    assert census[T]["class"] == "HIST_SUPERSET_REPLACEMENT"
    assert census[T]["predecessor_rows_contained"] == 2
    assert census[T]["hist_rows"] == 3
    assert census[T]["hist_only_rows"] == 1


def test_superset_incomplete_fails_closed(tmp_path, conn):
    base_rows = [_row("k1", _ts(2020), value="1.0"), _row("k2", _ts(2021), value="2.0")]
    hist_rows = [base_rows[0]]  # second base row missing: rewrite would lose it
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hf = make_input(hist, T, hist_rows)
    layout = {T: layout_for(base, T) if make_input(base, T, base_rows) else None}
    with pytest.raises(BoundedError, match="BASE26_REFERENCE_REPLACEMENT_INCOMPLETE"):
        classify_hist_reference_tables(
            hist_root=hist, by_table=hist_reference_files(hf),
            predecessor=base, predecessor_layout=layout, connection=conn,
        )


def test_byte_inherited_equal_passes(tmp_path, conn):
    rows = [_row("k1", _ts(2020), value="1.0")]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    target_h = hist / "payload" / "dwd_security" / "all" / "part-000000.parquet"
    target_b = base / "payload" / "dwd_security" / "all" / "part-000000.parquet"
    write_parquet(target_h, rows)
    target_b.parent.mkdir(parents=True, exist_ok=True)
    target_b.write_bytes(target_h.read_bytes())
    hf = table_files(hist, "dwd_security")
    layout = {"dwd_security": layout_for(base, "dwd_security")}
    census = classify_hist_reference_tables(
        hist_root=hist, by_table=hist_reference_files(hf),
        predecessor=base, predecessor_layout=layout, connection=conn,
    )
    assert census["dwd_security"]["class"] == "BYTE_INHERITED"
    assert census["dwd_security"]["byte_equal_files"] == 1


def test_byte_inherited_drift_fails_closed(tmp_path, conn):
    rows = [_row("k1", _ts(2020), value="1.0")]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    write_parquet(hist / "payload" / "dwd_security" / "all" / "part-000000.parquet", rows)
    write_parquet(base / "payload" / "dwd_security" / "all" / "part-000000.parquet",
                  [_row("k1", _ts(2020), value="CHANGED")])
    hf = table_files(hist, "dwd_security")
    layout = {"dwd_security": layout_for(base, "dwd_security")}
    with pytest.raises(BoundedError, match="BASE26_REFERENCE_BYTE_INHERITED_DRIFT"):
        classify_hist_reference_tables(
            hist_root=hist, by_table=hist_reference_files(hf),
            predecessor=base, predecessor_layout=layout, connection=conn,
        )


def test_undeclared_hist_table_fails_closed(tmp_path, conn):
    rows = [_row("k1", _ts(2020))]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hf = make_input(hist, "dwd_security_identifier", rows)
    layout = {"dwd_security_identifier": layout_for(base, "dwd_security_identifier") if make_input(base, "dwd_security_identifier", rows) else None}
    with pytest.raises(BoundedError, match="BASE26_REFERENCE_TABLE_UNDECLARED"):
        classify_hist_reference_tables(
            hist_root=hist, by_table=hist_reference_files(hf),
            predecessor=base, predecessor_layout=layout, connection=conn,
        )


def test_union_merge_happy_and_deterministic(tmp_path, conn):
    base_rows = [
        _row("k1", _ts(2017), value="1.0", method="BACK_ADJUSTMENT"),
        _row("k1", _ts(2018), value="1.01", method="PROVIDER_ADJUST_FACTOR"),
    ]
    hist_rows = [
        _row("k1", _ts(2018), value="1.01", method="PROVIDER_ADJUST_FACTOR"),  # exact overlap
        _row("k2", _ts(2014), value="0.9", method="PROVIDER_ADJUST_FACTOR"),   # hist-only
    ]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hp = write_parquet(hist / "payload" / F / "all" / "part-000000.parquet", hist_rows)
    bp = write_parquet(base / "payload" / F / "all" / "part-000000.parquet", base_rows)
    out = tmp_path / "merge" / F / "merged-000000.parquet"
    receipt = merge_union_table(
        table=F, hist_files=[hp], predecessor_files=[bp],
        business_key=["business_id", "effective_from"], output=out, connection=conn,
    )
    assert receipt["predecessor_rows"] == 2
    assert receipt["hist_rows"] == 2
    assert receipt["exact_shared_rows"] == 1
    assert receipt["hist_only_rows"] == 1
    assert receipt["merged_rows"] == 3
    merged = pq.ParquetFile(out).read().to_pylist()
    keys = [(r["business_id"], r["adjustment_method"]) for r in merged]
    assert ("k1", "BACK_ADJUSTMENT") in keys
    assert keys.count(("k1", "PROVIDER_ADJUST_FACTOR")) == 1  # deduped, not doubled
    # deterministic rerun: identical bytes
    out2 = tmp_path / "merge2" / F / "merged-000000.parquet"
    receipt2 = merge_union_table(
        table=F, hist_files=[hp], predecessor_files=[bp],
        business_key=["business_id", "effective_from"], output=out2, connection=conn,
    )
    assert receipt2["sha256"] == receipt["sha256"]


def test_union_merge_conflict_fails_closed(tmp_path, conn):
    shared_key = _row("k1", _ts(2018), value="1.01", method="PROVIDER_ADJUST_FACTOR", kf=_ts(2026, 8, 4))
    conflict_value = dict(shared_key)
    conflict_value["factor_value"] = "DIFFERENT"
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hp = write_parquet(hist / "payload" / F / "all" / "part-000000.parquet", [conflict_value])
    bp = write_parquet(base / "payload" / F / "all" / "part-000000.parquet", [shared_key])
    with pytest.raises(BoundedError, match="BASE26_REFERENCE_UNION_KEY_CONFLICT"):
        merge_union_table(
            table=F, hist_files=[hp], predecessor_files=[bp],
            business_key=["business_id", "effective_from"],
            output=tmp_path / "merge" / F / "merged-000000.parquet", connection=conn,
        )


def test_union_merge_multiversion_rows_kept(tmp_path, conn):
    base_rows = [_row("k1", _ts(2018), value="1.0", method="M", kf=_ts(2026, 8, 4))]
    newer = _row("k1", _ts(2018), value="1.0", method="M", kf=_ts(2026, 11, 1), rev="revB")
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    hp = write_parquet(hist / "payload" / F / "all" / "part-000000.parquet", base_rows + [newer])
    bp = write_parquet(base / "payload" / F / "all" / "part-000000.parquet", base_rows)
    out = tmp_path / "merge" / F / "merged-000000.parquet"
    receipt = merge_union_table(
        table=F, hist_files=[hp], predecessor_files=[bp],
        business_key=["business_id", "effective_from"], output=out, connection=conn,
    )
    assert receipt["merged_rows"] == 2  # same business key, two knowledge versions


def test_recompute_lineage_ordering(tmp_path, conn):
    rows = [
        _row("k1", _ts(2018), src="zsrc", rev="r1", art="aaa"),
        _row("k2", _ts(2018), src="asrc", rev="r1", art="bbb"),
    ]
    p = write_parquet(tmp_path / "x.parquet", rows)
    lineage = recompute_lineage([p], conn)
    assert lineage == sorted(lineage)
    assert ("asrc", "r1", "bbb") in [tuple(r) for r in lineage]


def _plan_shell(table_files_map):
    tables = {}
    for table, files in table_files_map.items():
        counts = {}
        for item in files:
            counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
        tables[table] = {
            "source_ids": ["predecessor"],
            "files": files,
            "expected_partition_rows": counts,
            "rows": sum(counts.values()),
            "admitted_lineage": [["psrc", "prev", "part"]],
            "lineage_by_source": {"predecessor": [["psrc", "prev", "part"]]},
        }
    return {
        "purpose": "x", "through_date": "2026-11-30", "timezone": "Asia/Shanghai",
        "sources": {"predecessor": {"root": "/pred", "descriptor": "MATERIALIZATION.json", "descriptor_sha256": "sha256:" + "0" * 64, "role": "retained_native", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"}},
        "tables": tables,
        "table_dispositions": {t: {} for t in tables},
    }


def test_rewire_superset_and_union(tmp_path, conn):
    # superset table
    base_rows = [_row("k1", _ts(2020), value="1.0")]
    hist_rows = base_rows + [_row("k1", _ts(1997), value="0.5")]
    hist = tmp_path / "hist"
    base = tmp_path / "base"
    make_input(hist, T, hist_rows)
    make_input(base, T, base_rows)
    # union table
    fb = [_row("k1", _ts(2018), value="1.0", method="BACK_ADJUSTMENT")]
    fh = [_row("k2", _ts(2014), value="0.9", method="PROVIDER_ADJUST_FACTOR")]
    make_input(hist, F, fh)
    make_input(base, F, fb)
    (hist / "manifest.json").write_text(json.dumps({"schema_version": "quanthus.hist-1d.manifest.v1", "members": []}))
    all_hist_files = table_files(hist, T) + table_files(hist, F)
    census = classify_hist_reference_tables(
        hist_root=hist,
        by_table=hist_reference_files(all_hist_files),
        predecessor=base,
        predecessor_layout={T: layout_for(base, T), F: layout_for(base, F)},
        connection=conn,
    )
    plan = _plan_shell({
        T: [dict(item, source_id="predecessor") for item in layout_for(base, T)["files"]],
        F: [dict(item, source_id="predecessor") for item in layout_for(base, F)["files"]],
    })
    rules = {"tables": {T: {"business_key": ["business_id", "effective_from"]}, F: {"business_key": ["business_id", "effective_from"]}}}
    merge_root = tmp_path / "merge-root"
    out = rewire_reference_tables(
        plan, hist_root=hist, hist_files=all_hist_files, predecessor=base,
        census=census, merge_root=merge_root, connection=conn, rules=rules,
    )
    st = out["tables"][T]
    assert st["source_ids"] == ["hist1d"]
    assert st["rows"] == 2
    assert st["files"][0]["sha256"] == table_files(hist, T)[0]["sha256"]
    assert st["lineage_by_source"]["hist1d"]
    fa = out["tables"][F]
    assert fa["source_ids"] == ["hist_reference_merge"]
    assert fa["rows"] == 2  # 1 base-only + 1 hist-only, zero shared
    merged_file = merge_root / fa["files"][0]["path"]
    assert merged_file.is_file()
    assert out["sources"]["hist1d"]["root"] == str(hist)
    assert out["sources"]["hist_reference_merge"]["root"] == str(merge_root)
    merged_rows = pq.ParquetFile(merged_file).read().to_pylist()
    assert sorted(r["business_id"] for r in merged_rows) == ["k1", "k2"]
