"""Lane wiring proof: real chain fixtures plus frequency-scoped StageRunner.

Runs inside the pinned Linux container (CPython 3.10 x86_64) because the
materializers require /proc/self/statm.  Everything is the repository's own
synthetic fixture bytes - no market data, no production paths.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError, Budget
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    census_projection,
    frequency_materialization_stages,
    frequency_view,
    lane_filter_layout,
)
from quanthus.pipelines.securities_warehouse.base_build_freeze import freeze
from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
from quanthus.pipelines.securities_warehouse.base_build_pair import materialization_stages
from quanthus.pipelines.securities_warehouse.base_build_period import VerifiedInputs, prepare_period
from quanthus.pipelines.securities_warehouse.base_build_profile import delivery_contract
from quanthus.pipelines.securities_warehouse.base_build_stages import Stage, StageRunner
from tests.base_build_full_fixture import source_pair, standard_next_inputs
from tests.test_base_build_composition import limits
from tests.unit.test_base24_ods_image import source_closure
from tests.unit.test_native5m_daily_source import original


def test_lane_wiring_over_real_chain(tmp_path, source_closure, original, monkeypatch):
    first = tmp_path / "first"
    first.mkdir()
    ods, dwd, receipt, contract0, _ = source_pair(first, source_closure, original, monkeypatch)
    # seal the pair into published packages exactly like the reference test:
    # manifest.json/READY markers come from the publication marker step, not
    # from raw materialization output.
    from quanthus.pipelines.securities_warehouse.base_build_publication import (
        pair_documents,
        prepare_markers,
        write_markers,
    )
    controls = tmp_path / "publication"
    controls.mkdir()
    docs = pair_documents(
        ods=ods, dwd=dwd, receipt=receipt, contract=contract0,
        revision=receipt["binding"]["code_revision"],
    )
    prepared = prepare_markers(controls, docs, attempt="attempt-000001")
    write_markers(controls, {"ods": ods, "dwd": dwd}, prepared, attempt="attempt-000001")
    nextbase = tmp_path / "nextbase"
    nextbase.mkdir()
    selection, roots, configuration = standard_next_inputs(nextbase, ods, dwd, "a" * 40)
    frozen = freeze(selection, roots)
    inputs = VerifiedInputs.verify(frozen, roots)

    # census diagnostic over the versioned closed-day configuration
    proj = census_projection(selection, configuration["closed_days"])
    assert proj["diagnostic_only"] and proj["uncovered_or_conflicting"] == 0
    assert proj["trading"] == len(selection["expected_days"])

    config_root = Path("config/pipelines")
    load = lambda p: json.loads(p.read_bytes())
    rules = load(config_root / "base22-independent-image.v1.json")
    model = load(config_root / "dwd-domain-model.v1.json")
    extension = load(config_root / "dwd-domain-model.v1.1-extension.json")
    from quanthus.pipelines.securities_warehouse.base23_native_image import image_schemas
    schemas = image_schemas(model, extension)

    c = delivery_contract(
        load(config_root / "base24-delivery.v1.json"),
        version="2.6", predecessor_version="2.5", through="2026-10-13",
    )
    binding = {
        "predecessor_manifest_sha256": next(p["manifest_sha256"] for p in selection["packages"] if p["role"] == "dwd"),
        "frozen_input_identity": inputs.verified_identity,
        "code_revision": "a" * 40,
        "policy_identity": identity(c),
        "predecessor_through": "2026-10-09",
        "through_date": "2026-10-13",
        "target_version": "2.6",
    }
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

    view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    lane_stages = frequency_materialization_stages(
        materialization_stages(inputs=inputs, binding=binding, contract=c, config_root=config_root, limits=limits()),
        "1d", view=view, inputs=inputs, enforce_lane_purity=False,
    )
    strict_lane_stages = frequency_materialization_stages(
        materialization_stages(inputs=inputs, binding=binding, contract=c, config_root=config_root, limits=limits()),
        "1d", view=view, inputs=inputs, enforce_lane_purity=True,
    )
    # wiring-layer binding equality: a view frozen against another input identity
    # must fail at construction, before any stage exists (M3)
    foreign_view = frequency_view(selection, "1d", verified_input_identity="sha256:" + "9" * 64)
    with pytest.raises(BoundedError, match="BASE26_FREQUENCY_INPUT_BINDING_MISMATCH"):
        frequency_materialization_stages(
            materialization_stages(inputs=inputs, binding=binding, contract=c, config_root=config_root, limits=limits()),
            "1d", view=foreign_view, inputs=inputs,
        )
    # wiring contract: lane stages carry the frequency scope inside existing configuration
    lane_names = {"ods", "dwd"}
    for s in lane_stages:
        if s.name in lane_names:
            assert s.configuration["frequency_scope"]["frequency"] == "1d"
            assert s.configuration["frequency_scope"]["verified_input_identity"] == inputs.verified_identity
        else:
            # shared period/windows prerequisites are lane-neutral by design
            assert "frequency_scope" not in s.configuration
    stages = [Stage("period", (), period_build, period_verify, configuration=stage_configuration)] + lane_stages
    runner_binding = {
        "input_identity": inputs.verified_identity,
        "code_revision": "a" * 40,
        "environment_identity": "sha256:" + "e" * 64,
        "policy_identity": identity(c),
        "scope": {"predecessor_through": binding["predecessor_through"], "through_date": binding["through_date"], "target_version": "2.6"},
    }
    runner = StageRunner(root=tmp_path / "job", sources=[Path(v) for v in roots.values()], binding=runner_binding, stages=stages, limits=limits())
    completed = runner.execute()
    assert not any(r["reused"] for r in completed.values())
    assert completed["period"]["receipt"]["content"]["result"]["security_days"] >= 1

    # identical rerun reuses every stage, including lane-wired ones
    runner2 = StageRunner(root=tmp_path / "job", sources=[Path(v) for v in roots.values()], binding=runner_binding, stages=stages, limits=limits())
    completed2 = runner2.execute()
    assert all(r["reused"] for r in completed2.values())

    # lane layout projection on the REAL materialized output: today's shared
    # build legitimately emits both intervals - the projection measures purity
    dwd_record = json.loads((completed["dwd"]["path"] / "DWD/MATERIALIZATION.json").read_bytes())
    proj2 = lane_filter_layout(dwd_record, "1d")
    foreign = sum(t["foreign_interval_members"] for t in proj2["tables"].values())
    own = sum(t["own_interval_members"] for t in proj2["tables"].values())
    assert own >= 1
    # lane guard contract evidence: the strict lane verifier rejects foreign
    # interval members in the real shared-build output (legacy build emits both
    # intervals today), and the explicitly lenient wiring passes the same bytes.
    strict_dwd = [s for s in strict_lane_stages if s.name == "dwd"][0]
    lenient_dwd = [s for s in lane_stages if s.name == "dwd"][0]
    if foreign:
        with pytest.raises(BoundedError, match="BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT"):
            strict_dwd.verify(completed["dwd"]["path"], completed["dwd"]["receipt"]["content"]["result"])
    lenient_dwd.verify(completed["dwd"]["path"], completed["dwd"]["receipt"]["content"]["result"])
    # ...and a lane-pure layout passes
    pure_dir = tmp_path / "pure"
    (pure_dir / "DWD").mkdir(parents=True)
    pure_mat = pure_dir / "DWD/MATERIALIZATION.json"
    pure_mat.write_text(json.dumps({"layout": {"t": {"files": [{"path": "interval_size=1d/p.parquet"}]}}}))
    # verify_image inside the lane verifier compares the descriptor hash, so
    # the control carries the real file hash like an actual build result
    import hashlib as _hl
    pure_result = {"materialization_sha256": "sha256:" + _hl.sha256(pure_mat.read_bytes()).hexdigest()}
    lenient_dwd.verify(pure_dir, pure_result)

    # tail input identity change invalidates stage keys (runner-level control)
    changed = dict(runner_binding, input_identity="sha256:" + "9" * 64)
    runner3 = StageRunner(root=tmp_path / "job3", sources=[Path(v) for v in roots.values()], binding=changed, stages=stages, limits=limits())
    completed3 = runner3.execute()
    assert not any(r["reused"] for r in completed3.values()), "different input identity must rebuild"
    assert completed3["dwd"]["path"] != completed["dwd"]["path"]
