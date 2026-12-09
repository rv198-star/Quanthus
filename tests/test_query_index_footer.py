"""Focused regression for the query index footer contract.

Covers the exact defect class of P10-DATA-BASE261-QUERY-INDEX-001: an index
entry inherited from a previous release must be detected as drifted when the
rewritten object has different rows/row_groups/range bounds; a faithful entry
must validate clean; empty tables keep null bounds; missing statistics and
missing range columns fail closed.
"""
import pytest

pa = pytest.importorskip("pyarrow")
import pyarrow.parquet as pq

from quanthus.pipelines.securities_warehouse.query_index_footer import (
    QueryIndexError,
    measure_parquet_footer,
    rebuild_file_entry,
    validate_index_entry,
)


def _write(path, rows):
    schema = pa.schema(
        [
            pa.field("observation_start", pa.timestamp("us", tz="UTC"), nullable=False),
            pa.field("value", pa.int64(), nullable=True),
        ]
    )
    table = pa.Table.from_pylist(rows, schema=schema)
    pq.write_table(table, path, row_group_size=2)


def _rows(dates):
    from datetime import datetime, timezone

    return [
        {"observation_start": datetime.fromisoformat(d).replace(tzinfo=timezone.utc), "value": i}
        for i, d in enumerate(dates)
    ]


def test_footer_measurement_exact(tmp_path):
    p = tmp_path / "part-001.parquet"
    _write(p, _rows(["2026-11-26T16:00:00", "2026-11-27T16:00:00", "2026-11-29T16:00:00", "2026-11-29T16:00:00"]))
    m = measure_parquet_footer(p, range_column="observation_start")
    assert m["rows"] == 4
    assert m["row_groups"] == 2
    assert m["range_max"] == "2026-11-29T16:00:00+00:00"
    assert m["range_min"] == "2026-11-26T16:00:00+00:00"


def test_inherited_stale_entry_detected(tmp_path):
    p = tmp_path / "part-001.parquet"
    _write(p, _rows(["2026-11-26T16:00:00", "2026-11-29T16:00:00", "2026-11-29T16:00:00"]))
    measured = measure_parquet_footer(p, range_column="observation_start")
    stale = {
        "rows": 2,
        "row_groups": 1,
        "range_min": "2026-11-26T16:00:00+00:00",
        "range_max": "2026-11-26T16:00:00+00:00",
    }
    assert sorted(validate_index_entry(measured, stale)) == ["range_max", "row_groups", "rows"]


def test_faithful_entry_validates_clean(tmp_path):
    p = tmp_path / "part-001.parquet"
    _write(p, _rows(["2026-11-26T16:00:00", "2026-11-29T16:00:00"]))
    measured = measure_parquet_footer(p, range_column="observation_start")
    entry = rebuild_file_entry(p, range_column="observation_start", index_path="x/part-001.parquet")
    assert validate_index_entry(measured, entry) == []


def test_empty_table_null_bounds(tmp_path):
    p = tmp_path / "empty.parquet"
    _write(p, [])
    m = measure_parquet_footer(p, range_column="observation_start")
    assert m["rows"] == 0
    assert m["range_min"] is None and m["range_max"] is None


def test_missing_range_column_fails_closed(tmp_path):
    p = tmp_path / "part-001.parquet"
    _write(p, _rows(["2026-11-26T16:00:00"]))
    with pytest.raises(QueryIndexError):
        measure_parquet_footer(p, range_column="no_such_column")


def test_missing_file_fails_closed(tmp_path):
    with pytest.raises(QueryIndexError):
        measure_parquet_footer(tmp_path / "absent.parquet", range_column="observation_start")
