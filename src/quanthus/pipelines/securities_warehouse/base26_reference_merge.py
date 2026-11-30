"""Base 2.6 historical reference merge: validated file-set rewiring and union materialization.

The pinned Hist-1D v2 input carries reference tables whose relationship to the
sealed predecessor is exactly one of three machine-provable shapes:

* BYTE_INHERITED - hist files are byte-identical to the predecessor members;
  the plan keeps the predecessor files untouched (no rewrite, no new lineage).
* HIST_SUPERSET_REPLACEMENT - every predecessor row exists in the hist member
  with identical business values AND identical lineage columns, multiplicity
  preserved; the composition rewire swaps the predecessor file set for the hist
  member.  The swap is admitted only after an exact containment proof over the
  real bytes, so a modern row can never silently vanish.
* UNION_MERGE_MATERIALIZED - neither containment direction holds (today only
  dwd_adjustment_factor, where the predecessor additionally carries derived
  BACK/FORWARD families).  Rows are physically unioned into one job-local
  parquet: exact rows deduplicated once, hist-only rows retained as additional
  knowledge versions, and same-key same-knowledge-instant different-value rows
  rejected as conflicts.  Row ordering covers every column so repeated jobs
  produce byte-identical output.

Tables absent from the Hist input (dwd_security_identifier, etc.) inherit the
predecessor exactly as before; tables present in hist but failing their shape
proof are undeclared inputs and fail closed.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base22_bounded import BoundedError
from .base_build_inputs import file_sha, member

HIST_SUPERSET_REPLACEMENT_TABLES = frozenset({
    "dwd_listing_status_interval",
    "dwd_security_status_interval",
})
UNION_MERGE_TABLES = frozenset({
    "dwd_adjustment_factor",
})
BYTE_INHERITED_TABLES = frozenset({
    "dwd_corporate_action",
    "dwd_corporate_action_term",
    "dwd_listed_company",
    "dwd_listing",
    "dwd_price_limit_regime",
    "dwd_security",
    "dwd_tradability_state",
    "dwd_trading_calendar",
    "dwd_trading_venue",
})
DECLARED_REFERENCE_TABLES = (
    HIST_SUPERSET_REPLACEMENT_TABLES | UNION_MERGE_TABLES | BYTE_INHERITED_TABLES
)
HIST_BAR_TABLE = "dwd_security_bar"

LINEAGE_COLUMNS = (
    "record_source",
    "source_record_id",
    "source_revision",
    "source_artifact_sha256",
    "knowledge_from",
    "knowledge_to",
)


def _scan(glob_list: str) -> str:
    return "parquet_scan(" + glob_list + ")"


def _glob(paths: list[Path]) -> str:
    return "[" + ",".join("'" + str(p) + "'" for p in sorted(paths)) + "]"


def hist_reference_files(hist_files: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group declared hist members into payload reference tables."""
    by_table: dict[str, list[dict[str, Any]]] = {}
    for row in hist_files:
        parts = row["path"].split("/")
        if len(parts) >= 3 and parts[0] == "payload" and parts[1].startswith("dwd_"):
            by_table.setdefault(parts[1], []).append(row)
    for table in by_table:
        by_table[table].sort(key=lambda r: r["path"])
    return by_table


