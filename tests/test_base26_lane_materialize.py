"""Pure-frequency lane materialization over the real fixture chain.

Proves M1/M2/M3 end to end inside the pinned Linux environment: shared
period/windows/ODS build once; lane DWD physically contains only lane rows;
verify composes unsealed-stage checks, strict purity, byte verification and
real parquet admission; wrong input binding fails before execution.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError, Budget
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    frequency_view,
    lane_dwd_stage_builder,
    lane_filter_layout,
)
from quanthus.pipelines.securities_warehouse.base_build_freeze import freeze
from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
from quanthus.pipelines.securities_warehouse.base_build_pair import materialize_ods
from quanthus.pipelines.securities_warehouse.base_build_period import VerifiedInputs, prepare_period
from quanthus.pipelines.securities_warehouse.base_build_profile import delivery_contract
from quanthus.pipelines.securities_warehouse.base_build_stages import Stage, StageRunner
from quanthus.pipelines.securities_warehouse.base_build_windows import build_windows
from tests.base_build_full_fixture import source_pair, standard_next_inputs
from tests.test_base_build_composition import limits
from tests.unit.test_base24_ods_image import source_closure
from tests.unit.test_native5m_daily_source import original


def _chain(tmp_path, source_closure, original, monkeypatch):
    first = tmp_path / "first"
    first.mkdir()
    ods, dwd, receipt, contract0, _ = source_pair(first, source_closure, original, monkeypatch)
    from quanthus.pipelines.securities_warehouse.base_build_publication import (
        pair_documents, prepare_markers, write_markers,
    )
    controls = tmp_path / "publication"
    controls.mkdir()
    docs = pair_documents(ods=ods, dwd=dwd, receipt=receipt, contract=contract0, revision=receipt["binding"]["code_revision"])
    prepared = prepare_markers(controls, docs, attempt="attempt-000001")
    write_markers(controls, {"ods": ods, "dwd": dwd}, prepared, attempt="attempt-000001")
    nextbase = tmp_path / "nextbase"
    nextbase.mkdir()
    selection, roots, configuration = standard_next_inputs(nextbase, ods, dwd, "a" * 40)
    frozen = freeze(selection, roots)
    inputs = VerifiedInputs.verify(frozen, roots)
    return selection, roots, configuration, inputs, ods, dwd


def _contract(config_root):
    load = lambda p: json.loads(p.read_bytes())
    return delivery_contract(
        load(config_root / "base24-delivery.v1.json"),
        version="2.6", predecessor_version="2.5", through="2026-10-13",
    )


def _binding(selection, inputs, c):
    return {
        "predecessor_manifest_sha256": next(p["manifest_sha256"] for p in selection["packages"] if p["role"] == "dwd"),
        "frozen_input_identity": inputs.verified_identity,
        "code_revision": "a" * 40,
        "policy_identity": identity(c),
        "predecessor_through": "2026-10-09",
        "through_date": "2026-10-13",
        "target_version": "2.6",
    }


def test_lane_materialize_produces_pure_1d_output(tmp_path, source_closure, original, monkeypatch):
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    stage_configuration = {k: configuration[k] for k in ("source_evidence_id", "closed_days", "calendar_reference")}

    # shared prerequisites built exactly once
    with Budget(tmp_path / "shared-build", [Path(v) for v in roots.values()], limits()) as budget:
        period = budget.root / "period"
        prepare_period(
            inputs=inputs, binding=binding, rules=rules, schemas=schemas,
            output=period, budget=budget, **stage_configuration,
        )
        windows = budget.root / "windows"
        build_windows(predecessor=base_ods, period=period, binding=binding, output=windows, budget=budget)
        shared_ods = budget.root / "ODS"
        materialize_ods(inputs=inputs, period=period, windows=windows, contract=c, output=shared_ods, budget=budget)

    view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    stage = lane_dwd_stage_builder(
        frequency="1d", view=view, inputs=inputs, binding=binding,
        contract=c, config_root=config_root, limits=limits(),
    )
    output_root = tmp_path / "lane-dwd-build"
    # Budget owns exclusive creation of the job root (exist_ok=False); the
    # caller must not pre-create it or the real collision guard is bypassed.
    # Dependency keys mirror the StageRunner contract: each value is a stage
    # output root whose inner member directory is opened with member().
    wrapper = tmp_path / "shared-build"
    result = stage.run(output_root, {"period": wrapper, "windows": wrapper, "ods": wrapper})
    stage.verify(output_root, result)

    record = json.loads((output_root / "DWD/MATERIALIZATION.json").read_bytes())
    proj = lane_filter_layout(record, "1d")
    assert proj["lane_pure"] is True, json.dumps(proj["tables"], indent=1)[:800]
    bar = proj["tables"]["dwd_security_bar"]
    assert bar["own_interval_members"] >= 1
    assert bar["foreign_interval_members"] == 0
    # predecessor fixture carried 5m rows in dwd_security_bar; the lane output must not
    shared_record_rows = sum(t["foreign_interval_members"] for t in proj["tables"].values())
    assert shared_record_rows == 0

    # real parquet admission: every scanned member row is 1d
    import pyarrow.parquet as pq
    total_rows = 0
    for entry in record["layout"]["dwd_security_bar"]["files"]:
        pf = pq.ParquetFile(output_root / "DWD" / entry["path"])
        if "interval_size" in pf.schema_arrow.names:
            for batch in pf.iter_batches(columns=["interval_size"]):
                assert {str(v) for v in batch.column(0).to_pylist()} <= {"1d"}
                total_rows += batch.num_rows
    assert total_rows >= 1


def test_lane_materialize_rejects_input_binding_mismatch(tmp_path, source_closure, original, monkeypatch):
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    # Wrong frozen-input binding must fail at construction, before any
    # execution or dependency access (M2/M3: misbinding fails pre-execution).
    view = frequency_view(selection, "1d", verified_input_identity="sha256:" + "9" * 64)
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_INPUT_BINDING_MISMATCH"):
        lane_dwd_stage_builder(
            frequency="1d", view=view, inputs=inputs, binding=binding,
            contract=c, config_root=config_root, limits=limits(),
        )


def test_lane_materialize_5m_mirror(tmp_path, source_closure, original, monkeypatch):
    """M1 regression isolation: the same lane machinery admits the 5m lane
    symmetrically - purity is not a 1d-only special case."""
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    stage_configuration = {k: configuration[k] for k in ("source_evidence_id", "closed_days", "calendar_reference")}

    with Budget(tmp_path / "shared-build", [Path(v) for v in roots.values()], limits()) as budget:
        period = budget.root / "period"
        prepare_period(
            inputs=inputs, binding=binding, rules=rules, schemas=schemas,
            output=period, budget=budget, **stage_configuration,
        )
        windows = budget.root / "windows"
        build_windows(predecessor=base_ods, period=period, binding=binding, output=windows, budget=budget)
        shared_ods = budget.root / "ODS"
        materialize_ods(inputs=inputs, period=period, windows=windows, contract=c, output=shared_ods, budget=budget)

    view = frequency_view(selection, "5m", verified_input_identity=inputs.verified_identity)
    stage = lane_dwd_stage_builder(
        frequency="5m", view=view, inputs=inputs, binding=binding,
        contract=c, config_root=config_root, limits=limits(),
    )
    wrapper = tmp_path / "shared-build"
    output_root = tmp_path / "lane-5m-build"
    result = stage.run(output_root, {"period": wrapper, "windows": wrapper, "ods": wrapper})
    stage.verify(output_root, result)

    record = json.loads((output_root / "DWD/MATERIALIZATION.json").read_bytes())
    proj = lane_filter_layout(record, "5m")
    assert proj["lane_pure"] is True
    bar = proj["tables"]["dwd_security_bar"]
    assert bar["own_interval_members"] >= 1 and bar["foreign_interval_members"] == 0

    import pyarrow.parquet as pq
    total_rows = 0
    for entry in record["layout"]["dwd_security_bar"]["files"]:
        pf = pq.ParquetFile(output_root / "DWD" / entry["path"])
        if "interval_size" in pf.schema_arrow.names:
            for batch in pf.iter_batches(columns=["interval_size"]):
                assert {str(v) for v in batch.column(0).to_pylist()} <= {"5m"}
                total_rows += batch.num_rows
    assert total_rows >= 1


def _ods_classification_for_inputs(inputs):
    """Fixture-scoped versioned classification over the real frozen closure.

    Every member of every frozen package is classified exactly once.  The
    rules are declared by path shape here only because this is a synthetic
    fixture; the production binding is the pinned O5 per-member table.  The
    mechanism under test - closure coverage, wrong-byte/unknown-member
    rejection, lane splitting, recovery - is identical either way.
    """
    entries = []
    for sid, package in sorted(inputs.frozen["content"]["packages"].items()):
        for row in package["content"]["files"]:
            rel = "members/" + sid + "/" + row["path"]
            if sid.startswith("delivery-") and ("/canonical/" in rel or "/sources/" in rel or "/projection/" in rel):
                cls = "1d"
            elif sid == "base-dwd" and row["path"].startswith("payload/") and "interval_size=5m" in row["path"]:
                cls = "5m"
            elif sid == "base-dwd" and row["path"].startswith("payload/"):
                cls = "shared_reference" if "interval_size=1d" not in row["path"] else "1d"
            elif sid == "base-ods" and row["path"].startswith("members/"):
                cls = "shared_reference"
            else:
                cls = "archive_only"
            entries.append({
                "path": rel, "sha256": row["sha256"], "size_bytes": row["size_bytes"],
                "classification": cls, "evidence": "fixture-path-shape", "dependency": "fixture",
            })
    return {
        "kind": "p10-base26-ods-member-classification-v1",
        "source_manifest": "fixture",
        "entries": entries,
    }


def test_dual_frequency_job_construction_and_lane_ods_products(tmp_path, source_closure, original, monkeypatch):
    """R3 wiring: dual-frequency scope builds both lane DWDs and both lane
    ODS products in one job, sharing one period/windows/ODS archive; restore
    passes with the opposite lane ODS tree absent."""
    from quanthus.pipelines.securities_warehouse.base_build import materialize_stage_selection
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    classification = _ods_classification_for_inputs(inputs)
    views = {
        f: frequency_view(selection, f, verified_input_identity=inputs.verified_identity)
        for f in ("1d", "5m")
    }
    scope = {"frequencies": ["1d", "5m"], "views": views, "ods_classification": classification}
    stages = materialize_stage_selection(
        inputs=inputs, binding=binding, contract=c, selection=selection,
        config_root=config_root, limits=limits(), job_root=tmp_path / "jobroot",
        frequency_scope=scope,
    )
    names = [s.name for s in stages]
    assert sorted(names) == sorted(["windows", "ods", "dwd-1d", "dwd-5m", "ods-1d", "ods-5m"])
    assert not any("frequency_scope" in (next(s for s in stages if s.name == n).configuration or {}) for n in ("windows", "ods"))

    # execute the whole job through the real StageRunner
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)
    stage_configuration = {k: configuration[k] for k in ("source_evidence_id", "closed_days", "calendar_reference")}

    def period_build(output, dependencies):
        with Budget(output, [Path(v) for v in roots.values()], limits()) as budget:
            result = prepare_period(
                inputs=inputs, binding=binding, rules=rules, schemas=schemas,
                output=output / "period", budget=budget, **stage_configuration,
            )
        return {"admission_identity": result["identity"], "security_days": result["new_windows"]}

    def period_verify(output, result):
        if not (output / "period/ADMISSION.json").is_file():
            raise BoundedError("PERIOD_MISSING")

    all_stages = [Stage("period", (), period_build, period_verify, configuration=stage_configuration)] + stages
    runner_binding = {
        "input_identity": inputs.verified_identity,
        "code_revision": "a" * 40,
        "environment_identity": "sha256:" + "e" * 64,
        "policy_identity": identity(c),
        "scope": {"predecessor_through": binding["predecessor_through"], "through_date": binding["through_date"], "target_version": "2.6"},
    }
    runner = StageRunner(root=tmp_path / "dual-job", sources=[Path(v) for v in roots.values()], binding=runner_binding, stages=all_stages, limits=limits())
    completed = runner.execute()
    assert not any(r["reused"] for r in completed.values())

    # both lane DWDs pure
    for f, foreign in (("1d", "5m"), ("5m", "1d")):
        record = json.loads((completed["dwd-" + f]["path"] / "DWD/MATERIALIZATION.json").read_bytes())
        proj = lane_filter_layout(record, f)
        assert proj["lane_pure"] is True, f

    # lane ODS products: recovery passes with the opposite product tree absent
    from quanthus.pipelines.securities_warehouse.base26_frequency import verify_ods_recovery
    for f in ("1d", "5m"):
        root = completed["ods-" + f]["path"] / "ODS"
        manifest = json.loads((root / "RECOVERY-MANIFEST.json").read_bytes())
        result = verify_ods_recovery(root, manifest)
        assert result["restore_without_opposite_tree"] is True
        assert result["physical_members_verified"] >= 1
        # no member of the opposite frequency classification is in the product tree
        product_paths = {r["path"] for r in manifest["restore_members"]}
        opposite = "5m" if f == "1d" else "1d"
        classified_opposite = {
            e["path"] for e in classification["entries"] if e["classification"] == opposite
        }
        assert not (product_paths & classified_opposite), f + " must not physically carry opposite members"

    # real member opening: a lane ODS parquet member is readable
    import pyarrow.parquet as pq
    root1d = completed["ods-1d"]["path"] / "ODS"
    manifest1d = json.loads((root1d / "RECOVERY-MANIFEST.json").read_bytes())
    parquet_members = [r for r in manifest1d["restore_members"] if r["path"].endswith(".parquet")]
    assert parquet_members, "fixture lane ODS must carry parquet members"
    pf = pq.ParquetFile(root1d / parquet_members[0]["path"])
    assert pf.metadata.num_rows >= 0


def test_lane_verify_rejects_missing_member_and_tampered_bytes(tmp_path, source_closure, original, monkeypatch):
    """M2 negatives at the real lane verifier: member existence/byte proof."""
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    stage_configuration = {k: configuration[k] for k in ("source_evidence_id", "closed_days", "calendar_reference")}

    with Budget(tmp_path / "shared-build", [Path(v) for v in roots.values()], limits()) as budget:
        period = budget.root / "period"
        prepare_period(
            inputs=inputs, binding=binding, rules=rules, schemas=schemas,
            output=period, budget=budget, **stage_configuration,
        )
        windows = budget.root / "windows"
        build_windows(predecessor=base_ods, period=period, binding=binding, output=windows, budget=budget)
        shared_ods = budget.root / "ODS"
        materialize_ods(inputs=inputs, period=period, windows=windows, contract=c, output=shared_ods, budget=budget)

    view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    stage = lane_dwd_stage_builder(
        frequency="1d", view=view, inputs=inputs, binding=binding,
        contract=c, config_root=config_root, limits=limits(),
    )
    wrapper = tmp_path / "shared-build"
    output_root = tmp_path / "lane-negative-build"
    result = stage.run(output_root, {"period": wrapper, "windows": wrapper, "ods": wrapper})

    # tampered member bytes fail real byte verification
    record = json.loads((output_root / "DWD/MATERIALIZATION.json").read_bytes())
    victim = output_root / "DWD" / record["layout"]["dwd_security_bar"]["files"][0]["path"]
    data = bytearray(victim.read_bytes())
    data[-1] ^= 0xFF
    victim.write_bytes(bytes(data))
    with pytest.raises((BoundedError, Exception), match="MEMBER_BYTES_CHANGED|NATIVE_IMAGE"):
        stage.verify(output_root, result)

    # missing member fails closed even when the descriptor is untouched
    output_root2 = tmp_path / "lane-negative-build2"
    result2 = stage.run(output_root2, {"period": wrapper, "windows": wrapper, "ods": wrapper})
    record2 = json.loads((output_root2 / "DWD/MATERIALIZATION.json").read_bytes())
    (output_root2 / "DWD" / record2["layout"]["dwd_security_bar"]["files"][0]["path"]).unlink()
    with pytest.raises((BoundedError, Exception), match="BASE26_MEMBER_MISSING"):
        stage.verify(output_root2, result2)


def test_materialize_stage_selection_lane_substitution(tmp_path, source_closure, original, monkeypatch):
    """M4: the real base_build.py materialize stage construction consumes the
    frequency scope; default construction stays the legacy dual-frequency path."""
    from quanthus.pipelines.securities_warehouse.base_build import (
        materialize_stage_selection, validate_job,
    )
    selection, roots, configuration, inputs, base_ods, base_dwd = _chain(tmp_path, source_closure, original, monkeypatch)
    config_root = Path("config/pipelines")
    c = _contract(config_root)
    binding = _binding(selection, inputs, c)
    kwargs = dict(
        inputs=inputs, binding=binding, contract=c, selection=selection,
        config_root=config_root, limits=limits(), job_root=tmp_path / "jobroot",
    )

    # default: no frequency declaration, legacy shared stage unchanged
    default = materialize_stage_selection(**kwargs)
    assert [s.name for s in default] == ["windows", "ods", "dwd"]
    assert not any("frequency_scope" in (s.configuration or {}) for s in default)

    # opt-in: only the dwd stage is replaced by the lane stage, same DAG shape
    view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    scope = {"frequency": "1d", "view": view}
    lane = materialize_stage_selection(**kwargs, frequency_scope=scope)
    assert [s.name for s in lane] == ["windows", "ods", "dwd"]
    lane_dwd = next(s for s in lane if s.name == "dwd")
    assert lane_dwd.configuration["frequency_scope"]["frequency"] == "1d"
    assert lane_dwd.configuration["frequency_scope"]["verified_input_identity"] == inputs.verified_identity
    for shared in ("windows", "ods"):
        assert "frequency_scope" not in (next(s for s in lane if s.name == shared).configuration or {})

    # a view frozen against different selection bytes or input identity fails
    # before any stage exists
    other_view = frequency_view(selection, "1d", verified_input_identity="sha256:" + "9" * 64)
    with pytest.raises(BoundedError, match="BUILD_JOB_FREQUENCY_VIEW_INPUT_MISMATCH"):
        materialize_stage_selection(**kwargs, frequency_scope={"frequency": "1d", "view": other_view})
    tampered_view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    tampered_view["selection_identity"] = "sha256:" + "0" * 64
    with pytest.raises((BoundedError, Exception)):
        materialize_stage_selection(**kwargs, frequency_scope={"frequency": "1d", "view": tampered_view})

    # end-to-end through the StageRunner exactly as the materialize action composes it
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)
    stage_configuration = {k: configuration[k] for k in ("source_evidence_id", "closed_days", "calendar_reference")}

    def period_build(output, dependencies):
        with Budget(output, [Path(v) for v in roots.values()], limits()) as budget:
            result = prepare_period(
                inputs=inputs, binding=binding, rules=rules, schemas=schemas,
                output=output / "period", budget=budget, **stage_configuration,
            )
        return {"admission_identity": result["identity"], "security_days": result["new_windows"]}

    def period_verify(output, result):
        if not (output / "period/ADMISSION.json").is_file():
            raise BoundedError("PERIOD_MISSING")

    stages = [Stage("period", (), period_build, period_verify, configuration=stage_configuration)] + lane
    runner_binding = {
        "input_identity": inputs.verified_identity,
        "code_revision": "a" * 40,
        "environment_identity": "sha256:" + "e" * 64,
        "policy_identity": identity(c),
        "scope": {"predecessor_through": binding["predecessor_through"], "through_date": binding["through_date"], "target_version": "2.6"},
    }
    runner = StageRunner(root=tmp_path / "lane-job", sources=[Path(v) for v in roots.values()], binding=runner_binding, stages=stages, limits=limits())
    completed = runner.execute()
    dwd_record = json.loads((completed["dwd"]["path"] / "DWD/MATERIALIZATION.json").read_bytes())
    proj = lane_filter_layout(dwd_record, "1d")
    assert proj["lane_pure"] is True, json.dumps(proj["tables"], indent=1)[:600]
    bar = proj["tables"]["dwd_security_bar"]
    assert bar["own_interval_members"] >= 1 and bar["foreign_interval_members"] == 0
    # shared prerequisites are built exactly once and reused by the lane stage
    assert completed["period"]["receipt"]["content"]["result"]["security_days"] >= 1
    assert not any(r["reused"] for r in completed.values())

    # job schema: the frequency key is admitted only with the exact scope shape
    job = {
        "contract": "p10-standard-base-build-job-v1",
        "builder_revision": "a" * 40,
        "selection": str(tmp_path / "s.json"),
        "frozen": str(tmp_path / "f.json"),
        "roots": str(tmp_path / "r.json"),
        "work_root": str(tmp_path / "w"),
        "environment_lock": str(tmp_path / "e.json"),
        "wheelhouse": str(tmp_path / "wh"),
        "source_evidence_id": "ev",
        "calendar_reference": {
            "evidence_id": "e", "path": "p", "parent_release": "r",
            "parent_core": "c", "parent_daily": "d", "artifact_name": "a",
        },
        "closed_days": [],
        "limits": {
            "batch_rows": 16384, "memory_bytes": 2**31, "temp_bytes": 2**31,
            "allocated_bytes": 6 * 2**30, "free_floor_bytes": 30 * 2**30,
            "rss_bytes": 4 * 2**30, "wall_seconds": 1800,
        },
    }
    validate_job(dict(job))
    validate_job(dict(job, frequency_scope=scope))
    with pytest.raises(BoundedError, match="BUILD_JOB_SCHEMA_OR_REVISION_INVALID"):
        validate_job(dict(job, frequency_scope=scope, unexpected_key=True))
    with pytest.raises((BoundedError, Exception)):
        validate_job(dict(job, frequency_scope={"frequency": "1d"}))
