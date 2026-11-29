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