def classify_hist_reference_tables(
    *,
    hist_root: Path,
    by_table: dict[str, list[dict[str, Any]]],
    predecessor: Path,
    predecessor_layout: dict[str, Any],
    connection: Any,
) -> dict[str, dict[str, Any]]:
    """Prove the per-table relationship between hist members and predecessor files.

    Returns the machine census for every hist-carried reference table.  Raises
    BoundedError for undeclared tables, containment violations or byte drift;
    nothing in this function rewrites a plan, so a failure leaves no partial
    state behind.
    """
    census: dict[str, dict[str, Any]] = {}
    for table in sorted(by_table):
        if table == HIST_BAR_TABLE:
            continue
        if table not in DECLARED_REFERENCE_TABLES:
            raise BoundedError("BASE26_REFERENCE_TABLE_UNDECLARED")
        files = by_table[table]
        layout = predecessor_layout.get(table)
        if layout is None:
            raise BoundedError("BASE26_REFERENCE_TABLE_LAYOUT_MISSING")
        pred_files = [dict(item) for item in layout["files"]]
        entry: dict[str, Any] = {
            "hist_files": [row["path"] for row in files],
            "predecessor_files": [item["path"] for item in pred_files],
        }
        if table in BYTE_INHERITED_TABLES:
            pred_by_path = {item["path"]: item for item in pred_files}
            if sorted(pred_by_path) != sorted(row["path"] for row in files):
                raise BoundedError("BASE26_REFERENCE_BYTE_INHERITED_LAYOUT_DRIFT")
            mismatches = []
            for row in files:
                item = pred_by_path[row["path"]]
                # hist manifest members carry no row count; byte equality is
                # the whole proof since identical bytes imply identical rows.
                if item["sha256"] != row["sha256"] or item["size_bytes"] != row["size_bytes"]:
                    mismatches.append(row["path"])
            if mismatches:
                raise BoundedError("BASE26_REFERENCE_BYTE_INHERITED_DRIFT")
            entry["class"] = "BYTE_INHERITED"
            entry["byte_equal_files"] = len(files)
        elif table in HIST_SUPERSET_REPLACEMENT_TABLES:
            hp = [member(hist_root, row["path"]) for row in files]
            bp = [member(predecessor, item["path"]) for item in pred_files]
            for path in hp + bp:
                if not path.is_file():
                    raise BoundedError("BASE26_REFERENCE_MEMBER_MISSING")
            scan_h = _scan(_glob(hp))
            scan_b = _scan(_glob(bp))
            rows = connection.execute(
                "SELECT"
                " (SELECT count(*) FROM (SELECT * FROM " + scan_b + " EXCEPT ALL SELECT * FROM " + scan_h + ")) AS missing,"
                " (SELECT count(*) FROM " + scan_b + ") AS base_rows,"
                " (SELECT count(*) FROM " + scan_h + ") AS hist_rows"
            ).fetchone()
            if rows[0] != 0:
                raise BoundedError("BASE26_REFERENCE_REPLACEMENT_INCOMPLETE")
            entry["class"] = "HIST_SUPERSET_REPLACEMENT"
            entry["predecessor_rows_contained"] = rows[1]
            entry["hist_rows"] = rows[2]
            entry["hist_only_rows"] = rows[2] - rows[1]
        else:
            entry["class"] = "UNION_MERGE_MATERIALIZED"
        census[table] = entry
    return census


def merge_union_table(
    *,
    table: str,
    hist_files: list[Path],
    predecessor_files: list[Path],
    business_key: list[str],
    output: Path,
    connection: Any,
) -> dict[str, Any]:
    """Materialize the exact row union of predecessor and hist files.

    Every predecessor row survives with its exact bytes semantics (including
    lineage columns); hist rows identical to a predecessor row collapse once;
    hist-only rows are additional knowledge versions retained with their own
    lineage.  A key/value conflict at the same knowledge_from instant fails
    closed.  Ordering covers every column for byte determinism.
    """
    if table not in UNION_MERGE_TABLES:
        raise BoundedError("BASE26_REFERENCE_UNION_TABLE_UNDECLARED")
    for path in [*hist_files, *predecessor_files]:
        if not path.is_file():
            raise BoundedError("BASE26_REFERENCE_MEMBER_MISSING")
    scan_h = _scan(_glob(list(hist_files)))
    scan_b = _scan(_glob(list(predecessor_files)))

    stats = connection.execute(
        "SELECT"
        " (SELECT count(*) FROM " + scan_b + ") AS base_rows,"
        " (SELECT count(*) FROM " + scan_h + ") AS hist_rows,"
        " (SELECT count(*) FROM (SELECT * FROM " + scan_h + " INTERSECT ALL SELECT * FROM " + scan_b + ")) AS exact_shared,"
        " (SELECT count(*) FROM (SELECT * FROM " + scan_h + " EXCEPT ALL SELECT * FROM " + scan_b + ")) AS hist_only"
    ).fetchone()
    base_rows, hist_rows, exact_shared, hist_only = stats

    import pyarrow.parquet as pqmod

    columns = pqmod.ParquetFile(sorted(predecessor_files)[0]).schema_arrow.names
    schema_h = pqmod.ParquetFile(sorted(hist_files)[0]).schema_arrow.names
    if columns != schema_h:
        raise BoundedError("BASE26_REFERENCE_UNION_SCHEMA_CHANGED")
    value_cols = [c for c in columns if c not in LINEAGE_COLUMNS and c not in business_key]
    if not value_cols:
        raise BoundedError("BASE26_REFERENCE_UNION_SCHEMA_EMPTY")
    diff_expr = " OR ".join("a." + c + " IS DISTINCT FROM b." + c for c in value_cols)
    conflict = connection.execute(
        "SELECT count(*) FROM " + scan_b + " a JOIN " + scan_h + " b ON "
        + " AND ".join("a." + k + " IS NOT DISTINCT FROM b." + k for k in business_key)
        + " AND a.knowledge_from IS NOT DISTINCT FROM b.knowledge_from"
        + " WHERE " + diff_expr
    ).fetchone()[0]
    if conflict:
        raise BoundedError("BASE26_REFERENCE_UNION_KEY_CONFLICT")

    order_sql = ", ".join(columns)
    union_sql = (
        "SELECT * FROM ("
        "  SELECT * FROM " + scan_b
        + "  UNION ALL"
        + "  (SELECT * FROM " + scan_h + " EXCEPT ALL SELECT * FROM " + scan_b + ")"
        + ") ORDER BY " + order_sql
    )
    raw = connection.execute(union_sql).arrow().read_all()
    # duckdb renders timezone-aware timestamps in the session timezone on
    # Arrow export (the production connection pins Asia/Shanghai).  The
    # instant values are unchanged; only the tz metadata differs.  Casting
    # the result back onto the physical input schema restores the warehouse
    # canonical UTC spelling exactly - the native image schema gate compares
    # types, and a session-rendered timezone is a semantic rewrite.
    input_schema = pqmod.ParquetFile(sorted(predecessor_files)[0]).schema_arrow
    try:
        merged = raw.cast(input_schema)
    except Exception as exc:
        raise BoundedError("BASE26_REFERENCE_UNION_SCHEMA_CHANGED") from exc
    expected_rows = base_rows + hist_only
    if merged.num_rows != expected_rows:
        raise BoundedError("BASE26_REFERENCE_UNION_CENSUS_CHANGED")
    output.parent.mkdir(parents=True, exist_ok=True)
    import pyarrow.parquet as pq

    pq.write_table(merged, output, compression="zstd")
    return {
        "table": table,
        "predecessor_rows": base_rows,
        "hist_rows": hist_rows,
        "exact_shared_rows": exact_shared,
        "hist_only_rows": hist_only,
        "merged_rows": merged.num_rows,
        "path": output.name,
        "size_bytes": output.stat().st_size,
        "sha256": file_sha(output),
    }


