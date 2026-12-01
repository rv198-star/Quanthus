"""Formal Base 2.6 input wiring: Hist-1D v2 lineage and freeze integration.

The pinned Hist-1D v2 package is admitted as frozen input bytes through the
standard selection/freeze/VerifiedInputs chain (purpose historical_input).
Its lineage declares the sealed Base 2.5.1 parent identity and business
cutoff; both must equal the actual selected predecessor before any
materialization stage exists.  The 1d lane composition consumes v2 bar rows
as the sole daily-bar source through the parent cutoff - v2 preserves the
parent bytes verbatim - while reference tables and the 5m lane are untouched.
Old Hist v1/v2 lineage identities stay immutable in their own records.
"""

from __future__ import annotations

import importlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from .base22_bounded import BoundedError
from .base26_frequency import (
    HIST1D_MANIFEST_SCHEMA,
    hist1d_member_declarations,
    verify_hist1d_v2_input,
)
from .base_build_inputs import file_sha, identity, member

HIST1D_EVIDENCE_PURPOSE = "historical_input"
QUARK_SUPPLEMENT_EVIDENCE_PURPOSE = "historical_supplement_input"
HIST1D_BAR_TABLE = "dwd_security_bar"

_BASE251_MANIFEST_KINDS = {
    "quanthus_dwd_base_bundle_v1",
    "dwd_base24_native_1d5m_purpose_qualified_candidate_v1",
}


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise BoundedError("BASE26_HIST1D_CONTROL_OBJECT_REQUIRED")
    return value


def read_hist1d_lineage(root: Path) -> dict[str, Any]:
    """Extract the byte-verified lineage facts of one Hist-1D v2 package tree.

    Only control members already pinned by the package manifest are read, and
    their bytes are hash-checked against the manifest declarations before any
    fact is trusted.  Returns the parent identity/cutoff plus the quality
    census used for per-partition overlap reconciliation.
    """
    root = Path(root)
    rows = {row["path"]: row for row in hist1d_member_declarations(root)}
    controls = {}
    for name in ("PROVENANCE.json", "contract.json", "QUALITY.json", "MATERIALIZATION.json"):
        declared = rows.get(name)
        if declared is None:
            raise BoundedError("BASE26_HIST1D_LINEAGE_CONTROL_MISSING")
        path = member(root, name)
        if not path.is_file() or file_sha(path) != declared["sha256"] or path.stat().st_size != declared["size_bytes"]:
            raise BoundedError("BASE26_HIST1D_LINEAGE_CONTROL_CHANGED")
        controls[name] = _load_json(path)
    provenance = controls["PROVENANCE.json"]
    contract = controls["contract.json"]
    quality = controls["QUALITY.json"]
    parents = contract.get("parents")
    scope = contract.get("scope")
    if (
        not isinstance(parents, dict)
        or not isinstance(scope, dict)
        or not isinstance(parents.get("modern"), dict)
    ):
        raise BoundedError("BASE26_HIST1D_CONTRACT_LINEAGE_INVALID")
    modern = parents["modern"]
    if (
        not re.fullmatch(r"[0-9a-f]{64}", str(provenance.get("base251_manifest_sha256", "")))
        or provenance.get("base251_manifest_sha256") != modern.get("manifest_sha256")
        or not isinstance(scope.get("business_through"), str)
        or not isinstance(scope.get("cutover"), str)
    ):
        raise BoundedError("BASE26_HIST1D_CONTRACT_LINEAGE_INVALID")
    # The sealed v2 package records its census in QUALITY.json's scope object;
    # bar_census is the spelling used by ACCEPTANCE.json and older fixtures.
    # Either spelling is accepted verbatim; neither is inferred.
    census = quality.get("scope") or quality.get("bar_census") or {}
    table_rows = quality.get("table_rows", {})
    materialization = controls["MATERIALIZATION.json"]
    if materialization.get("table_rows") != table_rows or materialization.get("source_bar_bytes_preserved") is not True:
        raise BoundedError("BASE26_HIST1D_MATERIALIZATION_RECORD_CHANGED")
    return {
        "parent_manifest_sha256": "sha256:" + provenance["base251_manifest_sha256"],
        "parent_revision": provenance.get("base251_revision"),
        "hist_parent_revision": provenance.get("hist_revision"),
        "hist_parent_manifest_sha256": "sha256:" + str(provenance.get("hist_manifest_sha256", "")),
        "business_through": scope["business_through"],
        "cutover": scope["cutover"],
        "bar_first_date": census.get("first_date"),
        "bar_last_date": census.get("last_date"),
        "bar_row_count": census.get("row_count"),
        "table_rows": table_rows,
        "release_code_revision": provenance.get("release_code_revision"),
    }


