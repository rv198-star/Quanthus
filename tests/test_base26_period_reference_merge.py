"""Directed regression for the period-merge reference-version fold.

The real November 2026 failure mode: every daily replay re-mints the same
target-day listing overlay row byte-for-byte, so the period merge must fold
exactly identical same-version copies across deliveries while every shared
normalize_versions guard keeps ruling unchanged.
"""

from __future__ import annotations

import contextlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from quanthus.pipelines.securities_warehouse.base22_bounded import Budget, Limits
from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
from quanthus.pipelines.securities_warehouse.base_build_standard_daily import (
    _fold_reference_versions,
)

TABLE = "dwd_company_identifier"


def _schema():
    schemas = image_schemas(
        json.loads(Path("config/pipelines/dwd-domain-model.v1.json").read_text()),
        json.loads(Path("config/pipelines/dwd-domain-model.v1.1-extension.json").read_text()),
    )
    return schemas


def _row(*, artifact: str = "a" * 64, suffix: str = ""):
    return {
        "record_source": "baostock.query_all_stock+query_stock_basic",
        "source_record_id": "security_master.parquet#code=001381" + suffix,
        "source_revision": "p10-target-day-listing-overlay-v1",
        "source_artifact_sha256": artifact,
        "knowledge_from": datetime(2026, 11, 6, 9, 31, 9, tzinfo=timezone.utc),
        "knowledge_to": None,
        "effective_from": datetime(2026, 11, 2, 16, tzinfo=timezone.utc),
        "effective_to": None,
        "company_id": "company_x" + suffix,
        "identifier_namespace": "CNINFO_ORG_ID",
        "identifier_value": "9900063630" + suffix,
        "identifier_authority": "cninfo",
    }


def _write(path: Path, rows: list[dict], schema) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)


@contextlib.contextmanager
def _budget(tmp_path: Path):
    limits = Limits(
        allocated_bytes=64 * 1024**2,
        temp_bytes=32 * 1024**2,
        free_floor_bytes=1024**2,
        rss_bytes=2 * 1024**3,
        wall_seconds=30,
    )
    with Budget(tmp_path / "job", [], limits) as budget:
        yield budget, budget.root / "merged"


def _contribute(tmp_path: Path, tables, contributions, schema, day_rows):
    for day, rows in day_rows:
        path = tmp_path / "replay" / day / "reference" / TABLE / "part-00000.parquet"
        _write(path, [dict(row) for row in rows], schema)
        tables[TABLE].append(path)
        contributions[TABLE].append(
            {"day": day, "path": path, "parent_daily": "sha256:" + day[-2:] * 32}
        )


def test_three_delivery_byte_identical_version_folds_to_one(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    row = _row()
    _contribute(
        tmp_path, tables, contributions, schema,
        [("2026-11-06", [row]), ("2026-11-07", [row]), ("2026-11-08", [row])],
    )
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    entry = evidence[TABLE]
    assert entry["rows_before"] == 3
    assert entry["rows_after"] == 1
    assert entry["folded"] == 2
    assert len(entry["groups"]) == 1
    group = entry["groups"][0]
    assert group["days"] == ["2026-11-06", "2026-11-07", "2026-11-08"]
    assert len(group["parent_dailies"]) == 3
    assert len(group["replay_members"]) == 3
    assert len(tables[TABLE]) == 1
    assert pq.ParquetFile(tables[TABLE][0]).read().to_pylist() == [row]


def test_same_package_duplicate_is_never_folded(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    row = _row()
    # two identical copies inside each package: poisoned, must pass through so
    # normalize_versions fails them as same-source duplicates downstream
    _contribute(
        tmp_path, tables, contributions, schema,
        [("2026-11-06", [row, row]), ("2026-11-07", [row, row])],
    )
    original = list(tables[TABLE])
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    entry = evidence[TABLE]
    assert entry["rows_after"] == 4
    assert entry["folded"] == 0
    assert tables[TABLE] == original


def test_same_business_key_different_lineage_is_not_folded(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    first, second = _row(artifact="a" * 64), _row(artifact="b" * 64)
    _contribute(
        tmp_path, tables, contributions, schema,
        [("2026-11-06", [first]), ("2026-11-07", [second])],
    )
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    assert evidence[TABLE]["rows_after"] == 2
    assert evidence[TABLE]["folded"] == 0


def test_closed_knowledge_interval_copy_is_not_folded(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    open_row = _row()
    closed_row = dict(open_row)
    closed_row["knowledge_to"] = datetime(2026, 11, 9, tzinfo=timezone.utc)
    _contribute(
        tmp_path, tables, contributions, schema,
        [("2026-11-06", [open_row]), ("2026-11-07", [closed_row])],
    )
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    assert evidence[TABLE]["rows_after"] == 2
    assert evidence[TABLE]["folded"] == 0


def test_single_delivery_tables_pass_through_untouched(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    _contribute(
        tmp_path, tables, contributions, schema, [("2026-11-06", [_row()])]
    )
    original = list(tables[TABLE])
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    assert tables[TABLE] == original
    assert evidence[TABLE]["folded"] == 0


def test_distinct_identities_within_period_are_preserved(tmp_path):
    schemas = _schema()
    schema = schemas[TABLE]
    tables = {TABLE: []}
    contributions = {TABLE: []}
    first, second = _row(suffix=""), _row(suffix="2")
    _contribute(
        tmp_path, tables, contributions, schema,
        [("2026-11-06", [first]), ("2026-11-07", [second])],
    )
    with _budget(tmp_path) as (budget, merged):
        evidence = _fold_reference_versions(tables, contributions, schemas, merged, budget)
    assert evidence[TABLE]["rows_after"] == 2
    assert evidence[TABLE]["folded"] == 0
