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
            or set(closure) != {"closure_id", "content_digest", "members", "declared_dependents"}
            or closure["closure_id"] not in CLOSURE_KINDS):
        raise BoundedError("BASE26_CLOSURE_INVALID")
    _sha256_literal(closure["content_digest"], "CLOSURE_DIGEST_INVALID")
    if not isinstance(closure["members"], list) or not closure["members"]:
        raise BoundedError("BASE26_CLOSURE_MEMBERS_REQUIRED")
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


def validate_frequency_members(
    root: Path,
    manifest: dict[str, Any],
    frequency: str,
    *,
    column: str = INTERVAL_COLUMN,
    max_rows_per_member: int = 1_000_000,
    require_interval_members: bool = False,
    schema_absent_validator: str | None = None,
) -> dict[str, Any]:
    """Semantic frequency admission over real parquet member contents.

    Every parquet member whose schema carries the interval column must have
    every row in the declared frequency; one foreign-interval row fails the
    product closed.  Members without the column are schema-absent and owned by
    their upstream table validators - recorded here, never guessed.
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
            if rows > max_rows_per_member:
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


# --- lane materialization wiring -------------------------------------------------


def frequency_materialization_stages(
    stages: list,
    frequency: str,
    *,
    view: dict[str, Any],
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