def verify_hist1d_parent_binding(
    lineage: dict[str, Any],
    *,
    selected_parent_manifest_sha256: str,
    predecessor_through: str,
) -> dict[str, Any]:
    """#716 fail-closed parent binding for the Hist lineage.

    The pinned lineage must declare exactly the sealed parent selected for
    this build: wrong, stale or substituted parent manifest, or a cutoff that
    differs from the build predecessor_through, is rejected before any
    materialization input is opened.  Nothing is inferred or repaired.
    """
    declared = lineage.get("parent_manifest_sha256")
    if declared != selected_parent_manifest_sha256:
        raise BoundedError("BASE26_HIST1D_PARENT_MANIFEST_MISMATCH")
    if lineage.get("business_through") != predecessor_through:
        raise BoundedError("BASE26_HIST1D_PARENT_CUTOFF_MISMATCH")
    for key in ("cutover", "bar_first_date", "bar_last_date"):
        if not isinstance(lineage.get(key), str):
            raise BoundedError("BASE26_HIST1D_CONTRACT_LINEAGE_INVALID")
    if lineage.get("bar_last_date") and lineage["bar_last_date"] > predecessor_through:
        raise BoundedError("BASE26_HIST1D_SCOPE_EXCEEDS_PREDECESSOR_CUTOFF")
    return {
        "kind": "p10-base26-hist1d-parent-binding-v1",
        "parent_manifest_sha256": selected_parent_manifest_sha256,
        "predecessor_through": predecessor_through,
        "cutover": lineage["cutover"],
        "bar_range": [lineage["bar_first_date"], lineage["bar_last_date"]],
        "verdict": "LINEAGE_PARENT_AND_CUTOFF_MATCH_SELECTED_PREDECESSOR",
    }


def hist1d_evidence_entry(
    root: Path,
    *,
    evidence_id: str,
    parent_manifest_sha256: str,
) -> dict[str, Any]:
    """Build the selection evidence row for the pinned Hist-1D v2 package.

    Member digests come from the upstream manifest with read-time normalized
    spelling; the parent list retains both the lineage's declared parent
    manifest identity and the package's own manifest member bytes, satisfying
    the versioned evidence rule that parent metadata is itself hash-selected.
    """
    rows = hist1d_member_declarations(root)
    manifest_row = next(r for r in rows if r["path"] == "manifest.json")
    parents = []
    for sha in (parent_manifest_sha256, manifest_row["sha256"]):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", sha):
            raise BoundedError("BASE26_HIST1D_PARENT_MANIFEST_SHA_INVALID")
        if sha not in parents:
            parents.append(sha)
    return {
        "id": evidence_id,
        "purpose": HIST1D_EVIDENCE_PURPOSE,
        "parent_manifests": parents,
        "files": rows,
    }


def attach_hist1d_to_selection(
    selection: dict[str, Any],
    root: Path,
    *,
    evidence_id: str = "hist1d-v2",
    expected_manifest_sha256: str,
    expected_revision: str,
) -> dict[str, Any]:
    """Attach the verified Hist-1D v2 input to one standard selection document.

    Full byte admission runs first (verify_hist1d_v2_input); the lineage
    binding is then proven against the selection's own predecessor identity
    before the selection is extended.  Re-attaching or mixing two historical
    inputs fails closed.
    """
    from .base_build_freeze import validate_selection

    validate_selection(selection)
    if any(e.get("purpose") == HIST1D_EVIDENCE_PURPOSE for e in selection["evidence"]):
        raise BoundedError("BASE26_HIST1D_INPUT_ALREADY_ATTACHED")
    receipt = verify_hist1d_v2_input(
        root,
        expected_manifest_sha256=expected_manifest_sha256,
        expected_revision=expected_revision,
    )
    lineage = read_hist1d_lineage(root)
    dwd = next(p for p in selection["packages"] if p["role"] == "dwd")
    binding = verify_hist1d_parent_binding(
        lineage,
        selected_parent_manifest_sha256=dwd["manifest_sha256"],
        predecessor_through=selection["predecessor_through"],
    )
    entry = hist1d_evidence_entry(
        root,
        evidence_id=evidence_id,
        parent_manifest_sha256=dwd["manifest_sha256"],
    )
    out = json.loads(json.dumps(selection))
    out["evidence"] = sorted([*out["evidence"], entry], key=lambda e: e["id"])
    validate_selection(out)
    return {
        "selection": out,
        "hist1d_evidence_id": evidence_id,
        "admission_receipt": receipt,
        "lineage_binding": binding,
        "lineage": lineage,
    }


