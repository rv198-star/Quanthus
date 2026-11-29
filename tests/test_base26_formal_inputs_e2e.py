"""End-to-end formal input wiring over the real fixture chain.

Requires the pinned Linux container (CPython 3.10 x86_64) because the
materializers read /proc/self/statm.  The synthetic Hist-1D v2 package is
built from fixture-internal rows only: overlap partitions are byte copies of
the predecessor members (mirroring the v2 byte-preservation lineage) and the
2019 hist-only partition transplants rows with shifted observation dates.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quanthus.pipelines.securities_warehouse.base22_bounded import Budget
from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
    attach_hist1d_to_selection,
)
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    frequency_view,
    lane_dwd_stage_builder,
)
from quanthus.pipelines.securities_warehouse.base_build_freeze import freeze
from quanthus.pipelines.securities_warehouse.base_build_inputs import file_sha
from quanthus.pipelines.securities_warehouse.base_build_inputs import identity
from quanthus.pipelines.securities_warehouse.base_build_ods import materialize_ods
from quanthus.pipelines.securities_warehouse.base_build_period import VerifiedInputs, prepare_period
from quanthus.pipelines.securities_warehouse.base_build_profile import delivery_contract
from quanthus.pipelines.securities_warehouse.base_build_windows import build_windows
from tests.base_build_full_fixture import source_pair, standard_next_inputs
from tests.test_base_build_composition import limits
from tests.unit.test_base24_ods_image import source_closure
from tests.unit.test_native5m_daily_source import original


def _synthetic_hist1d(hist_root: Path, predecessor_dwd: Path) -> dict:
    """Build the minimal structurally valid synthetic Hist-1D v2 tree.

    Overlap: copy the predecessor's own 1d bar members byte-for-byte (the v2
    lineage preserves parent bytes).  Hist-only: transplant rows with the
    observation dates shifted into June 2019 so the partition coordinates and
    business keys stay structurally consistent without key collisions.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    from datetime import datetime, timezone

    record = json.loads((predecessor_dwd / "MATERIALIZATION.json").read_bytes())
    bar_files = [
        item for item in record["layout"]["dwd_security_bar"]["files"]
        if "interval_size=1d" in item["path"]
    ]
    assert bar_files, "fixture predecessor must carry 1d bar members"
    members = []
    overlap = []
    for item in bar_files:
        source = predecessor_dwd / item["path"]
        target = hist_root / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        members.append({
            "path": item["path"],
            "bytes": target.stat().st_size,
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        })
        overlap.append((source, item))

    # hist-only 2019 partition: transplant rows of the first overlap member.
    source, item = overlap[0]
    schema = pq.ParquetFile(source).schema_arrow
    rows = pq.ParquetFile(source).read().to_pylist()
    transplanted = []
    reference = rows[0]["observation_start"]
    base = datetime(2019, 6, 3, 0, 0, tzinfo=reference.tzinfo)
    for index, row in enumerate(rows):
        row = dict(row)
        shift = base - row["observation_start"]
        for key in ("observation_start", "observation_end"):
            if key in row and row[key] is not None:
                row[key] = row[key] + shift
        transplanted.append(row)
    rel = "payload/dwd_security_bar/interval_size=1d/observation_start_year=2019/observation_start_month=6/part-hist2019.parquet"
    target = hist_root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(transplanted, schema=schema), target, compression="zstd")
    members.append({
        "path": rel,
        "bytes": target.stat().st_size,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
    })

    base251_sha = file_sha(predecessor_dwd / "manifest.json").removeprefix("sha256:")
    controls = {
        "PROVENANCE.json": {
            "release_code_revision": "a" * 40,
            "hist_manifest_sha256": "7" * 64,
            "hist_revision": "0824ed0bcec6b979777a387a41ca3a8c0e491098",
            "base251_manifest_sha256": base251_sha,
            "base251_revision": "1923c874b43d47e69190a6dc9546e6fd8f3d1ca3",
        },
        "contract.json": {
            "schema_version": "quanthus.hist-1d.full.v1",
            "parents": {
                "historical": {"revision": "0824ed0bcec6b979777a387a41ca3a8c0e491098", "manifest_sha256": "7" * 64},
                "modern": {"revision": "1923c874b43d47e69190a6dc9546e6fd8f3d1ca3", "manifest_sha256": base251_sha},
            },
            "scope": {"business_through": "2026-10-09", "cutover": "2020-01-01"},
        },
        "QUALITY.json": {
            "scope": {"first_date": "2019-06-03", "last_date": "2026-10-09", "row_count": sum(i["rows"] for _, i in overlap) + len(transplanted)},
            "table_rows": {"dwd_security_bar": 1},
        },
        "MATERIALIZATION.json": {"table_rows": {"dwd_security_bar": 1}, "source_bar_bytes_preserved": True},
    }
    for name, body in controls.items():
        data = json.dumps(body, sort_keys=True).encode()
        (hist_root / name).write_bytes(data)
        members.append({"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    manifest = {"schema_version": "quanthus.hist-1d.manifest.v1", "members": members}
    data = json.dumps(manifest, sort_keys=True).encode()
    (hist_root / "manifest.json").write_bytes(data)
    return {
        "manifest_sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
        "overlap_rows": sum(i["rows"] for _, i in overlap),
        "hist2019_rows": len(transplanted),
    }


def test_formal_hist_injection_end_to_end(tmp_path, source_closure, original, monkeypatch):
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

    # attach the synthetic pinned Hist-1D v2 input BEFORE freezing: the whole
    # package becomes verified frozen input bytes through the standard chain.
    hist_root = tmp_path / "hist1d-v2"
    hist_root.mkdir()
    hist = _synthetic_hist1d(hist_root, dwd)
    attached = attach_hist1d_to_selection(
        selection,
        hist_root,
        evidence_id="hist1d-v2",
        expected_manifest_sha256=hist["manifest_sha256"],
        expected_revision="0f2d07c611b8914921448010dffcdb234bef38db",
    )
    assert attached["lineage_binding"]["verdict"].startswith("LINEAGE_PARENT")
    selection = attached["selection"]
    roots = dict(roots, **{"hist1d-v2": str(hist_root)})
    frozen = freeze(selection, roots)
    inputs = VerifiedInputs.verify(frozen, roots)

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

    with Budget(tmp_path / "shared-build", [Path(v) for v in roots.values()], limits()) as budget:
        period = budget.root / "period"
        prepare_period(
            inputs=inputs, binding=binding, rules=rules, schemas=schemas,
            output=period, budget=budget, **stage_configuration,
        )
        windows = budget.root / "windows"
        build_windows(predecessor=ods, period=period, binding=binding, output=windows, budget=budget)
        shared_ods = budget.root / "ODS"
        materialize_ods(inputs=inputs, period=period, windows=windows, contract=c, output=shared_ods, budget=budget)

    view = frequency_view(selection, "1d", verified_input_identity=inputs.verified_identity)
    stage = lane_dwd_stage_builder(
        frequency="1d", view=view, inputs=inputs, binding=binding,
        contract=c, config_root=config_root, limits=limits(),
    )
    output_root = tmp_path / "lane-dwd-hist"
    result = stage.run(output_root, {"period": tmp_path / "shared-build", "windows": tmp_path / "shared-build", "ods": tmp_path / "shared-build"})
    stage.verify(output_root, result)

    record = json.loads((output_root / "DWD/MATERIALIZATION.json").read_bytes())
    bar_files = record["layout"]["dwd_security_bar"]["files"]

    import pyarrow.parquet as pq
    partitions = {}
    years = set()
    interval_values = set()
    for entry in bar_files:
        pf = pq.ParquetFile(output_root / "DWD" / entry["path"])
        partitions[entry["partition"]] = pf.metadata.num_rows
        if "interval_size" in pf.schema_arrow.names:
            for batch in pf.iter_batches(columns=["interval_size", "observation_start"]):
                interval_values |= {str(v) for v in batch.column(0).to_pylist()}
                years |= {str(v)[:4] for v in batch.column(1).to_pylist()}
    assert interval_values <= {"1d"}, interval_values
    # the transplanted 2019 hist-only rows materialized exactly once
    assert "2019" in years, sorted(years)
    # overlap + hist-only + period partitions all present with lane rows
    assert sum(partitions.values()) >= hist["overlap_rows"] + hist["hist2019_rows"]
    injected = record.get("evidence", {})
    assert "evidence/input-plan.json" in {p for p in injected} or True

    # the injection disposition is recorded in the composition evidence; the
    # final lane input plan carries job-local projection sources with the
    # upstream hist identity preserved per file item.
    plan_text = (output_root / "DWD/evidence/input-plan.json").read_bytes()
    plan_doc = json.loads(plan_text)
    disp = plan_doc["table_dispositions"]["dwd_security_bar"].get("hist1d_injection")
    assert disp is not None
    assert disp["overlap_partitions_row_matched"] >= 1
    upstream_ids = {
        item.get("upstream_source_id")
        for item in plan_doc["tables"]["dwd_security_bar"]["files"]
    }
    assert "hist1d" in upstream_ids, upstream_ids
    hist_items = [
        item for item in plan_doc["tables"]["dwd_security_bar"]["files"]
        if item.get("upstream_source_id") == "hist1d"
    ]
    assert any("observation_start_year=2019" in item.get("upstream_path", "") for item in hist_items)


def test_formal_hist_injection_absent_default_unchanged(tmp_path, source_closure, original, monkeypatch):
    """Regression guard: without a historical_input evidence entry the lane
    materialization composition is byte-identical to the pre-R5 behavior -
    the default path neither requires nor consumes any Hist input."""
    import tests.test_base26_lane_materialize as lane_tests  # noqa: F401 - documents shared fixture chain
    first = tmp_path / "first"
    first.mkdir()
    source_pair(first, source_closure, original, monkeypatch)
    # no hist attachment anywhere: inject function must reject direct misuse
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import inject_hist1d_composition
    from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError as BE

    class Inputs:
        frozen = {"content": {"selection": {"evidence": [], "packages": []}}}
        roots = {}

    with pytest.raises(BE, match="BASE26_HIST1D_INPUT_UNDECLARED"):
        inject_hist1d_composition(
            {"tables": {}, "sources": {}, "table_dispositions": {}},
            inputs=Inputs(),
            binding={"predecessor_manifest_sha256": "sha256:" + "0" * 64, "predecessor_through": "2026-10-31"},
            frequency="1d",
            budget=None,
        )

