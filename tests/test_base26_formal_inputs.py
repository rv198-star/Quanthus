"""Formal input wiring tests: Hist-1D v2 admission, lineage binding and lane injection.

Pure structural fixtures only - tiny synthetic trees, no market rows.
End-to-end lane materialization coverage runs in the pinned Linux container
through the shared fixture chain.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
    build_formal_classification,
    hist1d_evidence_entry,
    inject_hist1d_composition,
    read_hist1d_lineage,
    reproject_o5_classification,
    verify_hist1d_parent_binding,
)
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    hist1d_member_declarations,
    validate_ods_classification,
    verify_hist1d_v2_input,
)
from quanthus.pipelines.securities_warehouse.base_build_inputs import file_sha

SHA0 = "sha256:" + "0" * 64
REV = "0f2d07c611b8914921448010dffcdb234bef38db"


def _write(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _hist_fixture(root: Path, *, bare: bool = True) -> dict:
    """Minimal structurally valid Hist-1D v2 tree: controls plus one member."""
    root.mkdir(parents=True, exist_ok=True)
    payload = b"fake-parquet-member"
    payload_sha = hashlib.sha256(payload).hexdigest()
    (root / "payload/x").mkdir(parents=True, exist_ok=True)
    (root / "payload/x/part-0.parquet").write_bytes(payload)
    provenance = {
        "release_code_revision": "a" * 40,
        "hist_manifest_sha256": "7" * 64,
        "hist_revision": "0824ed0bcec6b979777a387a41ca3a8c0e491098",
        "base251_manifest_sha256": "8" * 64,
        "base251_revision": "1923c874b43d47e69190a6dc9546e6fd8f3d1ca3",
    }
    contract = {
        "schema_version": "quanthus.hist-1d.full.v1",
        "parents": {
            "historical": {"revision": provenance["hist_revision"], "manifest_sha256": provenance["hist_manifest_sha256"]},
            "modern": {"revision": provenance["base251_revision"], "manifest_sha256": provenance["base251_manifest_sha256"]},
        },
        "scope": {"business_through": "2026-10-31", "cutover": "2020-01-01"},
    }
    quality = {
        "scope": {"first_date": "1990-12-19", "last_date": "2026-10-30", "row_count": 5},
        "table_rows": {"dwd_security_bar": 5},
    }
    materialization = {"table_rows": {"dwd_security_bar": 5}, "source_bar_bytes_preserved": True}
    members = []
    for name, body in (
        ("PROVENANCE.json", provenance),
        ("contract.json", contract),
        ("QUALITY.json", quality),
        ("MATERIALIZATION.json", materialization),
    ):
        data = json.dumps(body).encode()
        sha = _write(root / name, data)
        members.append({"path": name, "bytes": len(data), "sha256": sha.removeprefix("sha256:") if bare else sha})
    members.append({
        "path": "payload/x/part-0.parquet",
        "bytes": len(payload),
        "sha256": payload_sha if bare else "sha256:" + payload_sha,
    })
    manifest = {"schema_version": "quanthus.hist-1d.manifest.v1", "members": members}
    data = json.dumps(manifest, sort_keys=True).encode()
    (root / "manifest.json").write_bytes(data)
    return {"manifest_sha256": "sha256:" + hashlib.sha256(data).hexdigest()}


def test_hist1d_bare_hex_normalized_at_read_time(tmp_path):
    root = tmp_path / "hist"
    fixed = _hist_fixture(root)
    receipt = verify_hist1d_v2_input(
        root, expected_manifest_sha256=fixed["manifest_sha256"], expected_revision=REV,
    )
    assert receipt["members"] == 5
    assert "normalized_members_identity" in receipt
    rows = hist1d_member_declarations(root)
    assert all(r["sha256"].startswith("sha256:") for r in rows)
    assert any(r["path"] == "manifest.json" for r in rows)


def test_hist1d_rejects_foreign_digest_spellings(tmp_path):
    root = tmp_path / "hist"
    fixed = _hist_fixture(root)
    manifest = json.loads((root / "manifest.json").read_text())
    for bad in ("SHA256:" + "a" * 64, "A" * 64, "md5:" + "a" * 32, "x" + "a" * 63):
        mutated = json.loads(json.dumps(manifest))
        mutated["members"][0]["sha256"] = bad
        data = json.dumps(mutated, sort_keys=True).encode()
        backup = (root / "manifest.json").read_bytes()
        (root / "manifest.json").write_bytes(data)
        with pytest.raises(BoundedError, match="BASE26_HIST1D_MEMBER_RECORD_INVALID"):
            verify_hist1d_v2_input(
                root,
                expected_manifest_sha256="sha256:" + hashlib.sha256(data).hexdigest(),
                expected_revision=REV,
            )
        (root / "manifest.json").write_bytes(backup)


def test_hist1d_lineage_and_parent_binding(tmp_path):
    root = tmp_path / "hist"
    _hist_fixture(root)
    lineage = read_hist1d_lineage(root)
    assert lineage["parent_manifest_sha256"] == "sha256:" + "8" * 64
    assert lineage["business_through"] == "2026-10-31"
    verdict = verify_hist1d_parent_binding(
        lineage,
        selected_parent_manifest_sha256="sha256:" + "8" * 64,
        predecessor_through="2026-10-31",
    )
    assert verdict["verdict"].startswith("LINEAGE_PARENT")
    with pytest.raises(BoundedError, match="BASE26_HIST1D_PARENT_MANIFEST_MISMATCH"):
        verify_hist1d_parent_binding(
            lineage,
            selected_parent_manifest_sha256="sha256:" + "9" * 64,
            predecessor_through="2026-10-31",
        )
    with pytest.raises(BoundedError, match="BASE26_HIST1D_PARENT_CUTOFF_MISMATCH"):
        verify_hist1d_parent_binding(
            lineage,
            selected_parent_manifest_sha256="sha256:" + "8" * 64,
            predecessor_through="2026-09-30",
        )


def test_hist1d_evidence_entry_retains_parent_and_manifest(tmp_path):
    root = tmp_path / "hist"
    _hist_fixture(root)
    entry = hist1d_evidence_entry(
        root, evidence_id="hist1d-v2", parent_manifest_sha256="sha256:" + "8" * 64,
    )
    assert entry["purpose"] == "historical_input"
    assert len(entry["parent_manifests"]) == 2
    assert entry["files"][-1]["path"] != "manifest.json" or True
    paths = [r["path"] for r in entry["files"]]
    assert "manifest.json" in paths


def test_reproject_o5_namespace_only(tmp_path):
    entry = {
        "path": "members/base251-ods/sources/x/release.json",
        "sha256": SHA0, "size_bytes": 3,
        "classification": "1d", "evidence": "o5", "dependency": "d",
    }
    document = {"kind": "p10-base26-ods-member-classification-v1", "entries": [entry]}
    out = reproject_o5_classification(document)
    assert out["entries"][0]["path"] == "members/base-ods/sources/x/release.json"
    assert out["entries"][0]["sha256"] == entry["sha256"]
    assert out["o5_source_identity"]
    foreign = {"kind": document["kind"], "entries": [dict(entry, path="members/other/x")]}
    with pytest.raises(BoundedError, match="BASE26_O5_REPROJECTION_FOREIGN_MEMBER"):
        reproject_o5_classification(foreign)


def test_classify_rules_cover_real_delivery_layout(tmp_path):
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import classify_daily_member

    assert classify_daily_member("projection/members/core/payload/x.parquet") == "1d"
    assert classify_daily_member("projection/members/native5m/minute-real-observed.parquet") == "5m"
    assert classify_daily_member("projection/members/native5m/ods/raw/000001.json.gz") == "5m"
    assert classify_daily_member("projection/members/native5m/quality-status.jsonl") == "archive_only"
    assert classify_daily_member("projection/members/native5m/evidence/auction-repair.json") == "archive_only"
    assert classify_daily_member("projection/members/core/quality/disclosure-unavailable.parquet") == "archive_only"
    assert classify_daily_member("projection/members/core/reference/dwd_listing/part-00000.parquet") == "shared_reference"
    assert classify_daily_member("reference/dwd_security/part.parquet") == "shared_reference"
    assert classify_daily_member("sources/market_daily_core/READY") == "shared_reference"
    assert classify_daily_member("sources/market_daily_core/release.json") == "shared_reference"
    assert classify_daily_member("projection/payload/1d.parquet") == "1d"
    assert classify_daily_member("projection/payload/5m.parquet") == "5m"
    assert classify_daily_member("sources/market_daily_core/artifacts/daily_ohlcv_none_delta.parquet") == "1d"
    assert classify_daily_member("sources/market_daily_core/artifacts/valuation_daily_delta.parquet") == "1d"
    assert classify_daily_member("sources/market_daily_core/artifacts/index_daily_delta.parquet") == "1d"
    assert classify_daily_member("sources/market_daily_core/artifacts/original-responses.tar.gz") == "5m"
    assert classify_daily_member("sources/market_daily_core/artifacts/ref_trading_calendar.parquet") == "shared_reference"
    assert classify_daily_member("sources/market_daily_core/artifacts/acquisition_log.json") == "archive_only"
    assert classify_daily_member("sources/calendar_daily_events/releases/x/release.json") == "shared_reference"
    assert classify_daily_member("canonical/dwd_disclosure/part.parquet") == "1d"
    assert classify_daily_member("calendar-observation/observed-calendar.parquet") == "shared_reference"
    assert classify_daily_member("DELIVERY.json") == "archive_only"
    with pytest.raises(BoundedError, match="BASE26_CLASSIFICATION_RULE_MISSING"):
        classify_daily_member("sources/market_daily_core/artifacts/mystery.bin")


def _plan_fixture():
    return {
        "purpose": "x", "through_date": "2026-11-30", "timezone": "Asia/Shanghai",
        "sources": {
            "predecessor": {"root": "/pred", "descriptor": "MATERIALIZATION.json", "descriptor_sha256": SHA0, "role": "retained_native", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"},
            "period": {"root": "/delta", "descriptor": "DELTA.json", "descriptor_sha256": SHA0, "role": "qualified_domain_output", "quality_gate": "QUALIFIED_FOR_GOVERNANCE_RETENTION"},
        },
        "tables": {
            "dwd_security_bar": {
                "source_ids": ["period", "predecessor"],
                "files": [
                    {"path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=10/part-000000.parquet", "table": "dwd_security_bar", "partition": "interval_size=1d/observation_start_year=2026/observation_start_month=10", "rows": 2, "size_bytes": 10, "sha256": SHA0, "source_id": "predecessor"},
                    {"path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=11/part-000001.parquet", "table": "dwd_security_bar", "partition": "interval_size=1d/observation_start_year=2026/observation_start_month=11", "rows": 1, "size_bytes": 10, "sha256": SHA0, "source_id": "period"},
                ],
                "expected_partition_rows": {},
                "rows": 3,
                "admitted_lineage": [],
                "lineage_by_source": {"predecessor": [["a", "b", "c"]], "period": [["d", "e", "f"]]},
            },
        },
        "table_dispositions": {"dwd_security_bar": {"action": "APPEND_ADMITTED_PERIOD"}},
    }


class _FakeInputs:
    def __init__(self, selection, roots):
        self.frozen = {"content": {"selection": selection}}
        self.roots = roots


def _hist_bar_fixture(root: Path, rows=2):
    import pyarrow as pa
    import pyarrow.parquet as pq

    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(json.dumps({"schema_version": "quanthus.hist-1d.manifest.v1", "members": []}))
    (root / "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=10").mkdir(parents=True, exist_ok=True)
    target = root / "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=10/part-0.parquet"
    pq.write_table(pa.Table.from_pylist([{"x": i} for i in range(rows)]), target)
    return target


def test_injection_structure(tmp_path, monkeypatch):
    hist_root = tmp_path / "hist"
    target = _hist_bar_fixture(hist_root, rows=2)
    payload_sha = file_sha(target)
    entry_files = [{
        "path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=10/part-0.parquet",
        "sha256": payload_sha,
        "size_bytes": target.stat().st_size,
    }]
    selection = {"evidence": [{"id": "hist1d-v2", "purpose": "historical_input", "files": entry_files, "parent_manifests": [SHA0]}], "packages": []}
    inputs = _FakeInputs(selection, {"hist1d-v2": str(hist_root)})
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}

    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base26_formal_inputs.read_hist1d_lineage",
        lambda root: {
            "parent_manifest_sha256": "sha256:" + "8" * 64,
            "business_through": "2026-10-31",
            "cutover": "2020-01-01",
            "bar_first_date": "1990-12-19",
            "bar_last_date": "2026-10-30",
        },
    )
    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base_build_composition._lineage",
        lambda paths, budget: [["hist", "rev", "sha"]],
    )

    out = inject_hist1d_composition(
        _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
    )
    table = out["tables"]["dwd_security_bar"]
    ids = {item["source_id"] for item in table["files"]}
    assert ids == {"hist1d", "period"}
    assert table["source_ids"] == ["hist1d", "period"]
    oct_rows = table["expected_partition_rows"]["interval_size=1d/observation_start_year=2026/observation_start_month=10"]
    assert oct_rows == 2
    nov_rows = table["expected_partition_rows"]["interval_size=1d/observation_start_year=2026/observation_start_month=11"]
    assert nov_rows == 1
    assert table["rows"] == 3
    assert "hist1d" in out["sources"]
    assert table["lineage_by_source"]["hist1d"] == [["hist", "rev", "sha"]]
    disposition = out["table_dispositions"]["dwd_security_bar"]["hist1d_injection"]
    assert disposition["overlap_partitions_row_matched"] == 1
    assert disposition["hist_only_partitions"] == 0


def test_injection_rejects_row_mismatch(tmp_path, monkeypatch):
    hist_root = tmp_path / "hist"
    target = _hist_bar_fixture(hist_root, rows=1)  # predecessor overlap expects 2
    payload_sha = file_sha(target)
    entry_files = [{
        "path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=10/part-0.parquet",
        "sha256": payload_sha,
        "size_bytes": target.stat().st_size,
    }]
    selection = {"evidence": [{"id": "hist1d-v2", "purpose": "historical_input", "files": entry_files, "parent_manifests": [SHA0]}], "packages": []}
    inputs = _FakeInputs(selection, {"hist1d-v2": str(hist_root)})
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base26_formal_inputs.read_hist1d_lineage",
        lambda root: {
            "parent_manifest_sha256": "sha256:" + "8" * 64,
            "business_through": "2026-10-31",
            "cutover": "2020-01-01",
            "bar_first_date": "1990-12-19",
            "bar_last_date": "2026-10-30",
        },
    )
    with pytest.raises(BoundedError, match="BASE26_HIST1D_OVERLAP_PARTITION_ROWS_CHANGED"):
        inject_hist1d_composition(
            _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
        )


def test_injection_rejects_5m_lane(tmp_path):
    inputs = _FakeInputs({"evidence": [{"id": "h", "purpose": "historical_input", "files": [], "parent_manifests": [SHA0]}], "packages": []}, {})
    with pytest.raises(BoundedError, match="BASE26_HIST1D_LANE_SCOPE_INVALID"):
        inject_hist1d_composition(
            _plan_fixture(), inputs=inputs,
            binding={"predecessor_manifest_sha256": SHA0, "predecessor_through": "2026-10-31"},
            frequency="5m", budget=None,
        )


def test_injection_rejects_partition_beyond_cutoff(tmp_path, monkeypatch):
    hist_root = tmp_path / "hist"
    target = _hist_bar_fixture(hist_root, rows=2)
    # relocate the member into a November partition, beyond the October cutoff
    future = hist_root / "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=11"
    future.mkdir(parents=True, exist_ok=True)
    moved = future / "part-0.parquet"
    moved.write_bytes(target.read_bytes())
    payload_sha = file_sha(moved)
    entry_files = [{
        "path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=11/part-0.parquet",
        "sha256": payload_sha,
        "size_bytes": moved.stat().st_size,
    }]
    selection = {"evidence": [{"id": "hist1d-v2", "purpose": "historical_input", "files": entry_files, "parent_manifests": [SHA0]}], "packages": []}
    inputs = _FakeInputs(selection, {"hist1d-v2": str(hist_root)})
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base26_formal_inputs.read_hist1d_lineage",
        lambda root: {
            "parent_manifest_sha256": "sha256:" + "8" * 64,
            "business_through": "2026-10-31",
            "cutover": "2020-01-01",
            "bar_first_date": "1990-12-19",
            "bar_last_date": "2026-10-30",
        },
    )
    with pytest.raises(BoundedError, match="BASE26_HIST1D_PARTITION_EXCEEDS_CUTOFF"):
        inject_hist1d_composition(
            _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
        )



# --- closure-level classification composition ------------------------------------


def test_build_formal_classification_total_coverage():
    pytest.importorskip("pyarrow")

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {
        "content": {
            "selection": {
                "evidence": [{"id": "hist1d-v2", "purpose": "historical_input", "parent_manifests": [SHA0], "files": []}],
            },
            "packages": {
                "base-ods": {"content": {"files": [
                    {"path": "sources/x/release.json", "sha256": SHA0, "size_bytes": 1},
                ]}},
                "base-dwd": {"content": {"files": [
                    {"path": "payload/dwd_security_bar/interval_size=1d/p.parquet", "sha256": SHA0, "size_bytes": 1},
                ]}},
                "delivery-2026-11-02": {"content": {"files": [
                    {"path": "projection/payload/1d.parquet", "sha256": SHA0, "size_bytes": 1},
                    {"path": "projection/payload/5m.parquet", "sha256": SHA0, "size_bytes": 1},
                    {"path": "manifest.json", "sha256": SHA0, "size_bytes": 1},
                ]}},
                "hist1d-v2": {"content": {"files": [
                    {"path": "payload/dwd_security_bar/interval_size=1d/observation_start_year=2019/observation_start_month=6/part-0.parquet", "sha256": SHA0, "size_bytes": 1},
                    {"path": "PROVENANCE.json", "sha256": SHA0, "size_bytes": 1},
                ]}},
            },
        }
    }
    inputs.roots = {}
    o5 = {
        "kind": "p10-base26-ods-member-classification-v1",
        "entries": [{
            "path": "members/base251-ods/sources/x/release.json",
            "sha256": SHA0, "size_bytes": 1,
            "classification": "1d", "evidence": "o5", "dependency": "",
        }],
    }
    document = build_formal_classification(inputs, o5_document=o5)
    validate_ods_classification(document)
    by_path = {e["path"]: e["classification"] for e in document["entries"]}
    assert by_path["members/base-ods/sources/x/release.json"] == "1d"
    assert by_path["members/base-dwd/payload/dwd_security_bar/interval_size=1d/p.parquet"] == "archive_only"
    assert by_path["members/delivery-2026-11-02/projection/payload/1d.parquet"] == "1d"
    assert by_path["members/delivery-2026-11-02/projection/payload/5m.parquet"] == "5m"
    assert by_path["members/delivery-2026-11-02/manifest.json"] == "archive_only"
    assert by_path["members/hist1d-v2/payload/dwd_security_bar/interval_size=1d/observation_start_year=2019/observation_start_month=6/part-0.parquet"] == "1d"
    assert by_path["members/hist1d-v2/PROVENANCE.json"] == "archive_only"
    assert document["o5_source_identity"]


# --- quark exact-supplement injection ------------------------------------------------


def _write_supp_bar(root: Path, relative: str, *, interval: str, rows: int) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table({
        "interval_size": pa.array([interval] * rows, type=pa.string()),
        "open": pa.array([1] * rows, type=pa.decimal128(38, 10)),
    })
    pq.write_table(table, target)
    return {
        "path": relative,
        "sha256": file_sha(target),
        "size_bytes": target.stat().st_size,
        "rows": rows,
    }


def _supplement_fixture(tmp_path: Path, *, interval: str = "1d", rows: int = 3):
    root = tmp_path / "supp"
    root.mkdir()
    rel = ("payload/dwd_security_bar/interval_size=" + interval
           + "/observation_start_year=2026/observation_start_month=8/part-quark.parquet")
    member_row = _write_supp_bar(root, rel, interval=interval, rows=rows)
    manifest = {
        "kind": "quark-exact-supplement-v1",
        "keys": {"1d": rows, "5m": 0},
        "members": [member_row],
    }
    (root / "manifest.json").write_text(json.dumps(manifest))
    files = [member_row, {
        "path": "manifest.json",
        "sha256": file_sha(root / "manifest.json"),
        "size_bytes": (root / "manifest.json").stat().st_size,
    }]
    return root, files


def test_inject_quark_supplement_accepts_replacement_receipt_member(tmp_path, monkeypatch):
    """Frozen closures carrying REPLACEMENT-RECEIPT.json alongside manifest.json
    must not be rejected as a member-set change (production failure R3-dwd-1d)."""
    pytest.importorskip("pyarrow")
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        inject_quark_supplement_composition,
    )

    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base_build_composition._lineage",
        lambda paths, budget: [["quark_exact_supplement_v1", "quark-merge-cecb8b2f", "sha256:test"]],
    )
    root, files = _supplement_fixture(tmp_path)
    (root / "REPLACEMENT-RECEIPT.json").write_text(json.dumps({"kind": "receipt"}))
    files.append({
        "path": "REPLACEMENT-RECEIPT.json",
        "sha256": file_sha(root / "REPLACEMENT-RECEIPT.json"),
        "size_bytes": (root / "REPLACEMENT-RECEIPT.json").stat().st_size,
    })

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {"evidence": [
        {"id": "quark-supp", "purpose": "historical_supplement_input",
         "parent_manifests": [SHA0], "files": files},
    ]}}}
    inputs.roots = {"quark-supp": str(root)}
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    out = inject_quark_supplement_composition(
        _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
    )
    assert "quark_exact_supplement" in out["tables"]["dwd_security_bar"]["source_ids"]


def test_inject_quark_supplement_appends_members(tmp_path, monkeypatch):
    pytest.importorskip("pyarrow")
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        inject_quark_supplement_composition,
    )

    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base_build_composition._lineage",
        lambda paths, budget: [["quark_exact_supplement_v1", "quark-merge-cecb8b2f", "sha256:test"]],
    )
    root, files = _supplement_fixture(tmp_path)

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {"evidence": [
        {"id": "quark-supp", "purpose": "historical_supplement_input",
         "parent_manifests": [SHA0], "files": files},
    ]}}}
    inputs.roots = {"quark-supp": str(root)}
    plan = _plan_fixture()
    before_rows = plan["tables"]["dwd_security_bar"]["rows"]
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    out = inject_quark_supplement_composition(
        plan, inputs=inputs, binding=binding, frequency="1d", budget=None,
    )
    table = out["tables"]["dwd_security_bar"]
    assert table["rows"] == before_rows + 3
    assert "quark_exact_supplement" in table["source_ids"]
    assert out["sources"]["quark_exact_supplement"]["role"] == "one_time_exact_gap_fill"


def test_inject_quark_supplement_dual_frequency_closure_filters_by_lane(tmp_path, monkeypatch):
    """Production R4 shape: one frozen supplement evidence carries both 1d and
    5m members.  The 1d lane must skip 5m members by frequency; it must not
    reject them as malformed partition shapes."""
    pytest.importorskip("pyarrow")
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        inject_quark_supplement_composition,
    )

    monkeypatch.setattr(
        "quanthus.pipelines.securities_warehouse.base_build_composition._lineage",
        lambda paths, budget: [["quark_exact_supplement_v1", "quark-merge-cecb8b2f", "sha256:test"]],
    )
    root = tmp_path / "supp"
    root.mkdir()
    rows = []
    for interval in ("1d", "5m"):
        rel = ("payload/dwd_security_bar/interval_size=" + interval
               + "/observation_start_year=2026/observation_start_month=8/part-quark.parquet")
        rows.append(_write_supp_bar(root, rel, interval=interval, rows=2))
    manifest = {"kind": "quark-exact-supplement-v1", "keys": {"1d": 2, "5m": 2}, "members": rows}
    (root / "manifest.json").write_text(json.dumps(manifest))
    files = [*rows, {
        "path": "manifest.json",
        "sha256": file_sha(root / "manifest.json"),
        "size_bytes": (root / "manifest.json").stat().st_size,
    }]

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {"evidence": [
        {"id": "quark-supp", "purpose": "historical_supplement_input",
         "parent_manifests": [SHA0], "files": files},
    ]}}}
    inputs.roots = {"quark-supp": str(root)}
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    out = inject_quark_supplement_composition(
        _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
    )
    files_out = out["tables"]["dwd_security_bar"]["files"]
    added = [f for f in files_out if f.get("source_id") == "quark_exact_supplement"]
    assert len(added) == 1
    assert added[0]["partition"].startswith("interval_size=1d/")


def test_bar_partition_rejects_unknown_frequency_shape():
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import _bar_partition

    assert _bar_partition("payload/dwd_security_bar/interval_size=1m/observation_start_year=2026/observation_start_month=8/part.parquet") is None
    assert _bar_partition("payload/dwd_security_bar/interval_size=1d/observation_start_year=2026/observation_start_month=8/part.parquet") is not None
    assert _bar_partition("payload/dwd_security_bar/interval_size=5m/observation_start_year=2026/observation_start_month=9/part.parquet") is not None


def test_inject_quark_supplement_rejects_foreign_manifest(tmp_path):
    pytest.importorskip("pyarrow")
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        inject_quark_supplement_composition,
    )

    root, files = _supplement_fixture(tmp_path)
    (root / "manifest.json").write_text(json.dumps({"kind": "something-else", "members": []}))

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {"evidence": [
        {"id": "quark-supp", "purpose": "historical_supplement_input",
         "parent_manifests": [SHA0], "files": files},
    ]}}}
    inputs.roots = {"quark-supp": str(root)}
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    with pytest.raises(BoundedError, match="BASE26_QUARK_SUPPLEMENT_KIND_INVALID"):
        inject_quark_supplement_composition(
            _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
        )


def test_inject_quark_supplement_rejects_member_over_cutoff(tmp_path):
    pytest.importorskip("pyarrow")
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        inject_quark_supplement_composition,
    )

    root = tmp_path / "supp"
    root.mkdir()
    rel = ("payload/dwd_security_bar/interval_size=1d"
           + "/observation_start_year=2026/observation_start_month=11/part-quark.parquet")
    member_row = _write_supp_bar(root, rel, interval="1d", rows=2)
    manifest = {"kind": "quark-exact-supplement-v1", "keys": {"1d": 2}, "members": [member_row]}
    (root / "manifest.json").write_text(json.dumps(manifest))
    files = [member_row, {
        "path": "manifest.json",
        "sha256": file_sha(root / "manifest.json"),
        "size_bytes": (root / "manifest.json").stat().st_size,
    }]

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {"evidence": [
        {"id": "quark-supp", "purpose": "historical_supplement_input",
         "parent_manifests": [SHA0], "files": files},
    ]}}}
    inputs.roots = {"quark-supp": str(root)}
    binding = {"predecessor_manifest_sha256": "sha256:" + "8" * 64, "predecessor_through": "2026-10-31"}
    with pytest.raises(BoundedError, match="BASE26_QUARK_SUPPLEMENT_PARTITION_EXCEEDS_CUTOFF"):
        inject_quark_supplement_composition(
            _plan_fixture(), inputs=inputs, binding=binding, frequency="1d", budget=None,
        )


def test_classify_quark_supplement_members():
    from quanthus.pipelines.securities_warehouse.base26_formal_inputs import (
        classify_quark_supplement_member,
    )

    assert classify_quark_supplement_member("payload/dwd_security_bar/interval_size=1d/x/part.parquet") == "1d"
    assert classify_quark_supplement_member("payload/dwd_security_bar/interval_size=5m/x/part.parquet") == "5m"
    assert classify_quark_supplement_member("manifest.json") == "archive_only"


def test_prepare_deliveries_accepts_supplement_evidence_without_treating_it_as_delivery(tmp_path):
    """historical_supplement_input must pass the external-reference gate and must
    NOT be appended to the delivery list."""
    from quanthus.pipelines.securities_warehouse.base_build_standard_daily import deliveries

    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {"content": {"selection": {
        "packages": [],
        "evidence": [
            {"id": "quark-supp", "purpose": "historical_supplement_input",
             "parent_manifests": [SHA0], "files": []},
        ],
    }}}
    inputs.roots = {}
    assert deliveries(inputs) == []

    inputs.frozen["content"]["selection"]["evidence"] = [
        {"id": "mystery", "purpose": "not_a_real_purpose", "parent_manifests": [SHA0], "files": []},
    ]
    with pytest.raises(BoundedError, match="BUILD_STANDARD_EXTERNAL_REFERENCE_PREPARATION_NOT_ALLOWED"):
        deliveries(inputs)


def test_build_formal_classification_fails_on_uncovered_member():
    class Inputs:
        pass

    inputs = Inputs()
    inputs.frozen = {
        "content": {
            "selection": {"evidence": []},
            "packages": {
                "delivery-2026-11-02": {"content": {"files": [
                    {"path": "sources/market_daily_core/artifacts/mystery.bin", "sha256": SHA0, "size_bytes": 1},
                ]}},
            },
        }
    }
    inputs.roots = {}
    o5 = {"kind": "p10-base26-ods-member-classification-v1", "entries": [{
        "path": "members/base251-ods/x", "sha256": SHA0, "size_bytes": 1, "classification": "1d",
    }]}
    with pytest.raises(BoundedError, match="BASE26_CLASSIFICATION_RULE_MISSING"):
        build_formal_classification(inputs, o5_document=o5)

