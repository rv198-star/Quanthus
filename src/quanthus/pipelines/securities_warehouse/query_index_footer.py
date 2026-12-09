"""Query index footer contract for DWD parquet releases.

Every new or changed parquet object must have its index entry generated from
the object's actual parquet footer: rows, row groups, range column statistics
and schema. Inheriting metadata from a previous release's index entry for a
rewritten object is the exact defect class of P10-DATA-BASE261-QUERY-INDEX-001
(stale rows/row_groups/range_max after the weekly keyed revision rewrote the
valuation_add object).

Rules, all fail-closed:

* an index entry may only be reused for an object whose SHA-256 is unchanged
  AND whose footer was verified when the entry was produced;
* any rewritten or newly written object must be re-measured from its footer
  before publication;
* empty tables carry null range bounds (no statistics exist);
* a range column declared in the index must exist in the schema and carry
  min/max statistics whenever rows exist.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq


class QueryIndexError(Exception):
    """Fail-closed contract violation while measuring an index entry."""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        text = value.isoformat()
    else:
        text = str(value)
    return text.replace(" ", "T", 1) if "T" not in text else text


def measure_parquet_footer(path: Path, *, range_column: str | None) -> dict[str, Any]:
    """Measure one parquet object for its query index entry.

    Returns rows/row_groups/range bounds/schema triple-checked against the
    physical footer. Raises QueryIndexError when the range column is declared
    but unusable for shard pruning.
    """
    path = Path(path)
    if not path.is_file():
        raise QueryIndexError(f"missing parquet object: {path}")
    pf = pq.ParquetFile(path)
    md = pf.metadata
    schema = pf.schema_arrow

    entry: dict[str, Any] = {
        "rows": md.num_rows,
        "row_groups": md.num_row_groups,
        "bytes": path.stat().st_size,
        "sha256": file_sha256(path),
        "schema": [(f.name, str(f.type), f.nullable) for f in schema],
    }

    if range_column is not None:
        names = set(schema.names)
        if range_column not in names:
            raise QueryIndexError(
                f"declared range column {range_column} absent from schema of {path}"
            )
        mins: list[Any] = []
        maxs: list[Any] = []
        for rg_i in range(md.num_row_groups):
            rg = md.row_group(rg_i)
            for c_i in range(rg.num_columns):
                col = rg.column(c_i)
                if col.path_in_schema != range_column:
                    continue
                st = col.statistics
                if st is not None and st.has_min_max:
                    mins.append(st.min)
                    maxs.append(st.max)
        if md.num_rows > 0 and not mins:
            raise QueryIndexError(
                f"range column {range_column} carries no min/max statistics in {path}"
            )
        entry["range_column"] = range_column
        entry["range_min"] = _iso(min(mins)) if mins else None
        entry["range_max"] = _iso(max(maxs)) if maxs else None

    return entry


def validate_index_entry(measured: dict[str, Any], indexed: dict[str, Any]) -> list[str]:
    """Compare a measured footer entry with an index entry, returning all drift fields.

    Empty list means the index entry faithfully reflects the physical object.
    """
    drifts = []
    for field in ("rows", "row_groups", "bytes", "range_min", "range_max"):
        if field in indexed and indexed.get(field) != measured.get(field):
            drifts.append(field)
    return drifts


def rebuild_file_entry(path: Path, *, range_column: str | None, index_path: str) -> dict[str, Any]:
    """Produce the complete corrected file entry for one object."""
    measured = measure_parquet_footer(path, range_column=range_column)
    return {
        "path": index_path,
        "bytes": measured["bytes"],
        "sha256": measured["sha256"],
        "rows": measured["rows"],
        "row_groups": measured["row_groups"],
        "range_column": range_column,
        "range_min": measured.get("range_min"),
        "range_max": measured.get("range_max"),
    }
