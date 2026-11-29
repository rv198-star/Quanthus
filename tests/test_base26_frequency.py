"""Synthetic-contract tests for the Base 2.6 frequency slice.

Fixtures are small synthetic trees; no market rows, no production paths.  The
negative tests pin the phase-A contract guarantees: month-end census rejection,
frequency scope mismatch, foreign-interval isolation and independent-frequency
resolution completeness.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    assert_frequency_isolation,
    assemble_release_set,
    binding_dependencies,
    frequency_view,
    month_end_census,
    resolve_frequency,
    validate_frequency_view,
    verify_members_on_disk,
)
from quanthus.pipelines.securities_warehouse.base_build_freeze import CONTRACT_V2

SHA = "sha256:" + "0" * 64


def _package(day, role="daily", sid=None):
    return {
        "id": sid or ("delivery-" + day if role == "daily" else "base-" + role),
        "role": role,
        "day": day if role == "daily" else None,
        "manifest_sha256": SHA,
    }


def _selection(days, closed, through="2026-11-30"):
    packages = [_package(None, "ods", "base-ods"), _package(None, "dwd", "base-dwd")]
    packages += [_package(d) for d in days]
    evidence = []
    for d in closed:
        evidence.append({
            "id": "delivery-" + d,
            "purpose": "daily_source_evidence",
            "parent_manifests": [SHA],
            "files": [{"path": "manifest.json", "sha256": SHA, "size_bytes": 1}],
        })
    return {
        "contract": CONTRACT_V2,
        "predecessor_version": "2.5.1",
        "target_version": "2.6",
        "predecessor_through": "2026-10-31",
        "through_date": through,
        "expected_days": sorted(days),
        "expected_days_evidence": {"package_id": "delivery-" + sorted(days)[0], "path": "projection/trading_calendar.parquet", "sha256": SHA},
        "packages": sorted(packages, key=lambda p: p["id"]),
        "evidence": sorted(evidence, key=lambda p: p["id"]),
    }


def _november_selection():
    # November 2026: no exchange holidays; weekdays trade, weekends close.
    # 21 weekday sessions + 9 weekend days = all 30 calendar days.
    from datetime import date, timedelta
    trading, closed = [], []
    day = date(2026, 11, 1)
    while day.month == 11:
        (trading if day.isoweekday() <= 5 else closed).append(day.isoformat())
        day += timedelta(days=1)
    assert len(trading) + len(closed) == 30
    return _selection(sorted(trading), sorted(closed))


def test_month_end_census_passes_on_complete_november():
    census = month_end_census(_november_selection())
    assert census["trading"] == 21 and census["closed"] == 9
    assert len(census["days"]) == 30
    assert all(r["status"] in {"trading", "closed"} for r in census["days"])


def test_month_end_census_rejects_missing_closed_day():
    sel = _november_selection()
    sel["evidence"] = [e for e in sel["evidence"] if e["id"] != "delivery-2026-11-28"]
    with pytest.raises(BoundedError, match="BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE"):
        month_end_census(sel)


def test_month_end_census_rejects_missing_trading_day():
    sel = _november_selection()
    sel["packages"] = [p for p in sel["packages"] if p["id"] != "delivery-2026-11-30"]
    sel["expected_days"] = sorted(d for d in sel["expected_days"] if d != "2026-11-30")
    with pytest.raises(BoundedError, match="BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE"):
        month_end_census(sel)


def test_month_end_census_rejects_tail_day_absent_before_freeze():
    # pre-month state: through 11-06 the 11-06 delivery has not landed yet;
    # the freeze-time census must reject before materialization can start.
    trading = [f"2026-11-{d:02d}" for d in (2, 3, 5)]
    sel = _selection(trading, ["2026-11-01"], through="2026-11-06")
    with pytest.raises(BoundedError, match="BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE"):
        month_end_census(sel)


def test_tail_day_completion_fixes_census():
    # The input-selection schema already guarantees one package per expected
    # trading day; what it cannot express is closed-day coverage.  The census
    # is the freeze-time gate for that: a schema-valid selection whose weekend
    # delivery evidence is missing must be rejected, and appending the tail
    # day's authoritative closed delivery must repair it.  2026-11-01 is a
    # Sunday inside the 11-01..11-06 window.
    trading = [f"2026-11-{d:02d}" for d in (2, 3)]
    gap = _selection(trading, [], through="2026-11-03")
    # schema remains valid: evidence may even be empty at selection level.
    month_end_census_input = gap
    with pytest.raises(BoundedError, match="BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE"):
        month_end_census(month_end_census_input)
    complete = _selection(trading, ["2026-11-01"], through="2026-11-03")
    census = month_end_census(complete)
    assert len(census["days"]) == 3
    statuses = {r["day"]: r["status"] for r in census["days"]}
    assert statuses["2026-11-01"] == "closed"
    assert statuses["2026-11-03"] == "trading"
    assert census["trading"] == 2 and census["closed"] == 1


def test_census_rejects_colliding_closed_and_trading_delivery():
    # a day cannot be both: misfiled evidence colliding with a trading session
    trading = [f"2026-11-{d:02d}" for d in (2, 3)]
    sel = _selection(trading, ["2026-11-01"], through="2026-11-03")
    sel["evidence"] = list(sel["evidence"]) + [{
        "id": "delivery-2026-11-03",
        "purpose": "daily_source_evidence",
        "parent_manifests": [SHA],
        "files": [{"path": "manifest.json", "sha256": SHA, "size_bytes": 1}],
    }]
    # layering fact: the id collision is already caught by selection schema
    # validation (evidence ids must not collide with package ids) before the
    # census runs; either way the freeze refuses the misfiled day.
    from quanthus.pipelines.securities_warehouse.base_build_inputs import BuildInputError
    with pytest.raises((BoundedError, BuildInputError)):
        month_end_census(sel)
    with pytest.raises(BuildInputError, match="BUILD_SELECTION_EVIDENCE_SCHEMA"):
        from quanthus.pipelines.securities_warehouse.base_build_freeze import validate_selection
        validate_selection(sel)


def test_frequency_view_binds_scope_and_detects_mismatch():
    sel = _november_selection()
    view = frequency_view(sel, "1d")
    assert view["frequency"] == "1d" and view["forbidden_intervals"] == ["5m"]
    validate_frequency_view(view, "1d")
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_SCOPE_MISMATCH"):
        validate_frequency_view(view, "5m")
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_DECLARATION_INVALID"):
        frequency_view(sel, "1m")


def _members(prefix, freq):
    return [
        {"path": prefix + "/interval_size=" + freq + "/part-000000.parquet", "sha256": SHA, "size_bytes": 10},
        {"path": prefix + "/manifest.json", "sha256": SHA, "size_bytes": 5},
    ]


def _product(freq, layer, through="2026-11-30"):
    return {
        "product_id": "base-2.6/" + freq + "/" + layer,
        "frequency": freq,
        "layer": layer,
        "content_digest": SHA,
        "through_date": through,
        "members": _members("payload/dwd_security_bar" if layer == "DWD" else "payload", freq),
    }


def _closures():
    return [
        {
            "closure_id": "common_reference_closure",
            "content_digest": SHA,
            "members": [{"path": "shared/dwd_trading_calendar/part.parquet", "sha256": SHA, "size_bytes": 3}],
            "declared_dependents": ["base-2.6/1d/DWD", "base-2.6/5m/DWD"],
        },
        {
            "closure_id": "shared_companion_closure",
            "content_digest": SHA,
            "members": [{"path": "shared/dwd_financial_fact/part.parquet", "sha256": SHA, "size_bytes": 4}],
            "declared_dependents": ["base-2.6/1d/DWD"],
        },
    ]


def _release():
    products = [_product(f, l) for f in ("1d", "5m") for l in ("ODS", "DWD")]
    return assemble_release_set(products=products, closures=_closures(), release_id="base-2.6-20261130-candidate")


def test_release_set_assembly_and_resolution():
    doc = _release()
    assert doc["compatibility"]["minimum_common_through_date"] == "2026-11-30"
    resolution = resolve_frequency(doc, "1d")
    assert {resolution["ods"]["layer"], resolution["dwd"]["layer"]} == {"ODS", "DWD"}
    assert resolution["ods"]["frequency"] == "1d"
    deps = binding_dependencies(resolution, "1d")
    assert deps["common_reference_closure"]["required_for_frequency"] is True
    assert deps["shared_companion_closure"]["required_for_frequency"] is True
    deps5 = binding_dependencies(resolve_frequency(doc, "5m"), "5m")
    assert deps5["shared_companion_closure"]["required_for_frequency"] is False


def test_resolution_rejects_undeclared_frequency():
    doc = _release()
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_DECLARATION_INVALID"):
        resolve_frequency(doc, "1m")
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_DECLARATION_INVALID"):
        resolve_frequency(doc, "")


def test_release_set_rejects_incomplete_product_set():
    products = [_product("1d", "ODS")]
    with pytest.raises(BoundedError, match="BASE26_RELEASE_PRODUCT_SET_INCOMPLETE"):
        assemble_release_set(products=products, closures=_closures(), release_id="x")


def test_frequency_isolation_negative_assertion():
    good = _product("1d", "DWD")
    assert_frequency_isolation(good, "1d")
    bad = dict(good)
    bad["members"] = good["members"] + [
        {"path": "payload/dwd_security_bar/interval_size=5m/part-x.parquet", "sha256": SHA, "size_bytes": 1}
    ]
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT"):
        assert_frequency_isolation(bad, "1d")


def test_member_byte_verification(tmp_path):
    blob = b"synthetic"
    import hashlib
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    root = tmp_path / "product"
    (root / "a").mkdir(parents=True)
    (root / "a" / "part.parquet").write_bytes(blob)
    manifest = {
        "product_id": "base-2.6/1d/ODS", "frequency": "1d", "layer": "ODS",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": "a/part.parquet", "sha256": digest, "size_bytes": len(blob)}],
    }
    assert verify_members_on_disk(root, manifest)["members_verified"] == 1
    (root / "a" / "part.parquet").write_bytes(b"corrupted")
    with pytest.raises(BoundedError, match="BASE26_MEMBER_BYTES_CHANGED"):
        verify_members_on_disk(root, manifest)