# --- lane composition injection ---------------------------------------------------

_BAR_PARTITION_RE = re.compile(
    r"^payload/dwd_security_bar/interval_size=(1d|5m)/observation_start_year=(\d{4})/observation_start_month=(\d{1,2})/[^/]+\.parquet$"
)


def _bar_partition(path: str) -> tuple[str, int, int] | None:
    match = _BAR_PARTITION_RE.match(path)
    if match is None:
        return None
    frequency, year, month = match.group(1), int(match.group(2)), int(match.group(3))
    # Preserve the source partition spelling exactly: partition keys are
    # byte-level coordinates, never reconstructed integers.  Zero padding is
    # whatever the upstream materialization declared.
    return (
        "interval_size=" + frequency + "/observation_start_year=" + match.group(2) + "/observation_start_month=" + match.group(3),
        year,
        month,
    )


def _overlap_key(year: int, month: int) -> int:
    return year * 100 + month


def inject_hist1d_composition(
    plan: dict[str, Any],
    *,
    inputs: Any,
    binding: dict[str, Any],
    frequency: str,
    budget: Any,
) -> dict[str, Any]:
    """Rewire the 1d lane bar table to the pinned Hist-1D v2 input rows.

    Structural seam rules, all fail-closed:

    * injection exists only for the 1d lane; the 5m lane never consumes
      Hist daily rows - any attempt is rejected at construction;
    * Hist bar members must be interval_size=1d partitions not exceeding the
      predecessor cutoff month; anything beyond the declared parent cutoff is
      rejected rather than silently consumed;
    * for every partition the predecessor itself carried, the Hist row count
      must equal the dropped predecessor count exactly (v2 preserves the
      parent bytes; a partial or absent overlap segment can never silently
      shrink coverage), while partitions outside the overlap are Hist-only;
    * period delta inputs are untouched - the November interface appends new
      partitions whose dates are strictly after the cutoff, so the modern
      segment appears exactly once by construction.

    Reference tables are not rewired here: they continue to inherit the
    predecessor lineage with period extensions, the declared deferred seam.
    """
    if frequency != "1d":
        raise BoundedError("BASE26_HIST1D_LANE_SCOPE_INVALID")
    selection = inputs.frozen["content"]["selection"]
    entries = [
        entry for entry in selection.get("evidence", [])
        if entry.get("purpose") == HIST1D_EVIDENCE_PURPOSE
    ]
    if len(entries) != 1:
        raise BoundedError("BASE26_HIST1D_INPUT_UNDECLARED")
    entry = entries[0]
    root = Path(inputs.roots[entry["id"]])
    lineage = read_hist1d_lineage(root)
    verify_hist1d_parent_binding(
        lineage,
        selected_parent_manifest_sha256=binding["predecessor_manifest_sha256"],
        predecessor_through=binding["predecessor_through"],
    )
    frozen_rows = {row["path"]: row for row in entry["files"]}
    through = date.fromisoformat(binding["predecessor_through"])
    cutoff_key = through.year * 100 + through.month
    pq = importlib.import_module("pyarrow.parquet")
    hist_items = []
    for row in sorted(entry["files"], key=lambda r: r["path"]):
        parsed = _bar_partition(row["path"])
        if parsed is None:
            continue
        partition, year, month = parsed
        if _overlap_key(year, month) > cutoff_key:
            raise BoundedError("BASE26_HIST1D_PARTITION_EXCEEDS_CUTOFF")
        path = member(root, row["path"])
        if not path.is_file():
            raise BoundedError("BASE26_HIST1D_MEMBER_MISSING")
        parquet = pq.ParquetFile(path)
        rows = parquet.metadata.num_rows
        hist_items.append({
            "path": row["path"],
            "table": HIST1D_BAR_TABLE,
            "partition": partition,
            "rows": rows,
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "source_id": "hist1d",
        })
    if not hist_items:
        raise BoundedError("BASE26_HIST1D_BAR_MEMBERS_REQUIRED")
    if any(item["rows"] <= 0 for item in hist_items):
        raise BoundedError("BASE26_HIST1D_EMPTY_BAR_MEMBER")
    out = json.loads(json.dumps(plan))
    table = out["tables"].get(HIST1D_BAR_TABLE)
    if table is None:
        raise BoundedError("BASE26_HIST1D_COMPOSITION_TABLE_MISSING")
    # Only the predecessor's own 1d rows are replaced: v2 preserves those
    # bytes and extends them backwards.  The predecessor's 5m partitions are
    # untouched inputs of the same closure - they still flow into the lane
    # projection and are filtered out by frequency there.  Dropping them here
    # would silently change the 5m lineage, and comparing them against the
    # daily-only Hist input would be a category error.
    dropped = [
        item for item in table["files"]
        if item["source_id"] == "predecessor" and item["partition"].startswith("interval_size=1d/")
    ]
    kept = [
        item for item in table["files"]
        if not (item["source_id"] == "predecessor" and item["partition"].startswith("interval_size=1d/"))
    ]
    dropped_counts: dict[str, int] = {}
    for item in dropped:
        dropped_counts[item["partition"]] = dropped_counts.get(item["partition"], 0) + item["rows"]
    hist_counts: dict[str, int] = {}
    for item in hist_items:
        hist_counts[item["partition"]] = hist_counts.get(item["partition"], 0) + item["rows"]
    for partition, rows in sorted(dropped_counts.items()):
        if hist_counts.get(partition) != rows:
            raise BoundedError("BASE26_HIST1D_OVERLAP_PARTITION_ROWS_CHANGED")
    files = sorted(
        [*hist_items, *kept],
        key=lambda item: (item["partition"], item["path"]),
    )
    counts: dict[str, int] = {}
    for item in files:
        counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
    table["files"] = files
    table["expected_partition_rows"] = counts
    table["rows"] = sum(counts.values())
    table["source_ids"] = sorted({item["source_id"] for item in files})
    for sid in list(table["lineage_by_source"]):
        if sid not in table["source_ids"]:
            del table["lineage_by_source"][sid]
    hist_paths = [member(root, item["path"]) for item in hist_items]
    from .base_build_composition import _lineage

    lineage_rows = _lineage(hist_paths, budget)
    table["lineage_by_source"]["hist1d"] = lineage_rows
    admitted = sorted(
        {tuple(r) for rs in table["lineage_by_source"].values() for r in rs}
    )
    table["admitted_lineage"] = [list(r) for r in admitted]
    out["sources"]["hist1d"] = {
        "root": str(root),
        "descriptor": "manifest.json",
        "descriptor_sha256": file_sha(member(root, "manifest.json")),
        "role": "retained_native",
        "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION",
    }
    disposition = out["table_dispositions"].get(HIST1D_BAR_TABLE)
    if isinstance(disposition, dict):
        disposition["hist1d_injection"] = {
            "predecessor_bar_partitions_replaced": len(dropped_counts),
            "overlap_partitions_row_matched": len(dropped_counts),
            "hist_only_partitions": len(set(hist_counts) - set(dropped_counts)),
            "period_partitions_retained": len({item["partition"] for item in kept}),
            "reference_tables": "inherit predecessor lineage with period extensions (deferred seam, unchanged)",
        }
    return out