def recompute_lineage(files: list[Path], connection: Any) -> list[list[str]]:
    """The exact distinct lineage triples of one physical file set."""
    scan = _scan(_glob(files))
    rows = connection.execute(
        "SELECT DISTINCT record_source, source_revision, source_artifact_sha256 FROM "
        + scan + " ORDER BY ALL"
    ).fetchall()
    if any(len(r) != 3 or any(not isinstance(v, str) or not v for v in r) for r in rows):
        raise BoundedError("BASE26_REFERENCE_LINEAGE_INVALID")
    return [list(row) for row in rows]


def _partition_of(path: str, table: str) -> str:
    parts = path.split("/")
    if len(parts) >= 4 and parts[0] == "payload" and parts[1] == table:
        return parts[2]
    raise BoundedError("BASE26_REFERENCE_PARTITION_UNREADABLE")


def rewire_reference_tables(
    plan: dict[str, Any],
    *,
    hist_root: Path,
    hist_files: list[dict[str, Any]],
    predecessor: Path,
    census: dict[str, dict[str, Any]],
    merge_root: Path,
    connection: Any,
    rules: dict[str, Any],
) -> dict[str, Any]:
    """Apply the proved reference classification to one composition plan.

    Superset tables swap their file list to the hist member; union tables gain
    one job-local merged member replacing both input families; byte-inherited
    tables stay untouched.  Lineage triples are recomputed from the physical
    bytes actually admitted; the merge root joins the plan sources honestly.
    """
    import pyarrow.parquet as pq

    out = json.loads(json.dumps(plan))
    merge_receipts: dict[str, Any] = {}
    for table in sorted(census):
        entry = census[table]
        target = out["tables"].get(table)
        if target is None:
            raise BoundedError("BASE26_REFERENCE_TABLE_LAYOUT_MISSING")
        hist_rows = [
            row for row in hist_files
            if row["path"].startswith("payload/" + table + "/")
        ]
        if entry["class"] == "BYTE_INHERITED":
            out["table_dispositions"].setdefault(table, {})["reference_merge"] = {
                "class": "BYTE_INHERITED",
                "action": "predecessor files retained; hist copy proven byte-identical",
                "byte_equal_files": entry["byte_equal_files"],
            }
            continue
        if entry["class"] == "HIST_SUPERSET_REPLACEMENT":
            files = []
            for row in hist_rows:
                physical = member(hist_root, row["path"])
                rows_in_file = pq.ParquetFile(physical).metadata.num_rows
                files.append({
                    "path": row["path"],
                    "table": table,
                    "partition": _partition_of(row["path"], table),
                    "rows": rows_in_file,
                    "size_bytes": row["size_bytes"],
                    "sha256": row["sha256"],
                    "source_id": "hist1d",
                })
            counts: dict[str, int] = {}
            for item in files:
                counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
            target["files"] = files
            target["expected_partition_rows"] = counts
            target["rows"] = sum(counts.values())
            target["source_ids"] = ["hist1d"]
            hist_paths = [member(hist_root, row["path"]) for row in hist_rows]
            target["lineage_by_source"] = {"hist1d": recompute_lineage(hist_paths, connection)}
            target["admitted_lineage"] = target["lineage_by_source"]["hist1d"]
            target["reference_merge"] = {
                "class": "HIST_SUPERSET_REPLACEMENT",
                "predecessor_rows_contained": entry["predecessor_rows_contained"],
                "hist_only_rows": entry["hist_only_rows"],
            }
            out["table_dispositions"].setdefault(table, {})["reference_merge"] = target["reference_merge"]
            continue
        # UNION_MERGE_MATERIALIZED
        hist_paths = [member(hist_root, row["path"]) for row in hist_rows]
        pred_paths = [member(predecessor, item["path"]) for item in target["files"]]
        target_file = merge_root / table / "merged-000000.parquet"
        business_key = list(rules["tables"][table]["business_key"])
        receipt = merge_union_table(
            table=table,
            hist_files=hist_paths,
            predecessor_files=pred_paths,
            business_key=business_key,
            output=target_file,
            connection=connection,
        )
        merge_receipts[table] = receipt
        rel = target_file.relative_to(merge_root).as_posix()
        target["files"] = [{
            "path": rel,
            "table": table,
            "partition": "all",
            "rows": receipt["merged_rows"],
            "size_bytes": receipt["size_bytes"],
            "sha256": receipt["sha256"],
            "source_id": "hist_reference_merge",
        }]
        target["expected_partition_rows"] = {"all": receipt["merged_rows"]}
        target["rows"] = receipt["merged_rows"]
        target["source_ids"] = ["hist_reference_merge"]
        target["lineage_by_source"] = {"hist_reference_merge": recompute_lineage([target_file], connection)}
        target["admitted_lineage"] = target["lineage_by_source"]["hist_reference_merge"]
        target["reference_merge"] = {
            "class": "UNION_MERGE_MATERIALIZED",
            **{k: receipt[k] for k in (
                "predecessor_rows", "hist_rows", "exact_shared_rows",
                "hist_only_rows", "merged_rows",
            )},
        }
        out["table_dispositions"].setdefault(table, {})["reference_merge"] = target["reference_merge"]
    if any(entry["class"] == "HIST_SUPERSET_REPLACEMENT" for entry in census.values()):
        sources = out.setdefault("sources", {})
        if "hist1d" not in sources:
            manifest = member(hist_root, "manifest.json")
            sources["hist1d"] = {
                "root": str(hist_root),
                "descriptor": "manifest.json",
                "descriptor_sha256": file_sha(manifest),
                "role": "retained_native",
                "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION",
            }
    if merge_receipts:
        # The merge root becomes a first-class plan source: lane projection
        # references its members in place, so the native assembler's source
        # closure requires a compliant descriptor enumerating every merged
        # member with exact hashes.  The manifest is written deterministically
        # inside the same merge root and bound by sha256.
        members = {}
        for table, receipt in merge_receipts.items():
            target_file = merge_root / table / "merged-000000.parquet"
            rel = target_file.relative_to(merge_root).as_posix()
            members[rel] = {
                "sha256": receipt["sha256"],
                "size_bytes": receipt["size_bytes"],
                "rows": receipt["merged_rows"],
            }
        manifest_doc = {
            "kind": "p10-base26-reference-merge-descriptor-v1",
            "members": members,
            "merge_receipts": merge_receipts,
        }
        manifest_path = merge_root / "MERGE-MANIFEST.json"
        manifest_path.write_text(json.dumps(manifest_doc, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
        out.setdefault("sources", {})["hist_reference_merge"] = {
            "root": str(merge_root),
            "descriptor": "MERGE-MANIFEST.json",
            "descriptor_sha256": file_sha(manifest_path),
            "role": "qualified_domain_output",
            "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION",
            "merge_receipts": merge_receipts,
        }
    return out
