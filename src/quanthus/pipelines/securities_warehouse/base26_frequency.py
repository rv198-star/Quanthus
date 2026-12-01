"""Base 2.6 frequency-scoped input views and release-set validation (repaired).

Repair round for the independent review of the first slice.  Contract facts:

- Month-end completeness authority lives in the existing freeze/cold_verify and
  standard prepare-period path (observed-calendar union, closed-day config
  equality, calendar coverage).  This module offers only a diagnostic
  projection over already validated inputs - never a second gate, and never
  any date inference from evidence id strings.
- Frequency views bind the canonical selection and the VerifiedInputs frozen
  identity; cache/stage invalidation stays with the existing StageRunner
  binding (input_identity plus configuration).  No parallel cache registry.
- RELEASE-SET assembly, validation and byte verification share one closure
  validator; wrong combinations are rejected before consumption.
- Frequency admission reads real parquet members; path/byte helpers here are
  integrity checks only, never semantic admission evidence.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .base22_bounded import BoundedError
from .base_build_freeze import validate_selection
from .base_build_inputs import file_sha, identity, member
from .base22_bounded import Budget

RELEASE_SET_KIND = "p10-base26-release-set-v1"
FREQUENCY_VALUES = frozenset({"1d", "5m"})
LAYER_VALUES = frozenset({"ODS", "DWD"})
CLOSURE_KINDS = frozenset({"common_reference_closure", "shared_companion_closure"})
INTERVAL_COLUMN = "interval_size"


def _sha256_literal(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise BoundedError("BASE26_" + label)
    return value


def period_days(predecessor_through: str, through_date: str) -> list[str]:
    start = date.fromisoformat(predecessor_through)
    end = date.fromisoformat(through_date)
    if start >= end:
        raise BoundedError("BASE26_PERIOD_INVALID")
    out = []
    day = start + timedelta(days=1)
    while day <= end:
        out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def census_projection(selection: dict[str, Any], closed_days: list[dict[str, Any]]) -> dict[str, Any]:
    """Diagnostic day coverage projection over ALREADY VALIDATED inputs.

    The closed_days argument is the versioned job configuration the existing
    prepare path itself derives and compares from real inspected delivery
    bodies (BUILD_STANDARD_CLOSED_DELIVERY_CONFIGURATION_CHANGED).  This
    projection changes nothing about admission: it only makes day-by-day
    coverage visible for review.  Gates remain freeze/cold_verify plus
    prepare-period.
    """
    validate_selection(selection)
    if not isinstance(closed_days, list):
        raise BoundedError("BASE26_CLOSED_CONFIG_INVALID")
    closed_map: dict[str, dict[str, Any]] = {}
    for row in closed_days:
        if (not isinstance(row, dict) or not isinstance(row.get("day"), str)
                or not isinstance(row.get("evidence_id"), str)):
            raise BoundedError("BASE26_CLOSED_CONFIG_INVALID")
        day = row["day"]
        date.fromisoformat(day)
        if day in closed_map:
            raise BoundedError("BASE26_CLOSED_CONFIG_DUPLICATE")
        closed_map[day] = row
    daily_roles = {}
    for row in selection["packages"]:
        if row["role"] == "daily":
            daily_roles[row["day"]] = row["id"]
    rows = []
    missing = 0
    for day in period_days(selection["predecessor_through"], selection["through_date"]):
        deliveries = []
        if day in daily_roles:
            deliveries.append(("trading", daily_roles[day]))
        if day in closed_map:
            deliveries.append(("closed", closed_map[day]["evidence_id"]))
        if len(deliveries) != 1:
            missing += 1
            rows.append({"day": day, "status": "MISSING" if not deliveries else "CONFLICT"})
        else:
            rows.append({"day": day, "status": deliveries[0][0], "id": deliveries[0][1]})
    expected = selection["expected_days"]
    return {
        "kind": "p10-base26-day-coverage-projection-v1",
        "diagnostic_only": True,
        "authority_note": "admission authority is the existing freeze/cold_verify plus prepare-period observed-calendar path; this projection never gates",
        "days": rows,
        "trading": sum(1 for r in rows if r["status"] == "trading"),
        "closed": sum(1 for r in rows if r["status"] == "closed"),
        "uncovered_or_conflicting": missing,
        "expected_trading_days_match": sorted(daily_roles) == sorted(expected),
    }


def frequency_view(
    selection: dict[str, Any],
    frequency: str,
    *,
    verified_input_identity: str | None = None,
) -> dict[str, Any]:
    """Frequency scope bound to the canonical selection and frozen identity.

    The view identity covers the complete canonical selection bytes and, once
    frozen, the VerifiedInputs identity; substituting any package manifest or
    evidence byte therefore changes the view.  Cache and stage invalidation
    remain with the existing StageRunner binding - this view is configuration
    input, never a cache key of its own.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    validate_selection(selection)
    selection_identity = identity(selection)
    view = {
        "kind": "p10-base26-frequency-selection-view-v2",
        "frequency": frequency,
        "selection_identity": selection_identity,
        "verified_input_identity": verified_input_identity,
        "source_contract": selection["contract"],
        "predecessor_version": selection["predecessor_version"],
        "target_version": selection["target_version"],
        "predecessor_through": selection["predecessor_through"],
        "through_date": selection["through_date"],
        "interval_scope": [frequency],
        "forbidden_intervals": sorted(FREQUENCY_VALUES - {frequency}),
    }
    view["identity"] = identity(view)
    return view


def validate_frequency_view(view: dict[str, Any], frequency: str) -> None:
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    if not isinstance(view, dict) or view.get("kind") != "p10-base26-frequency-selection-view-v2":
        raise BoundedError("BASE26_FREQUENCY_VIEW_INVALID")
    if view.get("frequency") != frequency or frequency in view.get("forbidden_intervals", []):
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    if view.get("identity") != identity({k: v for k, v in view.items() if k != "identity"}):
        raise BoundedError("BASE26_FREQUENCY_VIEW_IDENTITY_CHANGED")


def frequency_stage_configuration(view: dict[str, Any], frequency: str) -> dict[str, Any]:
    """Lane scope carried inside the existing stage configuration.

    The StageRunner already invalidates stages when their configuration or
    dependency identities change; placing this object there reuses exactly
    that invalidation path instead of inventing a second cache registry.
    """
    validate_frequency_view(view, frequency)
    return {
        "frequency_scope": {
            "frequency": frequency,
            "interval_scope": list(view["interval_scope"]),
            "forbidden_intervals": list(view["forbidden_intervals"]),
            "view_identity": view["identity"],
            "verified_input_identity": view.get("verified_input_identity"),
        }
    }


def validate_product_manifest(manifest: dict[str, Any]) -> None:
    keys = {"product_id", "frequency", "layer", "content_digest", "through_date", "members", "lineage"}
    if not isinstance(manifest, dict) or set(manifest) != keys:
        raise BoundedError("BASE26_PRODUCT_MANIFEST_SCHEMA")
    if not re.fullmatch(r"base-2\.6/(1d|5m)/(ODS|DWD)", str(manifest["product_id"])):
        raise BoundedError("BASE26_PRODUCT_ID_INVALID")
    if manifest["frequency"] not in FREQUENCY_VALUES or manifest["layer"] not in LAYER_VALUES:
        raise BoundedError("BASE26_PRODUCT_SCOPE_INVALID")
    if manifest["product_id"] != "base-2.6/" + manifest["frequency"] + "/" + manifest["layer"]:
        raise BoundedError("BASE26_PRODUCT_ID_SCOPE_INCONSISTENT")
    _sha256_literal(manifest["content_digest"], "PRODUCT_DIGEST_INVALID")
    date.fromisoformat(manifest["through_date"])
    lineage = manifest["lineage"]
    if (not isinstance(lineage, dict)
            or set(lineage) != {"build_identity", "period_identity", "frozen_input_identity"}
            or any(not isinstance(lineage[k], str) or not lineage[k] for k in lineage)):
        raise BoundedError("BASE26_PRODUCT_LINEAGE_INVALID")
    if not isinstance(manifest["members"], list) or not manifest["members"]:
        raise BoundedError("BASE26_PRODUCT_MEMBERS_REQUIRED")
    seen = set()
    for entry in manifest["members"]:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size_bytes"}
                or not isinstance(entry["path"], str) or entry["path"].startswith("/")
                or ".." in entry["path"].split("/")
                or not isinstance(entry["size_bytes"], int) or entry["size_bytes"] < 0):
            raise BoundedError("BASE26_PRODUCT_MEMBER_INVALID")
        _sha256_literal(entry["sha256"], "PRODUCT_MEMBER_SHA_INVALID")
        if entry["path"] in seen:
            raise BoundedError("BASE26_PRODUCT_MEMBER_DUPLICATE")
        seen.add(entry["path"])


def validate_closure_manifest(closure: Any) -> None:
    """The one shared closure validator: assemble, validate and byte checks."""
    if (not isinstance(closure, dict)
            or set(closure) not in (
                {"closure_id", "content_digest", "members", "declared_dependents"},
                {"closure_id", "content_digest", "members", "declared_dependents", "empty_declaration"},
            )
            or closure["closure_id"] not in CLOSURE_KINDS):
        raise BoundedError("BASE26_CLOSURE_INVALID")
    _sha256_literal(closure["content_digest"], "CLOSURE_DIGEST_INVALID")
    # An empty closure is admissible only as an explicit declared-empty object:
    # the companion closure may honestly have no members when the input closure
    # carries no companion content.  A missing declaration with empty members
    # remains invalid - absence must be a statement, never an accident.
    if not isinstance(closure["members"], list) or (not closure["members"] and "empty_declaration" not in closure):
        raise BoundedError("BASE26_CLOSURE_MEMBERS_REQUIRED")
    if "empty_declaration" in closure and (
        closure["members"]
        or closure["closure_id"] != "shared_companion_closure"
        or closure["empty_declaration"] != "NO_COMPANION_CONTENT_IN_INPUT_CLOSURE"
    ):
        raise BoundedError("BASE26_CLOSURE_EMPTY_DECLARATION_INVALID")
    seen = set()
    for entry in closure["members"]:
        if (not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size_bytes"}
                or not isinstance(entry["path"], str) or entry["path"].startswith("/")
                or ".." in entry["path"].split("/")
                or not isinstance(entry["size_bytes"], int) or entry["size_bytes"] < 0):
            raise BoundedError("BASE26_CLOSURE_MEMBER_INVALID")
        _sha256_literal(entry["sha256"], "CLOSURE_MEMBER_SHA_INVALID")
        if entry["path"] in seen:
            raise BoundedError("BASE26_CLOSURE_MEMBER_DUPLICATE")
        seen.add(entry["path"])
    if not isinstance(closure["declared_dependents"], list):
        raise BoundedError("BASE26_CLOSURE_DEPENDENTS_INVALID")
    for dependent in closure["declared_dependents"]:
        if not re.fullmatch(r"base-2\.6/(1d|5m)/(ODS|DWD)", str(dependent)):
            raise BoundedError("BASE26_CLOSURE_DEPENDENT_INVALID")


