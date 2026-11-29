"""Synthetic-contract tests for the repaired Base 2.6 frequency slice.

Covers the independent review corrections: census is a diagnostic projection
over validated inputs (never a gate, no id-suffix inference); frequency views
bind canonical selection plus frozen input identity; RELEASE-SET assembly and
read validation share one complete validator; frequency admission reads real
parquet contents.  All fixtures are small synthetic trees - no market rows.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    assert_frequency_isolation,
    assemble_release_set,
    binding_dependencies,
    census_projection,
    frequency_stage_configuration,
    frequency_view,
    resolve_frequency,
    validate_frequency_members,
    validate_frequency_view,
    validate_release_set,
    verify_members_on_disk,
)
from quanthus.pipelines.securities_warehouse.base_build_freeze import CONTRACT_V2

SHA = "sha256:" + "0" * 64
FROZEN_ID = "sha256:" + "f" * 64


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


def _closed_config(days):
    return [
        {"evidence_id": "delivery-" + d, "day": d, "release_path": "p", "release_id": "r", "manifest_sha256": SHA}
        for d in days
    ]


def test_census_projection_is_diagnostic_and_uses_configuration_not_ids():
    sel = _selection(["2026-11-02", "2026-11-03"], ["2026-11-01"], through="2026-11-03")
    proj = census_projection(sel, _closed_config(["2026-11-01"]))
    assert proj["diagnostic_only"] is True
    assert proj["trading"] == 2 and proj["closed"] == 1
    assert proj["uncovered_or_conflicting"] == 0
    # evidence id strings never decide anything: renaming the evidence entry
    # does not change the projection because authority is the closed_days
    # configuration the prepare path derives from real inspected bodies.
    renamed = _selection(["2026-11-02", "2026-11-03"], ["2026-11-01"], through="2026-11-03")
    renamed["evidence"][0]["id"] = "evidence-random-name-no-date"
    proj2 = census_projection(renamed, _closed_config(["2026-11-01"]))
    assert proj2["closed"] == 1
    missing = census_projection(sel, [])
    assert missing["uncovered_or_conflicting"] == 1
    assert missing["days"][0]["status"] == "MISSING"


def test_frequency_view_binds_selection_and_frozen_identity():
    sel = _selection(["2026-11-02"], [], through="2026-11-02")
    v1 = frequency_view(sel, "1d", verified_input_identity=FROZEN_ID)
    validate_frequency_view(v1, "1d")
    assert v1["selection_identity"] and v1["verified_input_identity"] == FROZEN_ID
    # substitution counterexample from the independent review: any byte change
    # in the canonical selection must change the view.
    tampered = _selection(["2026-11-02"], [], through="2026-11-02")
    tampered["packages"][2]["manifest_sha256"] = "sha256:" + "1" * 64
    v2 = frequency_view(tampered, "1d", verified_input_identity=FROZEN_ID)
    assert v1["identity"] != v2["identity"]
    assert v1["selection_identity"] != v2["selection_identity"]
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_SCOPE_MISMATCH"):
        validate_frequency_view(v1, "5m")


def test_frequency_stage_configuration_reuses_runner_invalidation_path():
    sel = _selection(["2026-11-02"], [], through="2026-11-02")
    view = frequency_view(sel, "1d", verified_input_identity=FROZEN_ID)
    config = frequency_stage_configuration(view, "1d")
    assert config["frequency_scope"]["view_identity"] == view["identity"]
    assert config["frequency_scope"]["verified_input_identity"] == FROZEN_ID
    # the configuration value itself is hashable input to the existing stage key
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    assert identity(config) != identity(frequency_stage_configuration(frequency_view(sel, "5m"), "5m"))


LINEAGE = {"build_identity": "sha256:" + "b" * 64, "period_identity": "sha256:" + "p" * 64, "frozen_input_identity": FROZEN_ID}


def _product(freq, layer, through="2026-11-30", lineage=None):
    return {
        "product_id": "base-2.6/" + freq + "/" + layer,
        "frequency": freq,
        "layer": layer,
        "content_digest": SHA,
        "through_date": through,
        "members": [
            {"path": "payload/dwd_security_bar/interval_size=" + freq + "/part-000000.parquet", "sha256": SHA, "size_bytes": 10},
            {"path": "manifest.json", "sha256": SHA, "size_bytes": 5},
        ],
        "lineage": dict(lineage or LINEAGE),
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
    validate_release_set(doc)
    resolution = resolve_frequency(doc, "1d")
    assert resolution["ods"]["frequency"] == "1d"
    deps = binding_dependencies(resolution, "1d")
    assert deps["shared_companion_closure"]["required_for_frequency"] is True
    deps5 = binding_dependencies(resolve_frequency(doc, "5m"), "5m")
    assert deps5["shared_companion_closure"]["required_for_frequency"] is False
    assert deps5["common_reference_closure"]["required_for_frequency"] is True


def test_validate_rejects_missing_companion_closure_even_when_resigned():
    doc = _release()
    doc["closures"] = [c for c in doc["closures"] if c["closure_id"] == "common_reference_closure"]
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    doc["identity"] = identity({k: v for k, v in doc.items() if k != "identity"})
    with pytest.raises(BoundedError, match="BASE26_CLOSURE_SET_INCOMPLETE"):
        validate_release_set(doc)


def test_validate_rejects_duplicate_closure_even_when_resigned():
    doc = _release()
    companion = next(c for c in doc["closures"] if c["closure_id"] == "shared_companion_closure")
    doc["closures"] = [c for c in doc["closures"] if c["closure_id"] == "common_reference_closure"] + [companion, dict(companion)]
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    doc["identity"] = identity({k: v for k, v in doc.items() if k != "identity"})
    with pytest.raises(BoundedError):
        validate_release_set(doc)


def test_validate_rejects_damaged_closure_member_even_when_resigned():
    doc = _release()
    bad = [dict(c) for c in doc["closures"]]
    bad[0]["members"] = [dict(m) for m in bad[0]["members"]]
    bad[0]["members"][0]["sha256"] = "sha256:" + "9" * 64
    doc["closures"] = bad
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    doc["identity"] = identity({k: v for k, v in doc.items() if k != "identity"})
    # member sha itself is schema-valid here; damage that validation must catch
    # is a malformed declaration - use an invalid shape to pin the rejection
    bad[0]["members"][0] = {"path": "x", "sha256": "not-a-sha", "size_bytes": 1}
    doc["closures"] = bad
    doc["identity"] = identity({k: v for k, v in doc.items() if k != "identity"})
    with pytest.raises(BoundedError, match="BASE26_CLOSURE_MEMBER_SHA_INVALID"):
        validate_release_set(doc)


def test_validate_rejects_cross_frequency_lineage_mismatch():
    products = [_product(f, l) for f in ("1d", "5m") for l in ("ODS", "DWD")]
    products[1]["lineage"] = dict(LINEAGE, build_identity="sha256:" + "c" * 64)
    with pytest.raises(BoundedError, match="BASE26_PRODUCT_LINEAGE_MISMATCH"):
        assemble_release_set(products=products, closures=_closures(), release_id="x")


def test_resolution_rejects_undeclared_frequency():
    doc = _release()
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_DECLARATION_INVALID"):
        resolve_frequency(doc, "1m")


def test_frequency_isolation_path_check_is_integrity_only():
    good = _product("1d", "DWD")
    assert_frequency_isolation(good, "1d")
    bad = dict(good)
    bad["members"] = good["members"] + [
        {"path": "payload/dwd_security_bar/interval_size=5m/part-x.parquet", "sha256": SHA, "size_bytes": 1}
    ]
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT"):
        assert_frequency_isolation(bad, "1d")


def _write_parquet(path, rows):
    import pyarrow as pa
    import pyarrow.parquet as pq
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, path)


def test_validate_frequency_members_real_parquet(tmp_path):
    freq = "1d"
    member_rel = "payload/dwd_security_bar/interval_size=1d/part.parquet"
    target = tmp_path / member_rel
    _write_parquet(target, [
        {"interval_size": "1d", "security_id": "s1"},
        {"interval_size": "1d", "security_id": "s2"},
    ])
    digest = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = {
        "product_id": "base-2.6/1d/DWD", "frequency": "1d", "layer": "DWD",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": member_rel, "sha256": digest, "size_bytes": target.stat().st_size}],
        "lineage": dict(LINEAGE),
    }
    result = validate_frequency_members(tmp_path, manifest, "1d")
    assert result["members_scanned"] == 1 and result["rows"] == 2
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_SCOPE_MISMATCH"):
        validate_frequency_members(tmp_path, manifest, "5m")


def _seed_release_members(root, doc):
    import hashlib
    import json as _json
    roots = {}
    objects = [(p["product_id"], p) for p in doc["products"]] + [(c["closure_id"], c) for c in doc["closures"]]
    for object_id, manifest in objects:
        object_root = root / object_id.replace("/", "_")
        object_root.mkdir(parents=True)
        new_members = []
        for entry in manifest["members"]:
            target = object_root / entry["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"member-bytes-" + entry["path"].encode())
            new_members.append({
                "path": entry["path"],
                "sha256": "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest(),
                "size_bytes": target.stat().st_size,
            })
        manifest["members"] = new_members
        roots[object_id] = object_root
    return roots


def test_verify_release_set_members_physical_byte_admission(tmp_path):
    from quanthus.pipelines.securities_warehouse.base26_frequency import (
        verify_release_set_members,
    )
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    products = [_product(f, l) for f in ("1d", "5m") for l in ("ODS", "DWD")]
    closures = _closures()
    doc = assemble_release_set(products=products, closures=closures, release_id="base-2.6-20261130-candidate")
    # re-materialize member bytes against real files, then re-sign identity
    pre = dict(doc, products=[dict(p) for p in doc["products"]], closures=[dict(c) for c in doc["closures"]])
    pre.pop("identity", None)
    roots = _seed_release_members(tmp_path, pre)
    canonical = {
        "kind": pre["kind"], "release_id": pre["release_id"],
        "products": sorted(pre["products"], key=lambda p: p["product_id"]),
        "closures": sorted(pre["closures"], key=lambda c: c["closure_id"]),
        "compatibility": pre["compatibility"],
    }
    canonical["identity"] = identity(canonical)
    result = verify_release_set_members(canonical, roots)
    assert result["members_verified"] == sum(len(o["members"]) for o in canonical["products"]) + sum(len(c["members"]) for c in canonical["closures"])

    # schema-valid but re-signed wrong sha fails at physical admission
    damaged = dict(canonical, products=[dict(p) for p in canonical["products"]], closures=[dict(c) for c in canonical["closures"]])
    damaged.pop("identity", None)
    victim = damaged["products"][0]
    victim["members"] = [dict(m) for m in victim["members"]]
    victim["members"][0] = dict(victim["members"][0], sha256="sha256:" + "9" * 64)
    canon2 = {
        "kind": damaged["kind"], "release_id": damaged["release_id"],
        "products": sorted(damaged["products"], key=lambda p: p["product_id"]),
        "closures": sorted(damaged["closures"], key=lambda c: c["closure_id"]),
        "compatibility": damaged["compatibility"],
    }
    canon2["identity"] = identity(canon2)
    validate_release_set(canon2)  # declaration validation passes the re-signed wrong sha
    with pytest.raises(BoundedError, match="BASE26_MEMBER_BYTES_CHANGED"):
        verify_release_set_members(canon2, roots)


def test_validate_frequency_members_rejects_foreign_interval_rows(tmp_path):
    member_rel = "payload/dwd_security_bar/interval_size=1d/part.parquet"
    target = tmp_path / member_rel
    # bytes sit at a 1d partition path but one row semantically carries 5m
    _write_parquet(target, [
        {"interval_size": "1d", "security_id": "s1"},
        {"interval_size": "5m", "security_id": "s2"},
    ])
    digest = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = {
        "product_id": "base-2.6/1d/DWD", "frequency": "1d", "layer": "DWD",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": member_rel, "sha256": digest, "size_bytes": target.stat().st_size}],
        "lineage": dict(LINEAGE),
    }
    # byte verification passes - the file matches its hash; semantics must fail
    assert verify_members_on_disk(tmp_path, manifest)["members_verified"] == 1
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_FOREIGN_INTERVAL_ROWS"):
        validate_frequency_members(tmp_path, manifest, "1d")


def test_verify_members_on_disk_byte_integrity(tmp_path):
    blob = b"synthetic"
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    root = tmp_path / "product"
    (root / "a").mkdir(parents=True)
    (root / "a" / "part.parquet").write_bytes(blob)
    manifest = {
        "product_id": "base-2.6/1d/ODS", "frequency": "1d", "layer": "ODS",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": "a/part.parquet", "sha256": digest, "size_bytes": len(blob)}],
        "lineage": dict(LINEAGE),
    }
    out = verify_members_on_disk(root, manifest)
    assert out["members_verified"] == 1 and out["semantic_admission"] is False
    (root / "a" / "part.parquet").write_bytes(b"corrupted")
    with pytest.raises(BoundedError, match="BASE26_MEMBER_BYTES_CHANGED"):
        verify_members_on_disk(root, manifest)


def test_verify_members_validates_closure_schema_before_opening(tmp_path):
    closure = {
        "closure_id": "shared_companion_closure",
        "content_digest": SHA,
        "members": [{"path": "missing/part.parquet", "sha256": "not-a-sha", "size_bytes": 1}],
        "declared_dependents": [],
    }
    with pytest.raises(BoundedError, match="BASE26_CLOSURE_MEMBER_SHA_INVALID"):
        verify_members_on_disk(tmp_path, closure)


def test_binding_dependencies_fails_closed_on_malformed_resolution():
    resolution = {
        "kind": "p10-base26-frequency-resolution-v1",
        "frequency": "1d",
        "closures": [
            {
                "closure_id": "common_reference_closure",
                "content_digest": SHA,
                "members": [{"path": "a", "sha256": SHA, "size_bytes": 1}],
                "declared_dependents": [],
            }
        ],
    }
    with pytest.raises(BoundedError, match="BASE26_CLOSURE_SET_INCOMPLETE"):
        binding_dependencies(resolution, "1d")


def test_release_rejects_cross_frequency_frozen_input_mismatch():
    products = [_product(f, l) for f in ("1d", "5m") for l in ("ODS", "DWD")]
    # 5m lane built from a different frozen input closure: must be rejected
    for p in products:
        if p["frequency"] == "5m":
            p["lineage"] = dict(p["lineage"], frozen_input_identity="sha256:" + "e" * 64)
    with pytest.raises(BoundedError, match="BASE26_RELEASE_FROZEN_INPUT_MISMATCH"):
        assemble_release_set(products=products, closures=_closures(), release_id="x")


def test_frequency_members_rejects_missing_interval_column_by_default(tmp_path):
    member_rel = "payload/dwd_security_bar/part.parquet"
    target = tmp_path / member_rel
    _write_parquet(target, [{"security_id": "s1"}])
    digest = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = {
        "product_id": "base-2.6/1d/DWD", "frequency": "1d", "layer": "DWD",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": member_rel, "sha256": digest, "size_bytes": target.stat().st_size}],
        "lineage": dict(LINEAGE),
    }
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_INTERVAL_COLUMN_MISSING"):
        validate_frequency_members(tmp_path, manifest, "1d")
    # explicitly bound upstream validator admits schema-absent members with record
    out = validate_frequency_members(tmp_path, manifest, "1d", schema_absent_validator="dwd_security_bar-table-validator-v1")
    assert out["members_schema_absent"] == 1
    assert out["skipped"][0]["upstream_validator"] == "dwd_security_bar-table-validator-v1"


def test_frequency_members_rejects_vacuous_scan_when_required(tmp_path):
    member_rel = "docs/manifest-like.parquet"
    target = tmp_path / member_rel
    _write_parquet(target, [{"note": "no interval here"}])
    digest = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = {
        "product_id": "base-2.6/1d/DWD", "frequency": "1d", "layer": "DWD",
        "content_digest": SHA, "through_date": "2026-11-30",
        "members": [{"path": member_rel, "sha256": digest, "size_bytes": target.stat().st_size}],
        "lineage": dict(LINEAGE),
    }
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_INTERVAL_COLUMN_MISSING"):
        validate_frequency_members(tmp_path, manifest, "1d", require_interval_members=True)
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_ADMISSION_VACUOUS"):
        validate_frequency_members(tmp_path, manifest, "1d", require_interval_members=True, schema_absent_validator="upstream-x")


def test_lane_materialization_wiring_adds_scope_and_foreign_member_guard(tmp_path):
    from quanthus.pipelines.securities_warehouse.base26_frequency import frequency_materialization_stages
    from quanthus.pipelines.securities_warehouse.base_build_stages import Stage

    sel = _selection(["2026-11-02"], [], through="2026-11-02")
    view = frequency_view(sel, "1d", verified_input_identity=FROZEN_ID)

    def build(output, dependencies):
        dwd = output / "DWD"
        dwd.mkdir(parents=True)
        import json as _json
        (dwd / "MATERIALIZATION.json").write_text(_json.dumps({"layout": {}}))
        return {"x": 1}

    def verify(output, result):
        return None

    stages = [Stage("dwd", ("ods",), build, verify, configuration={"a": 1})]
    wired = frequency_materialization_stages(stages, "1d", view=view)
    assert wired[0].configuration["frequency_scope"]["frequency"] == "1d"
    assert wired[0].configuration["a"] == 1
    # non-lane stages are passed through untouched
    shared = Stage("windows", ("period",), build, verify)
    assert frequency_materialization_stages([shared], "1d", view=view)[0] is shared


def test_lane_verify_rejects_foreign_interval_member_in_output(tmp_path):
    import json as _json
    from quanthus.pipelines.securities_warehouse.base26_frequency import frequency_materialization_stages
    from quanthus.pipelines.securities_warehouse.base_build_stages import Stage

    sel = _selection(["2026-11-02"], [], through="2026-11-02")
    view = frequency_view(sel, "1d", verified_input_identity=FROZEN_ID)

    def build(output, dependencies):
        return {"x": 1}

    def verify(output, result):
        return None

    stages = [Stage("dwd", ("ods",), build, verify)]
    wired = frequency_materialization_stages(stages, "1d", view=view)
    out = tmp_path / "lane-out"
    dwd = out / "DWD"
    dwd.mkdir(parents=True)
    (dwd / "MATERIALIZATION.json").write_text(_json.dumps({
        "layout": {"dwd_security_bar": {"files": [{"path": "interval_size=5m/part.parquet"}]}}
    }))
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT"):
        wired[0].verify(out, {"x": 1})
    (dwd / "MATERIALIZATION.json").write_text(_json.dumps({
        "layout": {"dwd_security_bar": {"files": [{"path": "interval_size=1d/part.parquet"}]}}
    }))
    wired[0].verify(out, {"x": 1})


def test_lane_filter_layout_projection():
    from quanthus.pipelines.securities_warehouse.base26_frequency import lane_filter_layout
    record = {"layout": {
        "dwd_security_bar": {"files": [{"path": "x/interval_size=1d/p1.parquet"}, {"path": "x/interval_size=5m/p2.parquet"}]},
        "dwd_security": {"files": [{"path": "x/part.parquet"}]},
    }}
    proj = lane_filter_layout(record, "1d")
    assert proj["lane_pure"] is False
    assert proj["tables"]["dwd_security_bar"]["foreign_interval_members"] == 1
    assert proj["tables"]["dwd_security"]["unpartitioned_members"] == 1
    clean = lane_filter_layout({"layout": {"t": {"files": [{"path": "x/interval_size=1d/p.parquet"}]}}}, "1d")
    assert clean["lane_pure"] is True


def _ods_members(tmp_path):
    rows = []
    specs = [
        ("members/daily-1d/canonical/daily_ohlcv.parquet", "1d"),
        ("members/daily-1d/sources/daily_ohlcv_none.parquet", "1d"),
        ("members/intra/native5m/payload/minute/part.parquet", "5m"),
        ("members/increments/events/events.parquet", "shared_reference"),
        ("members/info_archive.db", "other_domain_companion"),
        ("evidence/frozen-inputs.json", "archive_only"),
    ]
    for rel, cls in specs:
        target = tmp_path / "archive" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"bytes-of-" + rel.encode())
        rows.append({
            "path": rel,
            "sha256": "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest(),
            "size_bytes": target.stat().st_size,
            "classification": cls,
        })
    doc = {
        "kind": "p10-base26-ods-member-classification-v1",
        "source_manifest": "sha256:" + "5" * 64,
        "entries": [
            {"path": r["path"], "sha256": r["sha256"], "size_bytes": r["size_bytes"],
             "classification": r["classification"], "evidence": "fixture", "dependency": "fixture"}
            for r in rows
        ],
    }
    return rows, doc


def test_lane_ods_selection_recovery_and_negatives(tmp_path):
    import json as _json
    import shutil
    from quanthus.pipelines.securities_warehouse.base26_frequency import (
        lane_ods_member_selection,
        ods_recovery_manifest,
        validate_ods_classification,
        verify_ods_classification_binding,
        verify_ods_recovery,
    )
    rows, doc = _ods_members(tmp_path)
    validate_ods_classification(doc)
    members = [{"path": r["path"], "sha256": r["sha256"], "size_bytes": r["size_bytes"]} for r in rows]
    binding = verify_ods_classification_binding(doc, members)
    assert binding["coverage_complete"] is True

    sel = lane_ods_member_selection(members, doc, "1d")
    assert sel["counts"] == {"physical": 2, "reference": 2, "excluded": 2}
    assert {r["path"] for r in sel["physical_members"]} == {
        "members/daily-1d/canonical/daily_ohlcv.parquet",
        "members/daily-1d/sources/daily_ohlcv_none.parquet",
    }
    assert {r["classification"] for r in sel["reference_dependencies"]} == {"shared_reference", "other_domain_companion"}

    # materialize the lane product tree by copying physical members only
    product = tmp_path / "lane-1d-ods"
    for row in sel["physical_members"]:
        target = product / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tmp_path / "archive" / row["path"], target)
    manifest = ods_recovery_manifest(sel, product_id="base-2.6/1d/ODS")
    # restore must pass with NO 5m bytes anywhere in the product tree
    result = verify_ods_recovery(product, manifest)
    assert result["physical_members_verified"] == 2
    assert result["restore_without_opposite_tree"] is True

    # wrong classification identity: a stale document bound to changed bytes fails
    stale = _json.loads(_json.dumps(doc))
    stale["entries"][0]["sha256"] = "sha256:" + "9" * 64
    with pytest.raises(BoundedError, match="BASE26_ODS_CLASSIFICATION"):
        verify_ods_classification_binding(stale, members)

    # unknown member fails closed: add an unclassified member to the closure
    members_extra = members + [{"path": "members/mystery/x.parquet", "sha256": members[0]["sha256"], "size_bytes": 4}]
    with pytest.raises(BoundedError, match="BASE26_ODS_CLASSIFICATION_UNKNOWN_MEMBER"):
        verify_ods_classification_binding(doc, members_extra)

    # tampered product byte fails restore admission
    victim = product / sel["physical_members"][0]["path"]
    victim.write_bytes(victim.read_bytes() + b"x")
    with pytest.raises(BoundedError, match="BASE26_MEMBER_BYTES_CHANGED"):
        verify_ods_recovery(product, manifest)

    # archive_only and opposite-frequency members are never physically required
    paths_physical = {r["path"] for r in manifest["restore_members"]}
    assert "evidence/frozen-inputs.json" not in paths_physical
    assert "members/intra/native5m/payload/minute/part.parquet" not in paths_physical



def test_release_set_assembly_from_real_lane_products(tmp_path):
    """R4: product manifests derive from real lane outputs; closures assemble
    from lane reference dependencies with cross-lane agreement enforced; the
    release document passes declaration validation and physical byte admission."""
    import json as _json
    import shutil
    from quanthus.pipelines.securities_warehouse.base26_frequency import (
        assemble_release_set,
        closure_manifest_from_dependencies,
        lane_ods_member_selection,
        lane_product_manifest,
        materialize_closure_tree,
        release_product_lineage,
        validate_release_set,
        verify_release_set_members,
    )
    from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
    rows, doc = _ods_members(tmp_path)
    members = [{"path": r["path"], "sha256": r["sha256"], "size_bytes": r["size_bytes"]} for r in rows]
    sel1 = lane_ods_member_selection(members, doc, "1d")
    # a symmetric 5m selection over the same closure (fixture carries one 5m member)
    sel5 = lane_ods_member_selection(members, doc, "5m")
    lineage = release_product_lineage(SHA, SHA, SHA)

    # synthesize lane product trees on disk (physical members only)
    def make_product(freq, selection):
        root = tmp_path / ("product-" + freq)
        for row in selection["physical_members"]:
            target = root / row["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tmp_path / "archive" / row["path"], target)
        return root

    root1 = make_product("1d", sel1)
    root5 = make_product("5m", sel5)
    products = []
    for freq, selection, root in (("1d", sel1, root1), ("5m", sel5, root5)):
        for layer in ("ODS", "DWD"):
            record = {"physical_members": selection["physical_members"]} if layer == "ODS" else {
                "layout": {"t": {"files": selection["physical_members"]}}
            }
            manifest = lane_product_manifest(
                record, frequency=freq, layer=layer, through_date="2026-11-30",
                lineage=lineage, member_root=root,
            )
            products.append(manifest)

    closures = []
    for closure_id, dep_class in (("common_reference_closure", "shared_reference"), ("shared_companion_closure", "other_domain_companion")):
        closures.append(closure_manifest_from_dependencies(
            closure_id=closure_id, selections=[sel1, sel5],
            declared_dependents=["base-2.6/1d/ODS", "base-2.6/5m/ODS"],
        ))
    # closure trees materialize once per release-set from authoritative sources
    closure_roots = {}
    for closure in closures:
        out = tmp_path / ("closure-" + closure["closure_id"])
        sources = {}
        for row in closure["members"]:
            sources[row["path"]] = tmp_path / "archive" / row["path"]
        materialize_closure_tree(closure=closure, member_sources=sources, output=out)
        closure_roots[closure["closure_id"]] = out

    release = assemble_release_set(products=products, closures=closures, release_id="base-2.6-fixture-r4")
    validate_release_set(release)
    roots = {}
    for p in products:
        roots[p["product_id"]] = root1 if p["frequency"] == "1d" else root5
    for closure in closures:
        roots[closure["closure_id"]] = closure_roots[closure["closure_id"]]
    result = verify_release_set_members(release, roots)
    assert result["members_verified"] >= 8

    # negative: dropping the opposite frequency product root fails admission closed
    broken = dict(roots)
    del broken["base-2.6/5m/ODS"]
    with pytest.raises(BoundedError, match="BASE26_RELEASE_PRODUCT_ROOT_MISSING"):
        verify_release_set_members(release, broken)

    # negative: forged schema-valid digest passes declaration validation but
    # fails physical admission
    forged = _json.loads(_json.dumps(release))
    forged.pop("identity", None)
    forged["closures"] = [dict(c) for c in forged["closures"]]
    forged["closures"][0] = dict(forged["closures"][0], members=[dict(m) for m in forged["closures"][0]["members"]])
    forged["closures"][0]["members"][0] = dict(forged["closures"][0]["members"][0], sha256="sha256:" + "9" * 64)
    canon = {
        "kind": forged["kind"], "release_id": forged["release_id"],
        "products": sorted(forged["products"], key=lambda p: p["product_id"]),
        "closures": sorted(forged["closures"], key=lambda c: c["closure_id"]),
        "compatibility": forged["compatibility"],
    }
    canon["identity"] = identity(canon)
    validate_release_set(canon)  # declaration layer admits the forged digest
    with pytest.raises(BoundedError, match="BASE26_MEMBER_BYTES_CHANGED"):
        verify_release_set_members(canon, roots)

    # negative: cross-lane disagreement on a shared member is a contradiction
    sel5_bad = _json.loads(_json.dumps(sel5))
    sel5_bad["reference_dependencies"] = [dict(r) for r in sel5_bad["reference_dependencies"]]
    if sel5_bad["reference_dependencies"]:
        sel5_bad["reference_dependencies"][0] = dict(sel5_bad["reference_dependencies"][0], size_bytes=sel5_bad["reference_dependencies"][0]["size_bytes"] + 1)
        with pytest.raises(BoundedError, match="BASE26_CLOSURE_MEMBER_CONFLICT_BETWEEN_LANES"):
            closure_manifest_from_dependencies(
                closure_id="common_reference_closure", selections=[sel1, sel5_bad],
                declared_dependents=["base-2.6/1d/ODS"],
            )



def test_hist1d_v2_admission_and_negatives(tmp_path):
    import json as _json
    from quanthus.pipelines.securities_warehouse.base26_frequency import verify_hist1d_v2_input

    root = tmp_path / "hist1d"
    (root / "tables").mkdir(parents=True)
    (root / "tables" / "bars.parquet").write_bytes(b"hist-bytes-1")
    (root / "meta.json").write_bytes(b"{}")
    members = []
    for rel in ("tables/bars.parquet", "meta.json"):
        p = root / rel
        members.append({"path": rel, "sha256": "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size})
    manifest = {
        "schema_version": "quanthus.hist-1d.manifest.v1",
        "status": "CANDIDATE_PENDING_ACCEPTANCE",
        "provenance": {"revision": "0f2d07c611b8914921448010dffcdb234bef38db"},
        "members": members,
    }
    (root / "manifest.json").write_text(_json.dumps(manifest, indent=1) + "\n")
    manifest_sha = "sha256:" + hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
    revision = "0f2d07c611b8914921448010dffcdb234bef38db"

    receipt = verify_hist1d_v2_input(root, expected_manifest_sha256=manifest_sha, expected_revision=revision)
    assert receipt["members"] == 2
    assert receipt["consumer_admission"] == "NOT_GRANTED"

    # wrong pinned sha fails before opening members
    with pytest.raises(BoundedError, match="BASE26_HIST1D_MANIFEST_IDENTITY_CHANGED"):
        verify_hist1d_v2_input(root, expected_manifest_sha256="sha256:" + "9" * 64, expected_revision=revision)

    # tampered member byte fails readback
    victim = root / "tables" / "bars.parquet"
    victim.write_bytes(victim.read_bytes() + b"x")
    with pytest.raises(BoundedError, match="BASE26_HIST1D_MEMBER_BYTES_CHANGED"):
        verify_hist1d_v2_input(root, expected_manifest_sha256=manifest_sha, expected_revision=revision)
    victim.write_bytes(victim.read_bytes()[:-1])

    # duplicate member path is rejected at the boundary
    dup = _json.loads(_json.dumps(manifest))
    dup["members"] = members + [dict(members[0])]
    (root / "manifest.json").write_text(_json.dumps(dup, indent=1) + "\n")
    dup_sha = "sha256:" + hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
    with pytest.raises(BoundedError, match="BASE26_HIST1D_MEMBER_DUPLICATE_OR_SHADOW"):
        verify_hist1d_v2_input(root, expected_manifest_sha256=dup_sha, expected_revision=revision)

    # extra unlisted file breaks the exact-set boundary
    (root / "manifest.json").write_text(_json.dumps(manifest, indent=1) + "\n")
    (root / "stray.bin").write_bytes(b"x")
    with pytest.raises(BoundedError, match="BASE26_HIST1D_MEMBER_SET_CHANGED"):
        verify_hist1d_v2_input(root, expected_manifest_sha256=manifest_sha, expected_revision=revision)



def test_daily_two_generation_binding(tmp_path):
    from quanthus.pipelines.securities_warehouse.base26_frequency import verify_daily_generation_binding

    parent_binding = {"business_through": "2026-10-31", "base_version": "2.5.1", "kind": "x"}
    delivery_base = dict(parent_binding)
    old_sha = "sha256:8cd966be87fce02168c54e77c23e05f491c4afb204c4cbace42a2024eee1cdef"

    # November chain on base-2.5.1 passes with the pinned old parent
    ok = verify_daily_generation_binding(
        delivery_base=delivery_base,
        parent_binding=dict(parent_binding),
        generation="base-2.5.1",
        expected_parent_manifest_sha256=old_sha,
        recorded_parent_manifest_sha256=old_sha,
    )
    assert ok["generation"] == "base-2.5.1"

    # successor generation binds the fixed 2.6 combination - same mechanism,
    # different pinned identity
    new_sha = "sha256:" + "a" * 64
    ok2 = verify_daily_generation_binding(
        delivery_base=delivery_base,
        parent_binding=dict(parent_binding),
        generation="base-2.6",
        expected_parent_manifest_sha256=new_sha,
        recorded_parent_manifest_sha256=new_sha,
    )
    assert ok2["generation"] == "base-2.6"

    # wrong generation: recorded parent is not the pinned generation parent
    with pytest.raises(BoundedError, match="BASE26_DAILY_WRONG_GENERATION_PARENT"):
        verify_daily_generation_binding(
            delivery_base=delivery_base,
            parent_binding=dict(parent_binding),
            generation="base-2.6",
            expected_parent_manifest_sha256=new_sha,
            recorded_parent_manifest_sha256=old_sha,
        )

    # missing/changed parent binding object fails first layer
    with pytest.raises(BoundedError, match="BASE26_DAILY_PARENT_BINDING_CHANGED"):
        verify_daily_generation_binding(
            delivery_base=dict(delivery_base, business_through="2026-10-30"),
            parent_binding=dict(parent_binding),
            generation="base-2.5.1",
            expected_parent_manifest_sha256=old_sha,
            recorded_parent_manifest_sha256=old_sha,
        )

    # unknown generation fails closed
    with pytest.raises(BoundedError, match="BASE26_DAILY_GENERATION_INVALID"):
        verify_daily_generation_binding(
            delivery_base=delivery_base,
            parent_binding=dict(parent_binding),
            generation="base-2.7",
            expected_parent_manifest_sha256=old_sha,
            recorded_parent_manifest_sha256=old_sha,
        )



def test_empty_companion_closure_declared_variant(tmp_path):
    from quanthus.pipelines.securities_warehouse.base26_frequency import (
        closure_manifest_from_dependencies,
        lane_ods_member_selection,
        validate_closure_manifest,
    )
    rows, doc = _ods_members(tmp_path)
    members = [{"path": r["path"], "sha256": r["sha256"], "size_bytes": r["size_bytes"]} for r in rows]
    # strip companion members from the closure so none classify as companion
    companion_free = [m for m in members if "info_archive" not in m["path"]]
    entries = [e for e in doc["entries"] if "info_archive" not in e["path"]]
    doc2 = dict(doc, entries=entries)
    sel1 = lane_ods_member_selection(companion_free, doc2, "1d")
    sel5 = lane_ods_member_selection(companion_free, doc2, "5m")
    closure = closure_manifest_from_dependencies(
        closure_id="shared_companion_closure", selections=[sel1, sel5],
        declared_dependents=["base-2.6/1d/ODS"],
    )
    assert closure["members"] == []
    assert closure["empty_declaration"] == "NO_COMPANION_CONTENT_IN_INPUT_CLOSURE"
    validate_closure_manifest(closure)
    # undeclared empty members remain invalid
    bad = {k: v for k, v in closure.items() if k != "empty_declaration"}
    with pytest.raises(BoundedError, match="BASE26_CLOSURE"):
        validate_closure_manifest(bad)
    # declared-empty on a non-empty closure is a contradiction
    contradict = dict(closure, members=[{"path": "x", "sha256": SHA, "size_bytes": 1}])
    with pytest.raises(BoundedError, match="BASE26_CLOSURE"):
        validate_closure_manifest(contradict)