# --- one-time quark exact-gap supplement injection -----------------------------------


def inject_quark_supplement_composition(
    plan: dict[str, Any],
    *,
    inputs: Any,
    binding: dict[str, Any],
    frequency: str,
    budget: Any,
) -> dict[str, Any]:
    """Append the one-time quark exact-gap supplement members to the lane bar table.

    This is a bounded one-shot historical gap fill, not a recurring full-history
    scan: only keys carrying per-key PASS_EXACT admission verdicts may enter.
    Structural rules, all fail-closed:

    * exactly one supplement evidence entry (purpose historical_supplement_input)
      may be declared, and its manifest must match the frozen declarations;
    * supplement members must sit in the parent partition layout
      (payload/dwd_security_bar/interval_size=<freq>/observation_start_year=YYYY/observation_start_month=M/);
    * injection is additive only - nothing is dropped; overlapping key space is
      impossible by construction (predecessor 1d rows are replaced by the
      byte-preserving Hist lineage; predecessor 5m rows for the affected months
      carry zero rows for these keys, proven by the reconciliation verdicts).
      The overlap guard here is structural: every supplement member's key space
      is disjoint from the modern period segment because supplement partitions
      lie strictly at or before the predecessor cutoff month;
    * rows count per member must match the frozen declaration exactly.
    """
    selection = inputs.frozen["content"]["selection"]
    entries = [
        entry for entry in selection.get("evidence", [])
        if entry.get("purpose") == QUARK_SUPPLEMENT_EVIDENCE_PURPOSE
    ]
    if len(entries) != 1:
        raise BoundedError("BASE26_QUARK_SUPPLEMENT_INPUT_UNDECLARED")
    entry = entries[0]
    root = Path(inputs.roots[entry["id"]])
    manifest_path = member(root, "manifest.json")
    if not manifest_path.is_file():
        raise BoundedError("BASE26_QUARK_SUPPLEMENT_MANIFEST_MISSING")
    manifest = json.loads(manifest_path.read_bytes())
    if manifest.get("kind") != "quark-exact-supplement-v1":
        raise BoundedError("BASE26_QUARK_SUPPLEMENT_KIND_INVALID")
    declared = {row["path"]: row for row in manifest.get("members", [])}
    frozen_rows = {row["path"]: row for row in entry["files"]}
    # The frozen evidence closure includes the manifest plus the replacement
    # receipt when the staged root carries one; payload members must match the
    # manifest declaration exactly either way.
    expected = set(declared) | {"manifest.json"}
    if "REPLACEMENT-RECEIPT.json" in frozen_rows:
        expected.add("REPLACEMENT-RECEIPT.json")
    if set(frozen_rows) != expected:
        raise BoundedError("BASE26_QUARK_SUPPLEMENT_MEMBER_SET_CHANGED")

    import pyarrow.parquet as pq

    bar_items = []
    for row in sorted(entry["files"], key=lambda r: r["path"]):
        if row["path"] in {"manifest.json", "REPLACEMENT-RECEIPT.json"}:
            continue
        parsed = _bar_partition(row["path"])
        if parsed is None:
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_PARTITION_SHAPE_INVALID")
        partition, year, month = parsed
        if not partition.startswith("interval_size=" + frequency + "/"):
            continue
        decl = declared.get(row["path"])
        if decl is None or decl["sha256"] != row["sha256"] or decl["size_bytes"] != row["size_bytes"]:
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_MEMBER_CHANGED")
        path = member(root, row["path"])
        if not path.is_file():
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_MEMBER_MISSING")
        rows = pq.ParquetFile(path).metadata.num_rows
        if decl.get("rows") is not None and decl["rows"] != rows:
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_MEMBER_ROWS_CHANGED")
        bar_items.append({
            "path": row["path"],
            "table": HIST1D_BAR_TABLE,
            "partition": partition,
            "rows": rows,
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "source_id": "quark_exact_supplement",
        })

    through = date.fromisoformat(binding["predecessor_through"])
    cutoff_key = through.year * 100 + through.month
    for item in bar_items:
        parsed = _bar_partition(item["path"])
        _, year, month = parsed
        if _overlap_key(year, month) > cutoff_key:
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_PARTITION_EXCEEDS_CUTOFF")

    if not bar_items:
        # No members for this lane is a legal shape only when the lane has no
        # gap keys at all; the manifest key census decides.
        expected_keys = int(manifest.get("keys", {}).get(frequency, 0))
        if expected_keys:
            raise BoundedError("BASE26_QUARK_SUPPLEMENT_LANE_MEMBERS_MISSING")
        return plan

    out = json.loads(json.dumps(plan))
    table = out["tables"].get(HIST1D_BAR_TABLE)
    if table is None:
        raise BoundedError("BASE26_QUARK_SUPPLEMENT_COMPOSITION_TABLE_MISSING")
    files = sorted(
        [*table["files"], *bar_items],
        key=lambda item: (item["partition"], item["path"]),
    )
    counts: dict[str, int] = {}
    for item in files:
        counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
    table["files"] = files
    table["expected_partition_rows"] = counts
    table["rows"] = sum(counts.values())
    table["source_ids"] = sorted({item["source_id"] for item in files})

    supp_paths = [member(root, item["path"]) for item in bar_items]
    from .base_build_composition import _lineage

    lineage_rows = _lineage(supp_paths, budget)
    table["lineage_by_source"]["quark_exact_supplement"] = lineage_rows
    admitted = sorted(
        {tuple(r) for rs in table["lineage_by_source"].values() for r in rs}
    )
    table["admitted_lineage"] = [list(r) for r in admitted]
    out["sources"]["quark_exact_supplement"] = {
        "root": str(root),
        "descriptor": "manifest.json",
        "descriptor_sha256": file_sha(manifest_path),
        "role": "one_time_exact_gap_fill",
        "quality_gate": "PER_KEY_PASS_EXACT_ADMISSION_VERDICTS",
        "nullability_relaxation": "schema_metadata_only_values_proven_non_null",
    }
    disposition = out["table_dispositions"].get(HIST1D_BAR_TABLE)
    if isinstance(disposition, dict):
        disposition["quark_exact_supplement_injection"] = {
            "members_added": len(bar_items),
            "rows_added": sum(item["rows"] for item in bar_items),
            "lane": frequency,
            "overlap_construction": "partitions at-or-before predecessor cutoff; per-key zero-row verdicts in the frozen reconciliation evidence",
            "recurrence": "one-time historical fill only - no recurring full-history rescan",
        }
    return out