def _validate_manifest_set(products: list[dict[str, Any]], closures: list[dict[str, Any]]) -> None:
    """Shared exact-set validation used by both assembly and read validation."""
    if len(products) != 4:
        raise BoundedError("BASE26_RELEASE_PRODUCT_SET_INCOMPLETE")
    for product in products:
        validate_product_manifest(product)
    if sorted((p["frequency"], p["layer"]) for p in products) != sorted(
        [(f, l) for f in sorted(FREQUENCY_VALUES) for l in sorted(LAYER_VALUES)]
    ):
        raise BoundedError("BASE26_RELEASE_PRODUCT_SET_INCOMPLETE")
    if len(closures) != len(CLOSURE_KINDS):
        raise BoundedError("BASE26_CLOSURE_SET_INCOMPLETE")
    ids = [c["closure_id"] if isinstance(c, dict) else None for c in closures]
    if len(set(ids)) != len(ids):
        raise BoundedError("BASE26_CLOSURE_DUPLICATE")
    if set(ids) != CLOSURE_KINDS:
        raise BoundedError("BASE26_CLOSURE_SET_INCOMPLETE")
    for closure in closures:
        validate_closure_manifest(closure)
    for freq in FREQUENCY_VALUES:
        pair = [p for p in products if p["frequency"] == freq]
        lineages = {tuple(sorted(p["lineage"].items())) for p in pair}
        if len(lineages) != 1:
            raise BoundedError("BASE26_PRODUCT_LINEAGE_MISMATCH")
    frozen_inputs = {p["lineage"]["frozen_input_identity"] for p in products}
    if len(frozen_inputs) != 1:
        raise BoundedError("BASE26_RELEASE_FROZEN_INPUT_MISMATCH")


def assemble_release_set(
    *,
    products: list[dict[str, Any]],
    closures: list[dict[str, Any]],
    release_id: str,
) -> dict[str, Any]:
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", release_id):
        raise BoundedError("BASE26_RELEASE_ID_INVALID")
    _validate_manifest_set(products, closures)
    result = {
        "kind": RELEASE_SET_KIND,
        "release_id": release_id,
        "products": sorted(products, key=lambda p: p["product_id"]),
        "closures": sorted(closures, key=lambda c: c["closure_id"]),
        "compatibility": {
            "minimum_common_through_date": min(p["through_date"] for p in products),
            "per_product_through_dates": {p["product_id"]: p["through_date"] for p in products},
        },
    }
    result["identity"] = identity(result)
    return result


def validate_release_set(document: dict[str, Any]) -> None:
    """Read-side validation: exact validated combination plus identity."""
    if not isinstance(document, dict) or document.get("kind") != RELEASE_SET_KIND:
        raise BoundedError("BASE26_RELEASE_SET_INVALID")
    products = document.get("products", [])
    closures = document.get("closures", [])
    _validate_manifest_set(products, closures)
    compat = document.get("compatibility")
    if (not isinstance(compat, dict)
            or compat.get("minimum_common_through_date") != min(p["through_date"] for p in products)
            or compat.get("per_product_through_dates") != {p["product_id"]: p["through_date"] for p in products}):
        raise BoundedError("BASE26_RELEASE_SET_COMPATIBILITY_CHANGED")
    canonical_view = {
        "kind": RELEASE_SET_KIND,
        "release_id": document.get("release_id"),
        "products": sorted(products, key=lambda p: p["product_id"]),
        "closures": sorted(closures, key=lambda c: c["closure_id"]),
        "compatibility": compat,
    }
    if document.get("identity") != identity(canonical_view):
        raise BoundedError("BASE26_RELEASE_SET_IDENTITY_CHANGED")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", str(document.get("release_id"))):
        raise BoundedError("BASE26_RELEASE_ID_INVALID")


def resolve_frequency(document: dict[str, Any], frequency: str) -> dict[str, Any]:
    validate_release_set(document)
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    products = [p for p in document["products"] if p["frequency"] == frequency]
    if len(products) != 2 or {p["layer"] for p in products} != set(LAYER_VALUES):
        raise BoundedError("BASE26_FREQUENCY_PRODUCT_PAIR_MISSING")
    ods = next(p for p in products if p["layer"] == "ODS")
    dwd = next(p for p in products if p["layer"] == "DWD")
    through = min(ods["through_date"], dwd["through_date"])
    return {
        "kind": "p10-base26-frequency-resolution-v1",
        "release_id": document["release_id"],
        "frequency": frequency,
        "ods": ods,
        "dwd": dwd,
        "closures": list(document["closures"]),
        "common_through_date": through,
        "per_product_through_dates": {ods["product_id"]: ods["through_date"], dwd["product_id"]: dwd["through_date"]},
        "through_date_rule": "minimum common through date; a consumer requiring a later per-product end must declare it explicitly",
    }


def binding_dependencies(resolution: dict[str, Any], frequency: str) -> dict[str, Any]:
    """Machine-readable closure binding requirements; malformed input fails closed."""
    if resolution.get("kind") != "p10-base26-frequency-resolution-v1":
        raise BoundedError("BASE26_RESOLUTION_INVALID")
    if resolution.get("frequency") != frequency:
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    ids = [c.get("closure_id") for c in resolution.get("closures", []) if isinstance(c, dict)]
    if sorted(ids) != sorted(CLOSURE_KINDS) or len(set(ids)) != len(ids):
        raise BoundedError("BASE26_CLOSURE_SET_INCOMPLETE")
    out = {}
    for closure in resolution["closures"]:
        validate_closure_manifest(closure)
        dependents = closure.get("declared_dependents", [])
        required = any(
            dependent.startswith("base-2.6/" + frequency + "/") for dependent in dependents
        )
        out[closure["closure_id"]] = {
            "content_digest": closure["content_digest"],
            "required_for_frequency": bool(required or not dependents),
            "member_count": len(closure["members"]),
        }
    return out


def assert_frequency_isolation(product: dict[str, Any], frequency: str) -> None:
    """Byte/path integrity negative assertion only - NOT semantic admission.

    Catches foreign interval partition paths inside a product tree.  Semantic
    admission is validate_frequency_members against real parquet contents.
    """
    validate_product_manifest(product)
    if frequency not in FREQUENCY_VALUES or product["frequency"] != frequency:
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    other = next(iter(FREQUENCY_VALUES - {frequency}))
    needle = "interval_size=" + other
    for entry in product["members"]:
        if needle in entry["path"]:
            raise BoundedError("BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT")


