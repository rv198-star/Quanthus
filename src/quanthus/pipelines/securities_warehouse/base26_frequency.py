"""Base 2.6 frequency-scoped input acceptance and release-set resolution.

Phase-B minimal slice for issue #615: the accepted phase-A conditional contract
splits the warehouse into four frequency-scoped products (1d/5m x ODS/DWD) plus
two shared closures.  This module adds no second publication or ingestion entry:
it derives frequency views from the existing input selection, enforces the
month-end completeness gate before freeze, assembles RELEASE-SET.json from
sealed product manifests, and resolves a declared frequency with fail-closed
guards.  Existing freeze/profile/StageRunner behavior is unchanged.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .base22_bounded import BoundedError
from .base_build_freeze import validate_selection
from .base_build_inputs import canonical, file_sha, identity, member

RELEASE_SET_KIND = "p10-base26-release-set-v1"
FREQUENCY_VALUES = frozenset({"1d", "5m"})
LAYER_VALUES = frozenset({"ODS", "DWD"})
CLOSURE_KINDS = frozenset({"common_reference_closure", "shared_companion_closure"})


def _sha256_literal(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise BoundedError("BASE26_" + label)
    return value


def period_days(predecessor_through: str, through_date: str) -> list[str]:
    """Every calendar day strictly after the predecessor cutoff through the target."""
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


def month_end_census(selection: dict[str, Any]) -> dict[str, Any]:
    """Validate one authoritative selected delivery for every calendar day.

    The phase-A input freeze rule requires all month calendar days to carry
    exactly one authoritative delivery before materialization.  Trading days
    enter packages as role daily; closed days enter evidence as
    daily_source_evidence.  Missing, duplicated or misfiled days fail closed.
    """
    validate_selection(selection)
    census: dict[str, dict[str, Any]] = {}
    daily_roles = {}
    for row in selection["packages"]:
        if row["role"] == "daily":
            daily_roles[row["day"]] = row["id"]
    evidence_days = {}
    for entry in selection.get("evidence", []):
        if entry["purpose"] == "daily_source_evidence":
            ident = entry["id"]
            day = ident[len("delivery-"):] if ident.startswith("delivery-") else ident[-10:]
            try:
                date.fromisoformat(day)
            except ValueError:
                raise BoundedError("BASE26_EVIDENCE_DAY_INVALID") from None
            evidence_days[day] = entry["id"]
    problems = []
    rows = []
    for day in period_days(selection["predecessor_through"], selection["through_date"]):
        deliveries = []
        if day in daily_roles:
            deliveries.append(("trading", daily_roles[day]))
        if day in evidence_days:
            deliveries.append(("closed", evidence_days[day]))
        if len(deliveries) != 1:
            problems.append({"day": day, "deliveries": len(deliveries)})
            rows.append({"day": day, "status": "MISSING" if not deliveries else "DUPLICATE"})
        else:
            rows.append({"day": day, "status": deliveries[0][0], "id": deliveries[0][1]})
    expected = selection["expected_days"]
    if sorted(daily_roles) != sorted(expected):
        problems.append({"expected_days": "PACKAGE_DAILY_SET_DIFFERS_FROM_EXPECTED"})
    if problems:
        raise BoundedError("BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE")
    return {
        "kind": "p10-base26-month-end-census-v1",
        "days": rows,
        "trading": sum(1 for r in rows if r["status"] == "trading"),
        "closed": sum(1 for r in rows if r["status"] == "closed"),
    }


def frequency_view(selection: dict[str, Any], frequency: str) -> dict[str, Any]:
    """Derive the frequency-scoped view of one validated input selection.

    Base 2.6 consumes the same daily deliveries for both lanes at input; the
    frequency scope binds which interval members a lane may materialize and is
    recorded so a lane build cannot silently consume the other frequency's
    scope.  The view is derived data over the frozen selection - it never
    rewrites package identities.
    """
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    validate_selection(selection)
    view = {
        "kind": "p10-base26-frequency-selection-view-v1",
        "frequency": frequency,
        "source_contract": selection["contract"],
        "predecessor_version": selection["predecessor_version"],
        "target_version": selection["target_version"],
        "predecessor_through": selection["predecessor_through"],
        "through_date": selection["through_date"],
        "expected_days": list(selection["expected_days"]),
        "package_count": len(selection["packages"]),
        "evidence_count": len(selection.get("evidence", [])),
        "interval_scope": [frequency],
        "forbidden_intervals": sorted(FREQUENCY_VALUES - {frequency}),
    }
    view["identity"] = identity(view)
    return view


def validate_frequency_view(view: dict[str, Any], frequency: str) -> None:
    """Fail closed when a build lane is handed the wrong frequency scope."""
    if frequency not in FREQUENCY_VALUES:
        raise BoundedError("BASE26_FREQUENCY_DECLARATION_INVALID")
    if not isinstance(view, dict) or view.get("kind") != "p10-base26-frequency-selection-view-v1":
        raise BoundedError("BASE26_FREQUENCY_VIEW_INVALID")
    if view.get("frequency") != frequency or frequency in view.get("forbidden_intervals", []):
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    if view.get("identity") != identity({k: v for k, v in view.items() if k != "identity"}):
        raise BoundedError("BASE26_FREQUENCY_VIEW_IDENTITY_CHANGED")


def validate_product_manifest(manifest: dict[str, Any]) -> None:
    keys = {"product_id", "frequency", "layer", "content_digest", "through_date", "members"}
    if not isinstance(manifest, dict) or set(manifest) != keys:
        raise BoundedError("BASE26_PRODUCT_MANIFEST_SCHEMA")
    if not re.fullmatch(r"base-2.6/(1d|5m)/(ODS|DWD)", str(manifest["product_id"])):
        raise BoundedError("BASE26_PRODUCT_ID_INVALID")
    if manifest["frequency"] not in FREQUENCY_VALUES or manifest["layer"] not in LAYER_VALUES:
        raise BoundedError("BASE26_PRODUCT_SCOPE_INVALID")
    if manifest["product_id"] != "base-2.6/" + manifest["frequency"] + "/" + manifest["layer"]:
        raise BoundedError("BASE26_PRODUCT_ID_SCOPE_INCONSISTENT")
    _sha256_literal(manifest["content_digest"], "PRODUCT_DIGEST_INVALID")
    date.fromisoformat(manifest["through_date"])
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


def assemble_release_set(
    *,
    products: list[dict[str, Any]],
    closures: list[dict[str, Any]],
    release_id: str,
) -> dict[str, Any]:
    """Assemble RELEASE-SET.json from sealed per-product and closure manifests.

    Per-product READY independence is preserved: the release set records each
    product's own identity and through_date and never manufactures a common
    cutoff.  Shared closures carry their own content digests and declared
    dependents so a reader can resolve binding requirements from this file
    alone.
    """
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", release_id):
        raise BoundedError("BASE26_RELEASE_ID_INVALID")
    if len(products) != 4 or len({(p["frequency"], p["layer"]) for p in products}) != 4:
        raise BoundedError("BASE26_RELEASE_PRODUCT_SET_INCOMPLETE")
    for product in products:
        validate_product_manifest(product)
    if sorted((p["frequency"], p["layer"]) for p in products) != sorted(
        [(f, l) for f in sorted(FREQUENCY_VALUES) for l in sorted(LAYER_VALUES)]
    ):
        raise BoundedError("BASE26_RELEASE_PRODUCT_SET_INCOMPLETE")
    closure_ids = set()
    for closure in closures:
        if (not isinstance(closure, dict)
                or set(closure) != {"closure_id", "content_digest", "members", "declared_dependents"}
                or closure["closure_id"] not in CLOSURE_KINDS):
            raise BoundedError("BASE26_CLOSURE_INVALID")
        if closure["closure_id"] in closure_ids:
            raise BoundedError("BASE26_CLOSURE_DUPLICATE")
        closure_ids.add(closure["closure_id"])
        _sha256_literal(closure["content_digest"], "CLOSURE_DIGEST_INVALID")
        if not isinstance(closure["members"], list) or not closure["members"]:
            raise BoundedError("BASE26_CLOSURE_MEMBERS_REQUIRED")
        for entry in closure["members"]:
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256", "size_bytes"}:
                raise BoundedError("BASE26_CLOSURE_MEMBER_INVALID")
            _sha256_literal(entry["sha256"], "CLOSURE_MEMBER_SHA_INVALID")
        if not isinstance(closure["declared_dependents"], list):
            raise BoundedError("BASE26_CLOSURE_DEPENDENTS_INVALID")
        for dependent in closure["declared_dependents"]:
            if not re.fullmatch(r"base-2.6/(1d|5m)/(ODS|DWD)", str(dependent)):
                raise BoundedError("BASE26_CLOSURE_DEPENDENT_INVALID")
    if closure_ids != set(CLOSURE_KINDS):
        raise BoundedError("BASE26_CLOSURE_SET_INCOMPLETE")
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
    if not isinstance(document, dict) or document.get("kind") != RELEASE_SET_KIND:
        raise BoundedError("BASE26_RELEASE_SET_INVALID")
    if document.get("identity") != identity({k: v for k, v in document.items() if k != "identity"}):
        raise BoundedError("BASE26_RELEASE_SET_IDENTITY_CHANGED")
    if len(document.get("products", [])) != 4 or len(document.get("closures", [])) != 2:
        raise BoundedError("BASE26_RELEASE_SET_INCOMPLETE")
    for product in document["products"]:
        validate_product_manifest(product)


def resolve_frequency(document: dict[str, Any], frequency: str) -> dict[str, Any]:
    """Resolve exactly one product pair plus shared closures for a consumer.

    A consumer declares its frequency (or fixed combination); missing or
    ambiguous frequency fails closed with a named reason.  The reader never
    silently substitutes the other frequency or an older base.
    """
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
    """Compute the sha256 binding a lane needs for independent-frequency reads.

    Returns the exact member digests the resolution's product pair requires
    from shared closures, partitioned by closure.  A negative test can then
    verify the read closure is complete without the other frequency's tree.
    """
    if resolution.get("kind") != "p10-base26-frequency-resolution-v1":
        raise BoundedError("BASE26_RESOLUTION_INVALID")
    if resolution.get("frequency") != frequency:
        raise BoundedError("BASE26_FREQUENCY_SCOPE_MISMATCH")
    out = {}
    for closure in resolution["closures"]:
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
    """Negative assertion: no member of the other frequency inside this product.

    Interval-partitioned members carry interval_size=<freq> in their path; the
    opposite frequency's partition must not appear anywhere in the tree.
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
    """Recompute every member byte of a product or closure manifest from disk."""
    validate = validate_product_manifest if "product_id" in manifest else None
    if validate is not None:
        validate(manifest)
    root = Path(root)
    checked = 0
    for entry in manifest["members"]:
        path = member(root, entry["path"])
        if file_sha(path) != entry["sha256"] or path.stat().st_size != entry["size_bytes"]:
            raise BoundedError("BASE26_MEMBER_BYTES_CHANGED")
        checked += 1
    return {"members_verified": checked}