# --- frequency-neutral reference merge ---------------------------------------------


def inject_hist1d_reference_merge(
    plan: dict[str, Any],
    *,
    inputs: Any,
    binding: dict[str, Any],
    merge_root: Path,
    rules: dict[str, Any],
    budget: Any,
) -> dict[str, Any]:
    """Rewire reference tables of one lane composition plan to the merged
    predecessor+Hist-1D v2 closure.

    Unlike the bar injection this seam is frequency-neutral: reference tables
    describe securities, not intervals, so both lanes must read the same
    merged reference truth.  The merge itself is proved per table over real
    input bytes before the plan changes - byte-inherited tables stay untouched,
    superset tables swap to the hist member after exact containment, and union
    tables materialize one deterministic job-local merged parquet.  The pinned
    lineage binding is re-verified here so a stale or substituted parent can
    never ride the reference seam around the bar gate.
    """
    from .base26_reference_merge import (
        classify_hist_reference_tables,
        hist_reference_files,
        rewire_reference_tables,
    )
    from .base_build_delta import _connection

    selection = inputs.frozen["content"]["selection"]
    entries = [
        entry for entry in selection.get("evidence", [])
        if entry.get("purpose") == HIST1D_EVIDENCE_PURPOSE
    ]
    if len(entries) != 1:
        raise BoundedError("BASE26_HIST1D_INPUT_UNDECLARED")
    entry = entries[0]
    root = Path(inputs.roots[entry["id"]])
    lineage = read_hist1d_lineage(root)
    verify_hist1d_parent_binding(
        lineage,
        selected_parent_manifest_sha256=binding["predecessor_manifest_sha256"],
        predecessor_through=binding["predecessor_through"],
    )
    selected = next(
        row for row in selection["packages"] if row["role"] == "dwd"
    )
    predecessor = Path(inputs.roots[selected["id"]])
    record = _load_json(member(predecessor, "MATERIALIZATION.json"))
    merge_root = Path(merge_root)
    merge_root.mkdir(parents=True, exist_ok=True)
    with _connection(budget) as connection:
        census = classify_hist_reference_tables(
            hist_root=root,
            by_table=hist_reference_files(entry["files"]),
            predecessor=predecessor,
            predecessor_layout=record["layout"],
            connection=connection,
        )
        out = rewire_reference_tables(
            plan,
            hist_root=root,
            hist_files=entry["files"],
            predecessor=predecessor,
            census=census,
            merge_root=merge_root,
            connection=connection,
            rules=rules,
        )
    if any(
        item.get("source_id") == "hist_reference_merge"
        for table in out["tables"].values()
        for item in table["files"]
    ):
        descriptor = {
            "kind": "p10-base26-hist-reference-merge-v1",
            "members": {
                item["path"]: {
                    "sha256": item["sha256"],
                    "size_bytes": item["size_bytes"],
                    "rows": item["rows"],
                }
                for table in out["tables"].values()
                for item in table["files"]
                if item["source_id"] == "hist_reference_merge"
            },
            "upstream": {
                "predecessor": str(predecessor),
                "hist1d": str(root),
            },
        }
        desc_path = merge_root / "MERGE-MANIFEST.json"
        desc_path.write_text(json.dumps(descriptor, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
        out["sources"]["hist_reference_merge"].update(
            descriptor="MERGE-MANIFEST.json",
            descriptor_sha256=file_sha(desc_path),
            role="qualified_domain_output",
            quality_gate="QUALIFIED_FOR_GOVERNANCE_RETENTION",
        )
    return out


# --- O5 reprojection and job classification closure --------------------------------

O5_NAMESPACE = "members/base251-ods/"
FORMAL_ODS_NAMESPACE = "members/base-ods/"

_REFERENCE_TABLES = {
    "dwd_adjustment_factor",
    "dwd_listed_company",
    "dwd_listing",
    "dwd_listing_status_interval",
    "dwd_price_limit_regime",
    "dwd_security",
    "dwd_security_status_interval",
    "dwd_tradability_state",
    "dwd_trading_calendar",
    "dwd_trading_venue",
}

_DAILY_1D_ARTIFACTS = {
    "daily_ohlcv_none_delta.parquet",
    "daily_status_observation_delta.parquet",
    "index_daily_delta.parquet",
    "valuation_daily_delta.parquet",
}

_DAILY_REFERENCE_ARTIFACTS = {
    "ref_trading_calendar.parquet",
    "ref_security_master.parquet",
    "stock_list.parquet",
    "source_universe.json",
}

_DAILY_ARCHIVE_ARTIFACTS = {
    "acquisition_log.json",
    "acquisition_quality.json",
    "lane_status.json",
}

_DAILY_NATIVE_RAW = {
    "original-responses.tar.gz",
}


def reproject_o5_classification(
    document: dict[str, Any],
    *,
    source_namespace: str = O5_NAMESPACE,
    target_namespace: str = FORMAL_ODS_NAMESPACE,
) -> dict[str, Any]:
    """Reproject the pinned O5 per-member table onto the freeze-time namespace.

    The O5 site classification addresses members as members/base251-ods/<rel>;
    the actual freeze selection pins the same package as base-ods, so the
    closure namespace is members/base-ods/<rel>.  Only the namespace prefix is
    rewritten - member relative paths, byte identities, classes, evidence and
    dependency strings are preserved verbatim, and the original classification
    identity stays cited as provenance.  Members outside the source namespace
    fail closed instead of being silently passed through.
    """
    from .base26_frequency import (
        ods_classification_identity,
        validate_ods_classification,
    )

    validate_ods_classification(document)
    entries = []
    for entry in document["entries"]:
        path = entry["path"]
        if not path.startswith(source_namespace):
            raise BoundedError("BASE26_O5_REPROJECTION_FOREIGN_MEMBER")
        rewritten = dict(entry)
        rewritten["path"] = target_namespace + path[len(source_namespace):]
        entries.append(rewritten)
    out = {
        "kind": document["kind"],
        "source_manifest": document.get("source_manifest"),
        "o5_source_identity": ods_classification_identity(document),
        "namespace_reprojection": source_namespace + " -> " + target_namespace,
        "entries": entries,
    }
    validate_ods_classification(out)
    return out


def classify_daily_member(source_relative: str) -> str:
    """Classify one standard-Daily member by the INPUT-CLASSIFICATION-PLAN rules.

    Rules follow the plan pinned in the R5 dispatch inputs against the real
    delivery layout observed on OCI-US.  Anything not explicitly covered fails
    closed at classification build time - unknown members are never inferred.
    The shape census across every November delivery (worker evidence
    shape-census.json) enumerates exactly these member families.
    """
    if source_relative in {"DELIVERY.json", "READY", "config.json", "contract.json", "manifest.json"}:
        return "archive_only"
    if source_relative.startswith("projection/members/core/"):
        # Core payload rows are the daily-lane input; reference rows are the
        # cross-frequency identity companions consumed by the period stage
        # (folded same-version copies), and control/audit/quality documents
        # are archival evidence rather than lane payload.
        if "/payload/" in source_relative:
            return "1d"
        if "/reference/" in source_relative:
            return "shared_reference"
        if "/quality/" in source_relative:
            return "archive_only"
        if source_relative.endswith(("/READY", "/audit.json", "/manifest.json", "/source-universe.json")):
            return "archive_only"
        raise BoundedError("BASE26_CLASSIFICATION_RULE_MISSING")
    if source_relative.startswith("projection/members/native5m/"):
        # Minute payload rows and the raw minute observations they project
        # are the 5m lane input; every other member is archival evidence.
        if source_relative.endswith("minute-real-observed.parquet"):
            return "5m"
        if "/ods/raw/" in source_relative:
            return "5m"
        if source_relative.endswith(("/READY", "/daily-reference.json", "/manifest.json", "/quality-status.jsonl")):
            return "archive_only"
        if "/evidence/" in source_relative:
            return "archive_only"
        raise BoundedError("BASE26_CLASSIFICATION_RULE_MISSING")
    if source_relative == "projection/payload/1d.parquet":
        return "1d"
    if source_relative == "projection/payload/5m.parquet":
        return "5m"
    if source_relative in {"projection/READY", "projection/manifest.json", "projection/config.json"}:
        return "archive_only"
    if source_relative.startswith("reference/"):
        # Delivery-level listing reference tables are frequency-neutral
        # identity companions; the period stage consumes them through the
        # folded reference versions, never per lane.
        return "shared_reference"
    if source_relative.startswith("sources/market_daily_core/artifacts/"):
        name = source_relative.rsplit("/", 1)[-1]
        if name in _DAILY_1D_ARTIFACTS:
            return "1d"
        if name in _DAILY_NATIVE_RAW:
            return "5m"
        if name in _DAILY_REFERENCE_ARTIFACTS:
            return "shared_reference"
        if name in _DAILY_ARCHIVE_ARTIFACTS:
            return "archive_only"
        raise BoundedError("BASE26_CLASSIFICATION_RULE_MISSING")
    if source_relative in {"sources/market_daily_core/READY", "sources/market_daily_core/release.json",
                           "sources/calendar_reference/READY", "sources/calendar_reference/release.json"}:
        # Release-level control documents of the raw source lanes accompany
        # their payload classification rather than the archive dump: the
        # lane products need the release identity to cite their inputs.
        return "shared_reference"
    if source_relative.startswith("sources/calendar_daily_events/"):
        return "shared_reference"
    if source_relative.startswith("sources/calendar_reference/"):
        return "shared_reference"
    if source_relative.startswith("canonical/"):
        return "1d"
    if source_relative.startswith("calendar-observation/"):
        return "shared_reference"
    raise BoundedError("BASE26_CLASSIFICATION_RULE_MISSING")


def classify_base_dwd_member(source_relative: str) -> str:
    """Predecessor DWD members are build inputs retained as archive lineage.

    The lane products never copy predecessor DWD payload: 1d bars are consumed
    through the pinned Hist-1D v2 lineage (byte-preserving modern segment) and
    every table is rebuilt by the native assembler.  Classifying them as
    archive-only keeps the archive lineage complete without duplicating
    gigabytes of rebuildable payload into lane products.
    """
    return "archive_only"


def classify_hist1d_member(source_relative: str) -> str:
    """Hist-1D v2 payload is daily-grain input; controls stay archival."""
    if source_relative.startswith("payload/"):
        return "1d"
    return "archive_only"


def classify_quark_supplement_member(source_relative: str) -> str:
    """Quark exact-gap supplement payload is lane input by its own interval;
    every other member (manifest/receipt evidence) stays archival."""
    if source_relative.startswith("payload/dwd_security_bar/interval_size=1d/"):
        return "1d"
    if source_relative.startswith("payload/dwd_security_bar/interval_size=5m/"):
        return "5m"
    return "archive_only"


def build_formal_classification(
    inputs: Any,
    *,
    o5_document: dict[str, Any],
    ods_package_id: str = "base-ods",
) -> dict[str, Any]:
    """Compose the total member classification for one frozen input closure.

    base-ods members come from the reprojected pinned O5 table (byte identity
    preserved); every other package/evidence member is classified by the
    explicit per-family rules.  The result must cover the closure totally -
    verify_ods_classification_binding re-proves exact path+sha256+size binding
    before any projection, so a stale or partial classification fails closed.
    """
    reprojected = reproject_o5_classification(o5_document)
    o5_entries = {entry["path"]: entry for entry in reprojected["entries"]}
    entries = []
    missing_o5 = []
    for sid, package in sorted(inputs.frozen["content"]["packages"].items()):
        for row in package["content"]["files"]:
            path = "members/" + sid + "/" + row["path"]
            if sid == ods_package_id:
                found = o5_entries.get(path)
                if found is None:
                    missing_o5.append(path)
                    continue
                entries.append({
                    "path": path,
                    "sha256": row["sha256"],
                    "size_bytes": row["size_bytes"],
                    "classification": found["classification"],
                    "evidence": "o5-reprojection:" + reprojected.get("o5_source_identity", ""),
                    "dependency": found.get("dependency", ""),
                })
                continue
            if sid.startswith("delivery-"):
                cls = classify_daily_member(row["path"])
            elif sid == "base-dwd":
                cls = classify_base_dwd_member(row["path"])
            elif any(
                e.get("id") == sid and e.get("purpose") == QUARK_SUPPLEMENT_EVIDENCE_PURPOSE
                for e in inputs.frozen["content"]["selection"].get("evidence", [])
            ):
                cls = classify_quark_supplement_member(row["path"])
            elif any(
                e.get("id") == sid and e.get("purpose") == HIST1D_EVIDENCE_PURPOSE
                for e in inputs.frozen["content"]["selection"].get("evidence", [])
            ):
                cls = classify_hist1d_member(row["path"])
            else:
                raise BoundedError("BASE26_CLASSIFICATION_RULE_MISSING")
            entries.append({
                "path": path,
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "classification": cls,
                "evidence": "formal-input-rules-v1",
                "dependency": "job-input-closure",
            })
    if missing_o5:
        raise BoundedError("BASE26_O5_REPROJECTION_MEMBER_MISSING")
    document = {
        "kind": "p10-base26-ods-member-classification-v1",
        "source_manifest": reprojected.get("source_manifest"),
        "o5_source_identity": reprojected.get("o5_source_identity"),
        "entries": sorted(entries, key=lambda e: e["path"]),
    }
    from .base26_frequency import validate_ods_classification, verify_ods_classification_binding

    validate_ods_classification(document)
    closure_rows = []
    for sid, package in sorted(inputs.frozen["content"]["packages"].items()):
        for row in package["content"]["files"]:
            closure_rows.append({
                "path": "members/" + sid + "/" + row["path"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
            })
    verify_ods_classification_binding(document, closure_rows)
    return document