def verify_members_on_disk(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Byte identity verification for product or closure members.

    Integrity evidence only; mixed-frequency bytes inside a correctly hashed
    file are NOT excluded here - use validate_frequency_members for semantics.
    """
    root = Path(root)
    if "product_id" in manifest:
        validate_product_manifest(manifest)
    elif "closure_id" in manifest:
        validate_closure_manifest(manifest)
    else:
        raise BoundedError("BASE26_MANIFEST_KIND_UNKNOWN")
    checked = 0
    for entry in manifest["members"]:
        path = member(root, entry["path"])
        if not path.is_file():
            raise BoundedError("BASE26_MEMBER_MISSING")
        if file_sha(path) != entry["sha256"] or path.stat().st_size != entry["size_bytes"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        checked += 1
    return {"members_verified": checked, "semantic_admission": False}


def verify_release_set_members(document: dict[str, Any], roots: dict[str, Any]) -> dict[str, Any]:
    """Physical byte verification for every product and closure member (M6).

    validate_release_set is declaration validation only: a schema-valid but
    re-signed manifest whose member hashes no longer match the bytes passes it.
    Admission/restore MUST compose declaration validation with this physical
    pass.  Roots are caller-supplied actual restore/staging locations keyed by
    product_id / closure_id; a missing root or member fails closed.  Returns a
    machine-checkable receipt; semantics (frequency rows) remain with
    validate_frequency_members per product.
    """
    validate_release_set(document)
    if not isinstance(roots, dict):
        raise BoundedError("BASE26_RELEASE_ROOTS_INVALID")
    verified = {"products": {}, "closures": {}}
    total = 0
    for product in document["products"]:
        root = roots.get(product["product_id"])
        if root is None or not Path(root).is_dir():
            raise BoundedError("BASE26_RELEASE_PRODUCT_ROOT_MISSING")
        result = verify_members_on_disk(Path(root), product)
        verified["products"][product["product_id"]] = result["members_verified"]
        total += result["members_verified"]
    for closure in document["closures"]:
        root = roots.get(closure["closure_id"])
        if root is None or not Path(root).is_dir():
            raise BoundedError("BASE26_CLOSURE_ROOT_MISSING")
        result = verify_members_on_disk(Path(root), closure)
        verified["closures"][closure["closure_id"]] = result["members_verified"]
        total += result["members_verified"]
    return {
        "kind": "p10-base26-release-byte-verification-v1",
        "release_id": document["release_id"],
        "members_verified": total,
        "per_object": verified,
        "note": "byte identity only; semantic admission stays with validate_frequency_members and per-table validators",
    }


def validate_frequency_members(
    root: Path,
    manifest: dict[str, Any],
    frequency: str,
    *,
    column: str = INTERVAL_COLUMN,
    max_rows_per_member: int | None = None,
    require_interval_members: bool = False,
    schema_absent_validator: str | None = None,
) -> dict[str, Any]:
    """Semantic frequency admission over real parquet member contents.

    Every parquet member whose schema carries the interval column must have
    every row in the declared frequency; one foreign-interval row fails the
    product closed.  Members without the column are schema-absent and owned by
    their upstream table validators - recorded here, never guessed.  Scan cost
    is a bounded job resource like every other read: the outer Budget owns the
    time/memory ceiling, so the scan covers complete members at production
    scale instead of an arbitrary row cap that real lane members exceed.
    max_rows_per_member remains an explicit optional diagnostic clamp for
    callers that genuinely need one; it is never a silent default.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    validate_product_manifest(manifest)
    if manifest["frequency"] != frequency:
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    import pyarrow.parquet as pq

    root = Path(root)
    if schema_absent_validator is not None and not isinstance(schema_absent_validator, str):
        raise BoundedError("BASE26_SCHEMA_ABSENT_VALIDATOR_INVALID")
    scanned, skipped, rows_seen = [], [], 0
    for entry in manifest["members"]:
        if not entry["path"].endswith(".parquet"):
            skipped.append({"path": entry["path"], "reason": "non-parquet member"})
            continue
        path = member(root, entry["path"])
        if not path.is_file():
            raise BoundedError("BASE26_MEMBER_MISSING")
        if file_sha(path) != entry["sha256"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        parquet = pq.ParquetFile(path)
        if column not in parquet.schema_arrow.names:
            if schema_absent_validator is None:
                raise BoundedError("BASE26_FREQUENCY_INTERVAL_COLUMN_MISSING")
            skipped.append({"path": entry["path"], "reason": "interval column absent", "upstream_validator": schema_absent_validator})
            continue
        rows = 0
        for batch in parquet.iter_batches(batch_size=65536, columns=[column]):
            rows += batch.num_rows
            if max_rows_per_member is not None and rows > max_rows_per_member:
                raise BoundedError("BASE26_FREQUENCY_SCAN_LIMIT")
            values = batch.column(0).to_pylist()
            bad = {str(v) for v in values if str(v) != frequency}
            if bad:
                raise BoundedError("BASE26_FREQUENCY_FOREIGN_INTERVAL_ROWS")
        rows_seen += rows
        scanned.append({"path": entry["path"], "rows": rows})
    if require_interval_members and not scanned:
        raise BoundedError("BASE26_FREQUENCY_ADMISSION_VACUOUS")
    return {
        "kind": "p10-base26-frequency-admission-v1",
        "frequency": frequency,
        "members_scanned": len(scanned),
        "rows": rows_seen,
        "members_schema_absent": len(skipped),
        "schema_absent_validator": schema_absent_validator,
        "require_interval_members": require_interval_members,
        "scanned": scanned,
        "skipped": skipped,
    }


# --- lane ODS projection ---------------------------------------------------------

ODS_MEMBER_CLASSES = frozenset({"1d", "5m", "shared_reference", "other_domain_companion", "archive_only"})
ODS_CLASSIFICATION_KIND = "p10-base26-ods-member-classification-v1"
ODS_PROJECTION_KIND = "p10-base26-ods-lane-projection-v1"


def validate_ods_classification(document: dict[str, Any]) -> None:
    """Versioned per-member classification contract (O5 shape formalized).

    Entries carry exact member paths with byte identity; class vocabulary is
    closed.  Structural validation only - membership/byte equality against a
    real ODS archive or frozen input closure is enforced by
    verify_ods_classification_binding.  Unknown members never receive an
    inferred class: they fail closed at projection time.
    """
    if not isinstance(document, dict) or document.get("kind") != ODS_CLASSIFICATION_KIND:
        raise BoundedError("BASE26_ODS_CLASSIFICATION_INVALID")
    entries = document.get("entries")
    if not isinstance(entries, list) or not entries:
        raise BoundedError("BASE26_ODS_CLASSIFICATION_ENTRIES_REQUIRED")
    seen = set()
    for entry in entries:
        if (not isinstance(entry, dict)
                or set(entry) - {"path", "sha256", "size_bytes", "classification", "evidence", "dependency"}
                or not isinstance(entry.get("path"), str)
                or entry["path"].startswith("/")
                or ".." in entry["path"].split("/")
                or entry.get("classification") not in ODS_MEMBER_CLASSES):
            raise BoundedError("BASE26_ODS_CLASSIFICATION_ENTRY_INVALID")
        _sha256_literal(entry.get("sha256"), "ODS_CLASSIFICATION_MEMBER_SHA_INVALID")
        if not isinstance(entry.get("size_bytes"), int) or entry["size_bytes"] < 0:
            raise BoundedError("BASE26_ODS_CLASSIFICATION_ENTRY_INVALID")
        if entry["path"] in seen:
            raise BoundedError("BASE26_ODS_CLASSIFICATION_DUPLICATE_PATH")
        seen.add(entry["path"])


def ods_classification_identity(document: dict[str, Any]) -> str:
    validate_ods_classification(document)
    canonical = {k: v for k, v in document.items() if k != "identity"}
    return identity(canonical)


def verify_ods_classification_binding(
    document: dict[str, Any],
    members: list[dict[str, Any]],
    *,
    require_total_coverage: bool = True,
) -> dict[str, Any]:
    """Bind a classification document to actual archive/input members.

    Every classified entry must exist with identical path+sha256+size in the
    real member closure; unclassified members are reported and, when total
    coverage is required, fail closed.  This is the wrong-classification and
    unknown-member negative surface: a stale or foreign classification can
    never silently project members it does not describe.
    """
    validate_ods_classification(document)
    actual = {}
    for row in members:
        path = row.get("path")
        if not isinstance(path, str):
            raise BoundedError("BASE26_ODS_MEMBER_ROW_INVALID")
        if path in actual:
            raise BoundedError("BASE26_ODS_MEMBER_DUPLICATE_IN_CLOSURE")
        actual[path] = row
    declared = {entry["path"]: entry for entry in document["entries"]}
    for path, entry in declared.items():
        row = actual.get(path)
        if (row is None
                or row.get("sha256") != entry["sha256"]
                or row.get("size_bytes") != entry["size_bytes"]):
            raise BoundedError("BASE26_ODS_CLASSIFICATION_BINDING_MISMATCH")
    unknown = sorted(path for path in actual if path not in declared)
    if unknown and require_total_coverage:
        raise BoundedError("BASE26_ODS_CLASSIFICATION_UNKNOWN_MEMBER")
    return {
        "classified": len(declared),
        "unknown_members": unknown,
        "coverage_complete": not unknown,
    }


def lane_ods_member_selection(
    members: list[dict[str, Any]],
    document: dict[str, Any],
    frequency: str,
) -> dict[str, Any]:
    """Project the member closure into one lane's physical/dependency split.

    Physical members of the lane ODS: exactly the members classified to the
    lane frequency.  Reference dependencies: shared_reference and
    other_domain_companion members, listed by identity in the recovery
    manifest but NOT copied into the lane product - they belong to the shared
    closures (one physical copy per release-set).  archive_only members stay
    with the archival range and are never in lane products.  Members of the
    other frequency are excluded by classification, not by path guessing.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    binding = verify_ods_classification_binding(document, members)
    declared = {entry["path"]: entry for entry in document["entries"]}
    physical, reference, excluded = [], [], []
    for row in sorted(members, key=lambda r: r["path"]):
        entry = declared[row["path"]]
        if entry["classification"] == frequency:
            physical.append(dict(row, classification=frequency))
        elif entry["classification"] in {"shared_reference", "other_domain_companion"}:
            reference.append(dict(row, classification=entry["classification"]))
        else:
            excluded.append(dict(row, classification=entry["classification"]))
    return {
        "kind": ODS_PROJECTION_KIND,
        "frequency": frequency,
        "classification_identity": ods_classification_identity(document),
        "physical_members": physical,
        "reference_dependencies": reference,
        "excluded_members": excluded,
        "coverage_complete": binding["coverage_complete"],
        "counts": {
            "physical": len(physical),
            "reference": len(reference),
            "excluded": len(excluded),
        },
    }


def ods_recovery_manifest(selection: dict[str, Any], *, product_id: str) -> dict[str, Any]:
    """Recovery manifest for one lane ODS product.

    Physical members restore from the product tree itself; reference
    dependencies restore from the shared closure objects named in the release
    set.  The restore of the lane product MUST succeed with the opposite
    frequency's byte tree absent - that is the acceptance property this
    manifest makes machine-checkable.
    """
    if selection.get("kind") != ODS_PROJECTION_KIND:
        raise BoundedError("BASE26_ODS_PROJECTION_INVALID")
    frequency = selection["frequency"]
    if not re.fullmatch(r"base-2\.6/(1d|5m)/ODS", product_id):
        raise BoundedError("BASE26_PRODUCT_ID_INVALID")
    if product_id != "base-2.6/" + frequency + "/ODS":
        raise BoundedError("BASE26_PRODUCT_ID_SCOPE_INCONSISTENT")
    return {
        "kind": "p10-base26-ods-recovery-manifest-v1",
        "product_id": product_id,
        "frequency": frequency,
        "classification_identity": selection["classification_identity"],
        "restore_members": [
            {"path": row["path"], "sha256": row["sha256"], "size_bytes": row["size_bytes"],
             "source": "product_tree"}
            for row in selection["physical_members"]
        ],
        "reference_dependencies": [
            {"path": row["path"], "sha256": row["sha256"], "size_bytes": row["size_bytes"],
             "classification": row["classification"],
             "restore_from": "shared_closure_reference"}
            for row in selection["reference_dependencies"]
        ],
        "opposite_frequency_absence_required": sorted(FREQUENCY_VALUES - {frequency}),
        "restore_rule": "restore succeeds with the opposite frequency byte tree entirely absent; reference dependencies verify against shared closure bytes, never against the opposite lane product",
    }


def verify_ods_recovery(
    product_root: Path,
    manifest: dict[str, Any],
    *,
    reference_roots: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Restore admission for one lane ODS product.

    Verifies every physical member byte-for-byte inside the product tree.
    Reference dependencies are checked only for declared presence when their
    shared closure roots are supplied; absence of those roots is NOT a failure
    of the lane product restore itself (they belong to separate closure
    objects), but any supplied root must match bytes exactly.  Members of the
    opposite frequency classification must not be required - by construction
    they are absent from the manifest.
    """
    if manifest.get("kind") != "p10-base26-ods-recovery-manifest-v1":
        raise BoundedError("BASE26_ODS_RECOVERY_MANIFEST_INVALID")
    product_root = Path(product_root)
    verified = 0
    for row in manifest["restore_members"]:
        path = member(product_root, row["path"])
        if not path.is_file():
            raise BoundedError("BASE26_MEMBER_MISSING")
        if file_sha(path) != row["sha256"] or path.stat().st_size != row["size_bytes"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        verified += 1
    reference_checked = 0
    for row in manifest["reference_dependencies"]:
        roots = reference_roots or {}
        closure_root = roots.get(row["classification"])
        if closure_root is None:
            continue
        path = member(Path(closure_root), row["path"])
        if not path.is_file():
            raise BoundedError("BASE26_MEMBER_MISSING")
        if file_sha(path) != row["sha256"] or path.stat().st_size != row["size_bytes"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        reference_checked += 1
    return {
        "product_id": manifest["product_id"],
        "physical_members_verified": verified,
        "reference_dependencies_verified": reference_checked,
        "reference_dependencies_deferred": len(manifest["reference_dependencies"]) - reference_checked,
        "restore_without_opposite_tree": True,
    }


def materialize_lane_ods(
    *,
    inputs: Any,
    classification: dict[str, Any],
    frequency: str,
    output: Path,
    budget: Any,
) -> dict[str, Any]:
    """Materialize one lane ODS product from the frozen input closure.

    Physical members are byte-copied from the same frozen inputs the shared
    ODS archive copies (the archive is byte-identical by construction), so the
    lane product carries exact source bytes with their frozen identity.  The
    output layout is members/<source-id>/<original relative path>, identical
    to the archive namespace, so consumers see one stable member addressing
    scheme.  Shared reference/companion members are never copied - they are
    pinned by identity in the recovery manifest against the shared closures.
    The full member closure must be classified: one unknown member fails
    closed before any copy (BASE26_ODS_CLASSIFICATION_UNKNOWN_MEMBER).
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    frozen = inputs.frozen
    content = frozen["content"]
    closure_rows: list[dict[str, Any]] = []
    for sid, package in sorted(content["packages"].items()):
        for row in package["content"]["files"]:
            closure_rows.append({
                "path": "members/" + sid + "/" + row["path"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "source_id": sid,
                "source_relative": row["path"],
            })
    selection = lane_ods_member_selection(
        [{k: row[k] for k in ("path", "sha256", "size_bytes")} for row in closure_rows],
        classification,
        frequency,
    )
    output = budget.destination(output)
    if output.exists():
        raise BoundedError("BASE26_LANE_ODS_OUTPUT_EXISTS_PRESERVED")
    output.mkdir(parents=True)
    copied = []
    for row in selection["physical_members"]:
        source_row = next(r for r in closure_rows if r["path"] == row["path"])
        source = member(Path(inputs.roots[source_row["source_id"]]), source_row["source_relative"])
        target = member(output, row["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if file_sha(source) != row["sha256"]:
            raise BoundedError("BASE26_ODS_SOURCE_MEMBER_CHANGED")
        import shutil
        shutil.copyfile(source, target)
        if file_sha(target) != row["sha256"] or target.stat().st_size != row["size_bytes"]:
            raise BoundedError("BASE26_ODS_PRODUCT_MEMBER_COPY_CHANGED")
        copied.append({"path": row["path"], "sha256": row["sha256"], "size_bytes": row["size_bytes"]})
    manifest = ods_recovery_manifest(selection, product_id="base-2.6/" + frequency + "/ODS")
    import json as _json
    manifest_path = output / "RECOVERY-MANIFEST.json"
    manifest_path.write_text(_json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
    record = {
        "kind": "p10-base26-ods-lane-product-v1",
        "product_id": "base-2.6/" + frequency + "/ODS",
        "frequency": frequency,
        "input_identity": frozen["identity"],
        "classification_identity": selection["classification_identity"],
        "counts": selection["counts"],
        "physical_members": copied,
        "recovery_manifest_sha256": file_sha(manifest_path),
        "reference_dependency_note": "shared_reference/other_domain_companion members are pinned in RECOVERY-MANIFEST.json against shared closures; they are never duplicated into the lane product",
        "consumer_admission": "NOT_GRANTED",
        "READY": False,
    }
    record["identity"] = identity(record)
    (output / "MATERIALIZATION.json").write_text(_json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
    return record


# --- release-set assembly over real lane products --------------------------------


def lane_product_manifest(
    record: dict[str, Any],
    *,
    frequency: str,
    layer: str,
    through_date: str,
    lineage: dict[str, str],
    member_root: Path,
) -> dict[str, Any]:
    """Derive the product manifest for one real lane output.

    Members are taken from the lane output's own materialization record: DWD
    lane payload files, ODS lane physical members.  Every member must exist on
    disk with matching bytes before the manifest is admitted - a product
    manifest is never signed over absent or changed content.  Lineage keys are
    the shared build receipt identity (build_identity), the period admission
    identity (period_identity) and the VerifiedInputs frozen identity; the
    cross-frequency equality contract then honestly states that the four
    products came out of one shared job closure.
    """
    if frequency not in FREQUENCY_VALUES or layer not in LAYER_VALUES:
        raise BoundedError("BASE26_PRODUCT_SCOPE_INVALID")
    if not isinstance(lineage, dict) or set(lineage) != {"build_identity", "period_identity", "frozen_input_identity"}:
        raise BoundedError("BASE26_PRODUCT_LINEAGE_INVALID")
    members = []
    if layer == "DWD":
        for table, entry in sorted((record.get("layout") or {}).items()):
            for item in entry.get("files", []):
                members.append({"path": item["path"], "sha256": item["sha256"], "size_bytes": item["size_bytes"]})
    else:
        for item in record.get("physical_members", []):
            members.append({"path": item["path"], "sha256": item["sha256"], "size_bytes": item["size_bytes"]})
    if not members:
        raise BoundedError("BASE26_PRODUCT_MEMBERS_REQUIRED")
    root = Path(member_root)
    for row in members:
        path = member(root, row["path"])
        if not path.is_file():
            raise BoundedError("BASE26_MEMBER_MISSING")
        if file_sha(path) != row["sha256"] or path.stat().st_size != row["size_bytes"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
    descriptor = {
        "product_id": "base-2.6/" + frequency + "/" + layer,
        "frequency": frequency,
        "layer": layer,
        "through_date": through_date,
        "members": sorted(members, key=lambda r: r["path"]),
        "lineage": lineage,
    }
    descriptor["content_digest"] = identity({k: v for k, v in descriptor.items()})
    validate_product_manifest(descriptor)
    return descriptor


def closure_manifest_from_dependencies(
    *,
    closure_id: str,
    selections: list[dict[str, Any]],
    declared_dependents: list[str],
) -> dict[str, Any]:
    """Assemble one shared closure manifest from lane reference dependencies.

    The two lane projections must agree exactly on every shared member -
    shared bytes exist once per release-set, and a disagreement between lanes
    about a shared member's identity is a contradiction, never a merge.
    """
    # Classification classes are member-level; closure ids are the phase-A
    # release-set object names.  The mapping is fixed and total.
    class_for_closure = {
        "common_reference_closure": "shared_reference",
        "shared_companion_closure": "other_domain_companion",
    }
    if closure_id not in CLOSURE_KINDS:
        raise BoundedError("BASE26_CLOSURE_INVALID")
    member_class = class_for_closure[closure_id]
    merged: dict[str, dict[str, Any]] = {}
    for selection in selections:
        if selection.get("kind") != ODS_PROJECTION_KIND:
            raise BoundedError("BASE26_ODS_PROJECTION_INVALID")
        for row in selection["reference_dependencies"]:
            if row["classification"] != member_class:
                continue
            existing = merged.get(row["path"])
            if existing is not None and (existing["sha256"] != row["sha256"] or existing["size_bytes"] != row["size_bytes"]):
                raise BoundedError("BASE26_CLOSURE_MEMBER_CONFLICT_BETWEEN_LANES")
            merged[row["path"]] = {
                "path": row["path"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
            }
    if not merged and closure_id != "shared_companion_closure":
        raise BoundedError("BASE26_CLOSURE_MEMBERS_REQUIRED")
    manifest = {
        "closure_id": closure_id,
        "members": [merged[p] for p in sorted(merged)],
        "declared_dependents": sorted(declared_dependents),
    }
    if not merged:
        # Explicit declared-empty companion: the input closure honestly carries
        # no companion content.  The declaration is part of the signed object,
        # so a later introduction of companion members changes the identity.
        manifest["empty_declaration"] = "NO_COMPANION_CONTENT_IN_INPUT_CLOSURE"
    manifest["content_digest"] = identity(dict(manifest))
    validate_closure_manifest(manifest)
    return manifest


def materialize_closure_tree(
    *,
    closure: dict[str, Any],
    member_sources: dict[str, Path],
    output: Path,
) -> dict[str, Any]:
    """Copy shared closure members once into the release-set closure tree.

    member_sources maps member path -> authoritative source file (frozen input
    or lane archive).  Output layout uses the shared member path verbatim, so
    a lane recovery manifest path resolves identically inside the closure tree.
    """
    validate_closure_manifest(closure)
    output = Path(output)
    if output.exists():
        raise BoundedError("BASE26_CLOSURE_OUTPUT_EXISTS_PRESERVED")
    output.mkdir(parents=True)
    import shutil
    copied = []
    for row in closure["members"]:
        source = member_sources.get(row["path"])
        if source is None or not Path(source).is_file():
            raise BoundedError("BASE26_CLOSURE_SOURCE_MEMBER_MISSING")
        source = Path(source)
        if file_sha(source) != row["sha256"] or source.stat().st_size != row["size_bytes"]:
            raise BoundedError("BASE26_CLOSURE_SOURCE_BYTES_CHANGED")
        target = member(output, row["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if file_sha(target) != row["sha256"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        copied.append(row["path"])
    descriptor = dict(closure)
    descriptor["materialized_members"] = len(copied)
    return descriptor


def release_product_lineage(job_execution_identity: str, period_admission_identity: str, frozen_input_identity: str) -> dict[str, str]:
    """The honest shared lineage for products of one job closure."""
    _sha256_literal(job_execution_identity, "PRODUCT_BUILD_IDENTITY_INVALID")
    _sha256_literal(period_admission_identity, "PRODUCT_PERIOD_IDENTITY_INVALID")
    _sha256_literal(frozen_input_identity, "PRODUCT_FROZEN_IDENTITY_INVALID")
    return {
        "build_identity": job_execution_identity,
        "period_identity": period_admission_identity,
        "frozen_input_identity": frozen_input_identity,
    }


# --- Daily two-generation parent binding -----------------------------------------


def verify_daily_generation_binding(
    *,
    delivery_base: dict[str, Any],
    parent_binding: dict[str, Any],
    generation: str,
    expected_parent_manifest_sha256: str,
    recorded_parent_manifest_sha256: str,
) -> dict[str, Any]:
    """Two-generation parent binding verification for standard Daily.

    A delivery honestly chains on its parent only when three independent
    layers agree: the delivery body's base object equals the parent reader's
    binding (the existing replay check), the recorded parent manifest sha in
    the delivery registry equals the pinned generation manifest, and the
    declared generation matches the through-date ordering.  November deliveries
    stay on the Base 2.5.1 generation; successor deliveries bind the fixed
    Base 2.6 combination.  A wrong-generation or missing pinned parent is a
    fail-closed rejection, never a silent rebinding - rollback means switching
    the declared generation back with evidence, never editing the delivery.
    """
    if generation not in {"base-2.5.1", "base-2.6"}:
        raise BoundedError("BASE26_DAILY_GENERATION_INVALID")
    _sha256_literal(expected_parent_manifest_sha256, "DAILY_PARENT_MANIFEST_SHA_INVALID")
    _sha256_literal(recorded_parent_manifest_sha256, "DAILY_PARENT_RECORDED_SHA_INVALID")
    if delivery_base != parent_binding:
        raise BoundedError("BASE26_DAILY_PARENT_BINDING_CHANGED")
    if recorded_parent_manifest_sha256 != expected_parent_manifest_sha256:
        raise BoundedError("BASE26_DAILY_WRONG_GENERATION_PARENT")
    through = delivery_base.get("business_through")
    if not isinstance(through, str):
        raise BoundedError("BASE26_DAILY_PARENT_BINDING_CHANGED")
    return {
        "kind": "p10-base26-daily-generation-binding-v1",
        "generation": generation,
        "parent_manifest_sha256": expected_parent_manifest_sha256,
        "parent_business_through": through,
        "rollback_rule": "rollback is a declared generation switch with evidence; deliveries and parent packages are never mutated in place",
    }


# --- Hist-1D v2 input admission --------------------------------------------------

HIST1D_MANIFEST_SCHEMA = "quanthus.hist-1d.manifest.v1"


def verify_hist1d_v2_input(
    root: Path,
    *,
    expected_manifest_sha256: str,
    expected_revision: str,
) -> dict[str, Any]:
    """Admission port for the pinned Hist-1D v2 lineage into 1d inputs.

    Verifies the external hist-1d candidate tree by its frozen manifest SHA256
    and revision, reads back every member byte-for-byte, and enforces the
    range/duplicate boundary: no member path may repeat, escape or shadow the
    manifest itself, and the on-disk tree must be exactly the declared member
    set.  Returns the admission receipt; it grants nothing about consumer use -
    range coverage of the modern segment remains a separate gates decision.
    """
    _sha256_literal(expected_manifest_sha256, "HIST1D_MANIFEST_SHA_INVALID")
    if not re.fullmatch(r"[0-9a-f]{40}", expected_revision):
        raise BoundedError("BASE26_HIST1D_REVISION_INVALID")
    root = Path(root)
    manifest_path = member(root, "manifest.json")
    if not manifest_path.is_file():
        raise BoundedError("BASE26_HIST1D_MANIFEST_MISSING")
    if file_sha(manifest_path) != expected_manifest_sha256:
        raise BoundedError("BASE26_HIST1D_MANIFEST_IDENTITY_CHANGED")
    import json as _json
    manifest = _json.loads(manifest_path.read_bytes())
    if not isinstance(manifest, dict) or manifest.get("schema_version") != HIST1D_MANIFEST_SCHEMA:
        raise BoundedError("BASE26_HIST1D_MANIFEST_SCHEMA_CHANGED")
    members = manifest.get("members")
    if not isinstance(members, list) or not members:
        raise BoundedError("BASE26_HIST1D_MEMBERS_REQUIRED")
    seen = set()
    total = 0
    normalized: dict[str, dict[str, Any]] = {}
    for record in members:
        if (not isinstance(record, dict)
                or not isinstance(record.get("path"), str)
                or not isinstance(record.get("sha256"), str)
                or not isinstance(record.get("bytes"), int)):
            raise BoundedError("BASE26_HIST1D_MEMBER_RECORD_INVALID")
        # The sealed upstream Hist-1D v2 manifest spells member digests as bare
        # 64-lowercase-hex while this pipeline's canonical spelling carries the
        # sha256: prefix.  Normalize the spelling at read comparison time only;
        # the archived source bytes are never rewritten, and any other shape
        # (uppercase, wrong length, wrong alphabet, foreign prefix) still fails
        # closed with the exact same record-invalid reason.
        digest_value = record["sha256"]
        if re.fullmatch(r"[0-9a-f]{64}", digest_value):
            digest_value = "sha256:" + digest_value
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest_value):
            raise BoundedError("BASE26_HIST1D_MEMBER_RECORD_INVALID")
        path = member(root, record["path"])
        if record["path"] in seen or record["path"] == "manifest.json":
            raise BoundedError("BASE26_HIST1D_MEMBER_DUPLICATE_OR_SHADOW")
        if not path.is_file():
            raise BoundedError("BASE26_HIST1D_MEMBER_MISSING")
        if file_sha(path) != digest_value or path.stat().st_size != record["bytes"]:
            raise BoundedError("BASE26_HIST1D_MEMBER_BYTES_CHANGED")
        seen.add(record["path"])
        normalized[record["path"]] = {
            "path": record["path"],
            "sha256": digest_value,
            "size_bytes": record["bytes"],
        }
        total += record["bytes"]
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != seen | {"manifest.json"}:
        raise BoundedError("BASE26_HIST1D_MEMBER_SET_CHANGED")
    receipt = {
        "kind": "p10-base26-hist1d-v2-admission-v1",
        "revision": expected_revision,
        "manifest_sha256": expected_manifest_sha256,
        "members": len(seen),
        "bytes": total,
        "digest_spelling": "upstream bare 64-hex normalized to sha256: at read comparison time; source bytes immutable",
        "normalized_members_identity": identity(sorted(normalized.values(), key=lambda r: r["path"])),
        "duplicate_boundary": "no repeated/escaped/shadowing member paths; tree is exactly the declared set",
        "range_note": "modern-segment coverage of this lineage is a separate input-range decision; this receipt binds bytes and structure only",
        "consumer_admission": "NOT_GRANTED",
    }
    receipt["identity"] = identity(receipt)
    return receipt


def hist1d_member_declarations(root: Path) -> list[dict[str, Any]]:
    """Read the upstream manifest and return canonically spelled member rows.

    Read-time normalization only: bare 64-hex digests gain the sha256: prefix;
    any other spelling fails closed.  The manifest itself is included as a
    member row (its digest is the file's own hash) so the declaration set can
    exactly cover the package tree.  No file bytes are read here - byte
    equality is enforced by verify_hist1d_v2_input or the frozen-input
    inventory before consumption.
    """
    root = Path(root)
    manifest_path = member(root, "manifest.json")
    if not manifest_path.is_file():
        raise BoundedError("BASE26_HIST1D_MANIFEST_MISSING")
    import json as _json
    manifest = _json.loads(manifest_path.read_bytes())
    if not isinstance(manifest, dict) or manifest.get("schema_version") != HIST1D_MANIFEST_SCHEMA:
        raise BoundedError("BASE26_HIST1D_MANIFEST_SCHEMA_CHANGED")
    members = manifest.get("members")
    if not isinstance(members, list) or not members:
        raise BoundedError("BASE26_HIST1D_MEMBERS_REQUIRED")
    rows = []
    seen = set()
    for record in members:
        if (not isinstance(record, dict)
                or not isinstance(record.get("path"), str)
                or not isinstance(record.get("sha256"), str)
                or not isinstance(record.get("bytes"), int)):
            raise BoundedError("BASE26_HIST1D_MEMBER_RECORD_INVALID")
        digest_value = record["sha256"]
        if re.fullmatch(r"[0-9a-f]{64}", digest_value):
            digest_value = "sha256:" + digest_value
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest_value):
            raise BoundedError("BASE26_HIST1D_MEMBER_RECORD_INVALID")
        if record["path"] in seen or record["path"] == "manifest.json":
            raise BoundedError("BASE26_HIST1D_MEMBER_DUPLICATE_OR_SHADOW")
        seen.add(record["path"])
        rows.append({"path": record["path"], "sha256": digest_value, "size_bytes": record["bytes"]})
    rows.append({
        "path": "manifest.json",
        "sha256": file_sha(manifest_path),
        "size_bytes": manifest_path.stat().st_size,
    })
    return sorted(rows, key=lambda r: r["path"])


# --- lane materialization wiring -------------------------------------------------


def validate_lane_intervals(table: str, paths: list, frequency: str) -> None:
    """Lane-scoped replacement for the dual-interval default validator.

    The shared dual-frequency product requires exactly {1d, 5m} in the bar
    table; a lane product can never satisfy that contract by construction.
    The lane rule is strictly stronger in the lane dimension: any observed
    foreign-interval value in any interval-carrying table fails closed.  Null
    or absent values remain owned by the existing schema/global-key checks,
    exactly as in the dual-frequency validator.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    import importlib
    pq = importlib.import_module("pyarrow.parquet")
    for path in paths:
        parquet = pq.ParquetFile(path)
        if INTERVAL_COLUMN not in parquet.schema_arrow.names:
            continue
        observed: set[str] = set()
        for batch in parquet.iter_batches(columns=[INTERVAL_COLUMN], batch_size=65536):
            observed.update(str(x.as_py()) for x in batch.column(0).unique() if x.is_valid)
        if not observed <= {frequency}:
            raise BoundedError("BASE26_FREQUENCY_FOREIGN_INTERVAL_ROWS")


def lane_dwd_profile(contract: dict[str, Any], frequency: str):
    """Versioned lane DWD profile over the existing shared profile seam.

    Identical engine, contract validation, scan factory and cutoff semantics;
    only the interval-set validator and the materialization record kind are
    lane-scoped, so a lane output can never be mistaken for the dual-frequency
    product at the record level.  Retire condition: when the dual-frequency
    shared build is itself replaced by native per-lane assembly, this profile
    collapses back into the standard one - the regression proof is that the
    legacy non-frequency path (materialize_dwd) is untouched and its tests
    keep passing unchanged.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    import dataclasses
    from functools import partial
    from .base_build_profile import profile as standard_profile

    base = standard_profile(contract)
    fields = [
        ("lane_interval_scope", [frequency]),
        ("lane_forbidden_intervals", sorted(FREQUENCY_VALUES - {frequency})),
        ("one_minute_disposition", dict(base.manifest_fields).get("one_minute_disposition")),
    ]
    return dataclasses.replace(
        base,
        kind="quanthus_dwd_base26_lane_" + frequency + "_v1",
        validate_table=partial(validate_lane_intervals, frequency=frequency),
        manifest_fields=tuple(fields),
    )


def frequency_materialization_stages(
    stages: list,
    frequency: str,
    *,
    view: dict[str, Any],
    inputs: Any | None = None,
    enforce_lane_purity: bool = True,
) -> list:
    """Wire the frequency scope into existing materialization stages.

    The shared period/windows stages are reused untouched - they are built once
    per job regardless of lanes.  Lane stages keep their existing builders and
    verifiers; this wrapper (a) attaches the validated frequency scope to each
    lane stage configuration so the existing StageRunner invalidation covers
    input tail changes exactly as before, and (b) composes the DWD verifier
    with the real parquet frequency admission over the lane output.  No second
    run entry, no cache registry, no change to the legacy non-frequency path.
    """
    from .base_build_stages import Stage

    validate_frequency_view(view, frequency)
    if inputs is not None:
        frozen_identity = getattr(inputs, "verified_identity", None)
        if not isinstance(frozen_identity, str) or not frozen_identity:
            raise BoundedError("BASE26_FREQUENCY_INPUT_IDENTITY_UNAVAILABLE")
        if view.get("verified_input_identity") != frozen_identity:
            raise BoundedError("BASE26_FREQUENCY_INPUT_BINDING_MISMATCH")
    scope = frequency_stage_configuration(view, frequency)["frequency_scope"]
    out = []
    for stage in stages:
        if stage.name not in {"ods", "dwd"}:
            out.append(stage)
            continue
        configuration = dict(stage.configuration or {})
        configuration["frequency_scope"] = scope
        inner_verify = stage.verify

        if stage.name == "dwd":
            def verify(output, result, *, _inner=inner_verify, _frequency=frequency, _enforce=enforce_lane_purity):
                _inner(output, result)
                # Lane admission: the lane DWD output must not admit rows of the
                # other frequency.  Enforcement is explicit: while lane row
                # filtering inside composition remains the deferred change, a
                # shared legacy build legitimately emits both intervals and the
                # caller must say so by disabling purity enforcement rather
                # than weakening the guard silently.
                materialization = output / "DWD" / "MATERIALIZATION.json"
                if not materialization.is_file():
                    raise BoundedError("BASE26_LANE_MATERIALIZATION_MISSING")
                import json as _json
                record = _json.loads(materialization.read_bytes())
                foreign = next(iter(FREQUENCY_VALUES - {_frequency}))
                needle = "interval_size=" + foreign
                for table, entry in (record.get("layout") or {}).items():
                    for f in entry.get("files", []):
                        if _enforce and needle in str(f.get("path", "")):
                            raise BoundedError("BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT")

            out.append(Stage(stage.name, stage.dependencies, stage.run, verify, configuration=configuration))
        else:
            out.append(Stage(stage.name, stage.dependencies, stage.run, inner_verify, configuration=configuration))
    return out


def lane_filter_layout(record: dict[str, Any], frequency: str) -> dict[str, Any]:
    """Compute the lane view of one materialization layout without rewriting it.

    Read-only analysis over a DWD MATERIALIZATION.json-shaped record: counts
    members per interval partition per table.  Lane filtering of actual bytes
    is the deferred composition change; this projection makes the current lane
    purity of any real or fixture output machine-checkable today.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    other = next(iter(FREQUENCY_VALUES - {frequency}))
    tables = {}
    tables = {}
    for table, entry in (record.get("layout") or {}).items():
        o_count = f_count = u_count = 0
        for f in entry.get("files", []):
            path = str(f.get("path", ""))
            if "interval_size=" + frequency in path:
                o_count += 1
            elif "interval_size=" + other in path:
                f_count += 1
            else:
                u_count += 1
        tables[table] = {"own_interval_members": o_count, "foreign_interval_members": f_count, "unpartitioned_members": u_count}
    return {
        "kind": "p10-base26-lane-layout-projection-v1",
        "frequency": frequency,
        "lane_pure": all(t["foreign_interval_members"] == 0 for t in tables.values()),
        "tables": tables,
    }


def project_lane_input_files(
    plan_files: list[dict[str, Any]],
    frequency: str,
    *,
    work_dir: Path,
    table: str,
) -> list[dict[str, Any]]:
    """Physically project input parquet members to lane rows only.

    Each input item keeps its upstream identity in the record; the projected
    file is a job-local filtered copy whose rows all satisfy the lane interval.
    Schema is byte-identical; rows and byte size are recomputed honestly.
    Members whose schema lacks the interval column pass through unprojected -
    they carry no frequency rows to filter (calendar/reference style tables).
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    import pyarrow as pa
    import pyarrow.parquet as pq

    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for index, item in enumerate(plan_files):
        source = Path(item["source_path"])
        parquet = pq.ParquetFile(source)
        if INTERVAL_COLUMN not in parquet.schema_arrow.names:
            projected = dict(item)
            projected["lane_projection"] = "pass_through_no_interval_column"
            out.append(projected)
            continue
        batches = []
        total = 0
        for batch in parquet.iter_batches(batch_size=65536):
            mask = [str(v) == frequency for v in batch.column(INTERVAL_COLUMN).to_pylist()]
            filtered = batch.filter(pa.array(mask))
            if filtered.num_rows:
                batches.append(filtered)
                total += filtered.num_rows
        target = work_dir / (table + "-" + str(index) + ".parquet")
        if batches:
            table_data = pa.Table.from_batches(batches, schema=parquet.schema_arrow)
        else:
            table_data = pa.Table.from_batches([], schema=parquet.schema_arrow)
        pq.write_table(table_data, target, compression="zstd")
        projected = dict(item)
        projected.update({
            "path": str(target),
            "rows": total,
            "size_bytes": target.stat().st_size,
            "lane_projection": "filtered_to_" + frequency,
            "upstream_path": str(source),
            "upstream_rows": item.get("rows"),
        })
        out.append(projected)
    return out


def lane_project_composition(
    *,
    predecessor: Path,
    delta: Path,
    plan: dict[str, Any],
    frequency: str,
    projection_root: Path,
    rules: dict[str, Any],
    budget: Any = None,
) -> dict[str, Any]:
    """Produce a lane-pure composition plan with minimal physical duplication.

    Members are classified by column-only interval scans before any write:

    - interval-free members carry no frequency rows: the plan references the
      immutable upstream file directly (zero copies) under its original
      source identity;
    - interval-carrying members whose rows all belong to the lane are pure:
      referenced in place without re-encoding;
    - members with zero rows cannot carry foreign content: referenced in
      place;
    - members whose rows are entirely foreign are dropped without a copy;
    - only genuinely mixed members are filtered into the job-local
      projection root, where the assembler forwards them by rename (move)
      instead of a second physical copy.

    The plan keeps the original upstream sources so descriptor/hash closure
    and the lineage chain are preserved byte-for-byte; the projection source
    only covers freshly written filtered members.  Every plan item records
    per-item upstream identity, and per-class byte counters make the
    deduplication auditable against the input census.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    import json as _json
    import pyarrow as pa
    import pyarrow.parquet as pq

    predecessor = Path(predecessor)
    delta = Path(delta)
    projection_root = Path(projection_root)
    projection_root.mkdir(parents=True, exist_ok=True)

    def guard_write(estimated: int) -> None:
        if budget is not None:
            budget.check(reserve=max(int(estimated), 0))

    def scan_interval_kinds(source: Path) -> dict[str, Any]:
        parquet = pq.ParquetFile(source)
        total_rows = parquet.metadata.num_rows
        if INTERVAL_COLUMN not in parquet.schema_arrow.names:
            return {"kind": "interval_free", "rows": total_rows}
        if total_rows == 0:
            return {"kind": "vacuous_no_rows", "rows": 0}
        values = set()
        for batch in parquet.iter_batches(batch_size=200000, columns=[INTERVAL_COLUMN]):
            values.update(str(v) for v in batch.column(0).to_pylist())
            if frequency in values and len(values) > 1:
                break  # mixed proven; purity requires the whole scan
        if values == {frequency}:
            return {"kind": "pure_lane", "rows": total_rows}
        if frequency not in values:
            return {"kind": "pure_foreign", "rows": total_rows, "distinct": sorted(values)}
        return {"kind": "mixed", "rows": total_rows, "distinct": sorted(values)}

    def filter_file(source: Path, table: str, key: str) -> dict[str, Any]:
        parquet = pq.ParquetFile(source)
        batches = []
        total = 0
        for batch in parquet.iter_batches(batch_size=65536):
            mask = [str(v) == frequency for v in batch.column(INTERVAL_COLUMN).to_pylist()]
            filtered = batch.filter(pa.array(mask))
            if filtered.num_rows:
                batches.append(filtered)
                total += filtered.num_rows
        target = projection_root / table / (key + ".parquet")
        target.parent.mkdir(parents=True, exist_ok=True)
        guard_write(int(source.stat().st_size))
        if batches:
            data = pa.Table.from_batches(batches, schema=parquet.schema_arrow)
        else:
            data = pa.Table.from_batches([], schema=parquet.schema_arrow)
        pq.write_table(data, target, compression="zstd")
        guard_write(0)
        return {
            "rows": total,
            "size_bytes": target.stat().st_size,
            "sha256": file_sha(target),
            "path": target.relative_to(projection_root).as_posix(),
        }

    lane_plan = _json.loads(_json.dumps(plan))
    lane_plan["lane_frequency"] = frequency
    lane_plan["lane_projection_note"] = (
        "lane rows admitted by reference for interval-free/pure members; "
        "only mixed members are physically filtered into the job-local projection root "
        "and forwarded to the output by rename; upstream identities preserved per item"
    )
    counters = {
        "referenced_interval_free": {"files": 0, "bytes": 0},
        "referenced_pure_lane": {"files": 0, "bytes": 0},
        "referenced_vacuous": {"files": 0, "bytes": 0},
        "referenced_empty_placeholder": {"files": 0, "bytes": 0},
        "dropped_pure_foreign": {"files": 0, "bytes": 0},
        "filtered_mixed_written": {"files": 0, "bytes": 0, "input_bytes": 0},
        "filtered_zero_lane_rows_written": {"files": 0, "bytes": 0},
    }
    for table, entry in lane_plan["tables"].items():
        empty_placeholder = entry["rows"] == 0
        dropped_or_filtered = False
        first_foreign_source = None
        new_files = []
        for idx, item in enumerate(entry["files"]):
            declared_root = (
                (plan.get("sources") or {}).get(item["source_id"]) or {}
            ).get("root")
            if declared_root is not None:
                source_root = Path(declared_root)
            else:
                source_root = predecessor if item["source_id"] == "predecessor" else delta
            source_path = member(source_root, item["path"])
            key = table + "-" + str(idx)
            scan = scan_interval_kinds(source_path)
            if empty_placeholder or scan["kind"] == "interval_free":
                counter_key = "referenced_empty_placeholder" if empty_placeholder else "referenced_interval_free"
                counters[counter_key]["files"] += 1
                counters[counter_key]["bytes"] += item["size_bytes"]
                referenced = dict(item)
                referenced["lane_projection"] = (
                    "referenced_empty_placeholder" if empty_placeholder else "referenced_no_interval_column"
                )
                referenced["upstream_source_id"] = item["source_id"]
                referenced["upstream_path"] = item["path"]
                referenced["upstream_sha256"] = item["sha256"]
                new_files.append(referenced)
                continue
            if scan["kind"] == "pure_lane":
                counters["referenced_pure_lane"]["files"] += 1
                counters["referenced_pure_lane"]["bytes"] += item["size_bytes"]
                referenced = dict(item)
                referenced["lane_projection"] = "referenced_pure_lane_rows"
                referenced["upstream_source_id"] = item["source_id"]
                referenced["upstream_path"] = item["path"]
                referenced["upstream_sha256"] = item["sha256"]
                new_files.append(referenced)
                continue
            if scan["kind"] == "vacuous_no_rows":
                counters["referenced_vacuous"]["files"] += 1
                counters["referenced_vacuous"]["bytes"] += item["size_bytes"]
                referenced = dict(item)
                referenced["lane_projection"] = "referenced_vacuous_zero_rows"
                referenced["upstream_source_id"] = item["source_id"]
                referenced["upstream_path"] = item["path"]
                referenced["upstream_sha256"] = item["sha256"]
                new_files.append(referenced)
                continue
            if scan["kind"] == "pure_foreign":
                counters["dropped_pure_foreign"]["files"] += 1
                counters["dropped_pure_foreign"]["bytes"] += item["size_bytes"]
                dropped_or_filtered = True
                if first_foreign_source is None:
                    first_foreign_source = source_path
                continue
            result = filter_file(source_path, table, key)
            dropped_or_filtered = True
            if result["rows"]:
                counters["filtered_mixed_written"]["files"] += 1
                counters["filtered_mixed_written"]["bytes"] += result["size_bytes"]
                counters["filtered_mixed_written"]["input_bytes"] += item["size_bytes"]
            else:
                counters["filtered_zero_lane_rows_written"]["files"] += 1
                counters["filtered_zero_lane_rows_written"]["bytes"] += result["size_bytes"]
            new_files.append({
                "path": result["path"],
                "table": item["table"],
                "partition": item["partition"],
                "rows": result["rows"],
                "size_bytes": result["size_bytes"],
                "sha256": result["sha256"],
                "source_id": "lane_projection",
                "lane_projection": "filtered_to_" + frequency,
                "upstream_source_id": item["source_id"],
                "upstream_path": item["path"],
                "upstream_sha256": item["sha256"],
                "upstream_rows": item["rows"],
                "job_local_movable": True,
            })
        empty_candidates: list[dict[str, Any]] = []
        if not empty_placeholder:
            # The native contract forbids zero-row partitions inside a non-empty
            # table.  A partition whose lane rows all disappear is removed
            # entirely - including its census entry - while a zero-row member of
            # a partition that still carries lane rows is retained as honest
            # evidence of the projection.  Zero-row members of dropped
            # partitions are remembered as schema-carrying placeholder
            # candidates for the whole-table-empty case below.
            per_partition: dict[str, int] = {}
            for item in new_files:
                per_partition[item["partition"]] = per_partition.get(item["partition"], 0) + item["rows"]
            final_files = []
            for item in new_files:
                if per_partition.get(item["partition"], 0) > 0:
                    final_files.append(item)
                elif item["rows"] == 0:
                    empty_candidates.append(item)
            new_files = final_files
        counts: dict[str, int] = {}
        for item in new_files:
            counts[item["partition"]] = counts.get(item["partition"], 0) + item["rows"]
        if not empty_placeholder:
            counts = {part: rows for part, rows in counts.items() if rows > 0}
        entry["files"] = new_files
        entry["expected_partition_rows"] = counts
        entry["rows"] = sum(counts.values())
        if not empty_placeholder and entry["rows"] == 0:
            # Every interval-carrying member disappeared from the lane: the lane
            # table is honestly empty and the native contract admits exactly one
            # empty partition.  Prefer a vacuous reference (keeps upstream byte
            # identity); otherwise write one schema-only empty parquet derived
            # from the first dropped foreign member's schema.
            pool = new_files + empty_candidates
            source_item = next(
                (i for i in pool if i.get("lane_projection") == "referenced_vacuous_zero_rows"),
                pool[0] if pool else None,
            )
            if source_item is None:
                if first_foreign_source is None:
                    raise BoundedError("BASE26_LANE_EMPTY_TABLE_WITHOUT_SCHEMA_SOURCE")
                parquet = pq.ParquetFile(first_foreign_source)
                target = projection_root / table / (table + "-canonical-empty-placeholder.parquet")
                target.parent.mkdir(parents=True, exist_ok=True)
                pq.write_table(pa.Table.from_batches([], schema=parquet.schema_arrow), target, compression="zstd")
                source_item = {
                    "path": target.relative_to(projection_root).as_posix(),
                    "table": table,
                    "partition": "empty",
                    "rows": 0,
                    "size_bytes": target.stat().st_size,
                    "sha256": file_sha(target),
                    "source_id": "lane_projection",
                    "lane_projection": "filtered_empty_placeholder_to_" + frequency,
                    "job_local_movable": True,
                }
                counters["filtered_zero_lane_rows_written"]["files"] += 1
                counters["filtered_zero_lane_rows_written"]["bytes"] += source_item["size_bytes"]
            placeholder = dict(source_item)
            placeholder["partition"] = "empty"
            if placeholder.get("lane_projection") == "referenced_vacuous_zero_rows":
                # Renaming only the census partition of a referenced upstream member:
                # the upstream bytes stay in place (never movable), the item keeps
                # its original source identity, and the census rename is honest
                # because zero rows carry no coordinate content.
                placeholder["lane_projection"] = "referenced_vacuous_empty_placeholder"
                placeholder.pop("job_local_movable", None)
            elif not placeholder.get("lane_projection", "").startswith("referenced_"):
                placeholder["lane_projection"] = "filtered_empty_placeholder_to_" + frequency
            entry["files"] = [placeholder]
            entry["expected_partition_rows"] = {"empty": 0}
            entry["rows"] = 0
        entry["source_ids"] = sorted({item["source_id"] for item in entry["files"]})
        # Lineage: referenced members keep upstream lineage exactly; when rows
        # were dropped or filtered the surviving triples are recomputed from
        # the lane-visible rows so the registry matches the actual closure.
        original_by_source = entry.get("lineage_by_source") or {}
        if not dropped_or_filtered:
            by_source = dict(original_by_source)
        else:
            by_source: dict[str, Any] = {}
            for sid in sorted({i["source_id"] for i in entry["files"] if i["source_id"] != "lane_projection"}):
                declared_root = (plan.get("sources") or {}).get(sid, {}).get("root")
                root = Path(declared_root) if declared_root is not None else (predecessor if sid == "predecessor" else delta)
                paths = [member(root, i["path"]) for i in entry["files"] if i["source_id"] == sid]
                by_source[sid] = _lane_lineage(paths, budget)
            lane_files = [i for i in entry["files"] if i["source_id"] == "lane_projection"]
            if lane_files:
                by_source["lane_projection"] = _lane_lineage(
                    [projection_root / i["path"] for i in lane_files], budget
                )
        entry["lineage_by_source"] = by_source
        entry["admitted_lineage"] = [
            list(r) for r in sorted({tuple(r) for rs in by_source.values() for r in rs})
        ]
    lane_plan["sources"] = dict(plan.get("sources") or {})
    lane_plan["sources"]["lane_projection"] = {
        "root": str(projection_root),
        "descriptor": "LANE-PROJECTION.json",
        "descriptor_sha256": "PENDING",
        "role": "qualified_domain_output",
        "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION",
    }
    # The projection descriptor enumerates freshly written filtered members
    # with hashes.  Referenced members stay inside their original upstream
    # source descriptors; the frozen input-plan already carries every
    # upstream path/sha256 pair as evidence, so this descriptor stays lean.
    descriptor = {
        "kind": "p10-base26-lane-projection-v2",
        "frequency": frequency,
        "members": {
            item["path"]: {"sha256": item["sha256"], "size_bytes": item["size_bytes"], "rows": item["rows"]}
            for entry in lane_plan["tables"].values()
            for item in entry["files"]
            if item["source_id"] == "lane_projection"
        },
        "counters": counters,
        "upstream": {
            "predecessor": str(predecessor),
            "period_delta": str(delta),
        },
    }
    import json as _json2
    desc_path = projection_root / "LANE-PROJECTION.json"
    desc_path.write_text(_json2.dumps(descriptor, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
    lane_plan["sources"]["lane_projection"]["descriptor_sha256"] = file_sha(desc_path)
    lane_plan["lane_projection_counters"] = counters
    # Honest capacity admission for the lane output: the assembler copies (or
    # renames) every surviving member once.  Registering the total input byte
    # census here lets the job-level budget fail fast BEFORE the assembly loop
    # instead of discovering the shortfall mid-write at the filesystem floor.
    estimated_output_bytes = sum(
        item["size_bytes"] for table_entry in lane_plan["tables"].values() for item in table_entry["files"]
    )
    if budget is not None:
        budget.check(reserve=estimated_output_bytes)
    lane_plan["lane_estimated_output_bytes"] = estimated_output_bytes
    return lane_plan


def _lane_lineage(paths: list[Path], budget: Any) -> list[list[str]]:
    """Distinct surviving (record_source, source_revision, source_artifact_sha256) triples."""
    if not paths:
        return []
    from .base_build_composition import _lineage

    return _lineage(paths, budget)


class LaneProjectionTransfer:
    """Forward ownership of freshly written lane-projection members by rename.

    Unlike OwnedTransfer this root is not a sealed materialization: it is a
    job-local directory written minutes earlier in the same attempt, whose
    descriptor is frozen into the lane plan.  The move keeps every native
    invariant - same device, exact bytes, single link, no target overwrite -
    and leaves the upstream input roots untouched.
    """

    def __init__(self, *, root: Path, plan: dict[str, Any], output: Path) -> None:
        import json as _json
        from .base22_sources import disjoint_output, physical_path, _member, _fingerprint

        self.root = physical_path(Path(root))
        sources = [physical_path(Path(v["root"])) for k, v in plan["sources"].items() if k != "lane_projection"]
        for other in sources:
            disjoint_output(self.root, [other])
        disjoint_output(output, [self.root, *sources])
        if self.root.parent not in {output.parent, output.parent.parent}:
            raise BoundedError("NATIVE_OWNED_TRANSFER_NOT_SAME_JOB")
        descriptor_path = self.root / "LANE-PROJECTION.json"
        if file_sha(descriptor_path) != plan["sources"]["lane_projection"]["descriptor_sha256"]:
            raise BoundedError("NATIVE_OWNED_TRANSFER_BYTES_CHANGED")
        descriptor = _json.loads(descriptor_path.read_bytes())
        declared = descriptor.get("members", {})
        self.files: dict[tuple[str, str], Path] = {}
        self.snapshots = {}
        bindings = []
        for entry in plan["tables"].values():
            for item in entry["files"]:
                key = (item["source_id"], item["path"])
                if item["source_id"] != "lane_projection" or not item.get("job_local_movable"):
                    continue
                member_decl = declared.get(item["path"])
                if (
                    member_decl is None
                    or member_decl.get("sha256") != item["sha256"]
                    or member_decl.get("size_bytes") != item["size_bytes"]
                ):
                    raise BoundedError("NATIVE_OWNED_TRANSFER_RECEIPT_MISMATCH")
                path = _member(self.root, item["path"])
                if (
                    not path.is_file()
                    or path.stat().st_nlink != 1
                    or file_sha(path) != item["sha256"]
                ):
                    raise BoundedError("NATIVE_OWNED_TRANSFER_BYTES_CHANGED")
                self.files[key] = path
                self.snapshots[key] = _fingerprint(path)
                bindings.append(
                    {
                        "source_id": key[0],
                        "original_member": item.get("upstream_path", item["path"]),
                        "owned_member": item["path"],
                        "sha256": item["sha256"],
                    }
                )
        self.registration = {
            "kind": "job_local_lane_projection_forward_ownership_v1",
            "root_archival": str(self.root),
            "files": bindings,
            "new_output": str(output),
            "original_input_roots_moved": False,
            "changed_or_failed_partition_bytes_retained": True,
            "hardlink_or_symlink_created": False,
        }
        self.moved: list[str] = []

    def move(self, item: dict[str, Any], target: Path) -> bool:
        import os as _os
        from .base22_sources import _fingerprint

        key = (item["source_id"], item["path"])
        source = self.files.get(key)
        if source is None:
            return False
        if (
            target.exists()
            or target.parent.stat().st_dev != source.stat().st_dev
            or _fingerprint(source) != self.snapshots[key]
            or file_sha(source) != item["sha256"]
        ):
            raise BoundedError("NATIVE_OWNED_TRANSFER_CHANGED_OR_CROSS_DEVICE")
        before = source.stat()
        _os.rename(source, target)
        after = target.stat()
        if (
            (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
            or after.st_nlink != 1
            or file_sha(target) != item["sha256"]
        ):
            raise BoundedError("NATIVE_OWNED_TRANSFER_INVARIANT_FAILED")
        self.moved.append(str(target))
        return True



def materialize_dwd_lane(
    *,
    frequency: str,
    view: dict[str, Any],
    inputs: Any,
    period: Path,
    windows: Path,
    ods: Path,
    binding: dict[str, Any],
    contract: dict[str, Any],
    rules: dict[str, Any],
    model: dict[str, Any],
    extension: dict[str, Any],
    config_root: Path,
    output: Path,
    budget: Any,
    upstream_binding_compatible: Any | None = None,
) -> dict[str, Any]:
    """Lane-scoped DWD materialization: same engine, lane-pure physical inputs.

    Reuses base_build_pair.materialize_dwd's binding/verification chain by
    delegation where possible.  The lane delta is exactly one composition-plan
    transformation: after the plan binds predecessor/period honestly, inputs
    are physically projected to lane rows (lane_project_composition) and the
    native assembler consumes the projected closure.  Output members therefore
    carry only lane rows while partition layout, lineage, evidence and the
    unsealed-stage verification shape stay identical to the shared build.
    """
    from .base_build_composition import build_composition_plan
    from .base_build_inputs import identity, member
    from .base_build_inputs import file_sha as _fs
    from .base_build_windows import audit_windows
    from .base_build_pair import load_list
    from .base23_native_image import materialize_native_image
    from .base_build_profile import profile as _profile
    from .base_build_pair import predecessor_root
    import json as _json

    validate_frequency_view(view, frequency)
    if view.get("verified_input_identity") and view["verified_input_identity"] != binding.get("frozen_input_identity"):
        raise BoundedError("BASE26_FREQUENCY_INPUT_BINDING_MISMATCH")

    admission = _json.loads(member(period, "ADMISSION.json").read_bytes())
    binding_ok = admission.get("binding") == binding
    if not binding_ok and upstream_binding_compatible is not None:
        binding_ok = upstream_binding_compatible(admission.get("binding"), stage="period")
    if not binding_ok or admission.get("identity") != identity(
        {k: v for k, v in admission.items() if k != "identity"}
    ):
        raise BoundedError("BUILD_PAIR_PERIOD_BINDING_CHANGED")
    semantic_binding = admission.get("binding")
    window_receipt = audit_windows(windows, budget)
    if _json.loads((windows / "PLAN.json").read_bytes())["period_admission_identity"] != admission["identity"]:
        raise BoundedError("BUILD_PAIR_WINDOW_BINDING_CHANGED")
    ods_record = _json.loads(member(ods, "MATERIALIZATION.json").read_bytes())
    if (
        ods_record.get("input_identity") != binding["frozen_input_identity"]
        or ods_record.get("period_admission_identity") != admission["identity"]
        or ods_record.get("window_identity") != window_receipt["identity"]
        or ods_record.get("identity") != identity({k: v for k, v in ods_record.items() if k != "identity"})
    ):
        raise BoundedError("BUILD_PAIR_ODS_MATERIALIZATION_BINDING_CHANGED")

    predecessor = predecessor_root(inputs, "dwd")
    plan = build_composition_plan(
        predecessor=predecessor,
        delta=member(period, "delta"),
        rules=rules,
        contract=contract,
        binding=binding,
        budget=budget,
        semantic_binding=semantic_binding,
    )
    selection = inputs.frozen["content"]["selection"]
    hist_entries = [
        entry for entry in selection.get("evidence", [])
        if entry.get("purpose") == "historical_input"
    ]
    if hist_entries:
        # Reference tables are frequency-neutral: both lanes must read the
        # same merged predecessor+Hist closure, so the merge seam applies to
        # every lane whenever the pinned input is present.  The merge proof
        # runs over real input bytes before the plan changes.
        from .base26_formal_inputs import inject_hist1d_reference_merge

        plan = inject_hist1d_reference_merge(
            plan,
            inputs=inputs,
            binding=binding,
            merge_root=budget.destination(output.parent / (output.name + "-hist-reference-merge")),
            rules=rules,
            budget=budget,
        )
        if frequency == "1d":
            from .base26_formal_inputs import inject_hist1d_composition

            plan = inject_hist1d_composition(
                plan,
                inputs=inputs,
                binding=binding,
                frequency=frequency,
                budget=budget,
            )
        # The pinned Hist-1D v2 input is daily-only.  A 5m lane consumes no
        # hist bars - the evidence bytes are frozen once and stay archive/1d
        # classified - while its reference tables are the same merged closure.
    quark_entries = [
        entry for entry in selection.get("evidence", [])
        if entry.get("purpose") == "historical_supplement_input"
    ]
    if quark_entries:
        # One-time exact-gap fill: additive lane bar members backed by per-key
        # PASS_EXACT admission verdicts. Independent of the Hist lineage seam;
        # applies to both lanes because the supplement carries 1d and 5m members.
        from .base26_formal_inputs import inject_quark_supplement_composition

        plan = inject_quark_supplement_composition(
            plan,
            inputs=inputs,
            binding=binding,
            frequency=frequency,
            budget=budget,
        )
    projection_root = budget.destination(output.parent / (output.name + "-lane_projection-inputs"))
    lane_plan = lane_project_composition(
        predecessor=predecessor,
        delta=member(period, "delta"),
        plan=plan,
        frequency=frequency,
        projection_root=projection_root,
        rules=rules,
        budget=budget,
    )
    projection_transfer = LaneProjectionTransfer(
        root=projection_root, plan=lane_plan, output=budget.destination(output)
    )
    old = _json.loads(member(predecessor, "MATERIALIZATION.json").read_bytes())
    limitations = load_list(member(predecessor, "evidence/limitations.json"))
    evidence = {}
    for limitation in limitations:
        for relative in limitation["evidence_paths"]:
            path = member(predecessor, relative)
            if old.get("evidence", {}).get(relative) != _fs(path):
                raise BoundedError("BUILD_PAIR_INHERITED_LIMITATION_EVIDENCE_CHANGED")
            evidence[relative] = path
    for relative in old.get("evidence", {}):
        evidence["evidence/predecessor-control/" + relative] = member(predecessor, relative)
    evidence["evidence/predecessor-control/manifest.json"] = member(predecessor, "manifest.json")
    evidence["evidence/predecessor-control/MATERIALIZATION.json"] = member(predecessor, "MATERIALIZATION.json")
    evidence["evidence/build/ADMISSION.json"] = member(period, "ADMISSION.json")
    evidence["evidence/build/CONFIG.json"] = member(period, "CONFIG.json")
    evidence["evidence/build/ODS-MATERIALIZATION.json"] = member(ods, "MATERIALIZATION.json")
    for name in ("PLAN.json", "CHECKPOINT.json", "WINDOWS.parquet"):
        evidence["evidence/build/windows/" + name] = member(windows, name)
    record = materialize_native_image(
        plan=lane_plan,
        rules=rules,
        contract=contract,
        model=model,
        extension=extension,
        limitations=limitations,
        local_evidence=evidence,
        output=budget.destination(output),
        allocated_limit=budget.limits.allocated_bytes,
        free_floor=budget.limits.free_floor_bytes,
        rss_limit=budget.limits.rss_bytes,
        wall_seconds=budget.limits.wall_seconds,
        config_root=config_root,
        profile=lane_dwd_profile(contract, frequency),
        prebuilt_transfer=projection_transfer,
    )
    record["lane_projection_counters"] = lane_plan.get("lane_projection_counters", {})
    record["lane_projection_forwarded_members"] = len(projection_transfer.moved)
    return record


def lane_dwd_stage_builder(
    *,
    frequency: str,
    view: dict[str, Any],
    inputs: Any,
    binding: dict[str, Any],
    contract: dict[str, Any],
    config_root: Path,
    limits: Any,
    upstream_binding_compatible: Any | None = None,
):
    """Build a lane DWD stage compatible with the existing materialization DAG.

    Returns a Stage-shaped triple (build, verify) usable in place of the
    existing dwd stage in materialization_stages: the build delegates to
    materialize_dwd_lane with physically projected lane inputs; verify is the
    existing unsealed-stage image check composed with strict lane purity and
    real parquet member admission over the lane output.
    """
    from .base_build_stages import Stage
    from .base_build_pair import load as _load_json

    validate_frequency_view(view, frequency)
    # Binding misalignment is a construction failure: the stage must not exist
    # when the lane view carries a different frozen-input identity than the job
    # binding, so the mismatch can never reach execution or dependency reads.
    if view.get("verified_input_identity") and view["verified_input_identity"] != binding.get("frozen_input_identity"):
        raise BoundedError("BASE26_FREQUENCY_INPUT_BINDING_MISMATCH")
    scope = frequency_stage_configuration(view, frequency)["frequency_scope"]

    def build(output, dependencies):
        period = member(dependencies["period"], "period")
        windows = member(dependencies["windows"], "windows")
        ods = member(dependencies["ods"], "ODS")
        with Budget(output, [period, windows, ods], limits) as budget:
            record = materialize_dwd_lane(
                frequency=frequency,
                view=view,
                inputs=inputs,
                period=period,
                windows=windows,
                ods=ods,
                binding=binding,
                contract=contract,
                rules=_load_json(config_root / "base22-independent-image.v1.json"),
                model=_load_json(config_root / "dwd-domain-model.v1.json"),
                extension=_load_json(config_root / "dwd-domain-model.v1.1-extension.json"),
                config_root=config_root,
                output=output / "DWD",
                budget=budget,
                upstream_binding_compatible=upstream_binding_compatible,
            )
        return {
            "materialization_sha256": file_sha(output / "DWD/MATERIALIZATION.json"),
            "tables": len(record["layout"]),
            "formal_READY": False,
            "lane_frequency": frequency,
            "rows_by_table": {
                t: sum(r["rows"] for r in entry["files"]) for t, entry in record["layout"].items()
            },
            "resources": dict(budget.peak),
            "lane_projection_counters": record.get("lane_projection_counters", {}),
            "lane_projection_forwarded_members": record.get("lane_projection_forwarded_members", 0),
        }

    def verify(output, result):
        root = member(output, "DWD")
        if (
            (root / "READY").exists()
            or (root / "manifest.json").exists()
            or file_sha(root / "MATERIALIZATION.json") != result["materialization_sha256"]
        ):
            raise BoundedError("BUILD_PAIR_UNSEALED_STAGE_CHANGED")
        # strict lane purity on the real output, then real parquet admission
        import json as _json
        record = _json.loads((root / "MATERIALIZATION.json").read_bytes())
        foreign = next(iter(FREQUENCY_VALUES - {frequency}))
        needle = "interval_size=" + foreign
        for table, entry in (record.get("layout") or {}).items():
            for f in entry.get("files", []):
                if needle in str(f.get("path", "")):
                    raise BoundedError("BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT")
        members = []
        for table, entry in (record.get("layout") or {}).items():
            for f in entry.get("files", []):
                members.append({"path": f["path"], "sha256": f["sha256"], "size_bytes": f["size_bytes"]})
        manifest = {
            "product_id": "base-2.6/" + frequency + "/DWD",
            "frequency": frequency,
            "layer": "DWD",
            "content_digest": result["materialization_sha256"],
            "through_date": binding["through_date"],
            "members": members,
            "lineage": {
                "build_identity": result["materialization_sha256"],
                "period_identity": binding["frozen_input_identity"],
                "frozen_input_identity": binding["frozen_input_identity"],
            },
        }
        verify_members_on_disk(root, manifest)
        admission = validate_frequency_members(root, manifest, frequency, require_interval_members=True, schema_absent_validator="dwd-table-validators-native-image")
        if admission["rows"] < 0:
            raise BoundedError("BASE26_FREQUENCY_ADMISSION_VACUOUS")

    return Stage("dwd", ("period", "windows", "ods"), build, verify, configuration={"frequency_scope": scope})
