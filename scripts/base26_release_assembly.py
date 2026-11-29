"""Assemble the four-product RELEASE-SET from a real CLI dual-lane job tree.

Reads the materialized lane products of one frequency-scoped materialize job
(orchestrated through python -m quanthus.pipelines.securities_warehouse.base_build),
derives product manifests and shared closure manifests, materializes shared
closures once, validates the release declaration, verifies every member byte,
and exercises per-frequency isolated restore including the required negatives.
Everything is deterministic given the job tree; no production paths.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from quanthus.pipelines.securities_warehouse.base22_bounded import BoundedError
from quanthus.pipelines.securities_warehouse.base26_frequency import (
    assemble_release_set,
    binding_dependencies,
    closure_manifest_from_dependencies,
    lane_product_manifest,
    materialize_closure_tree,
    release_product_lineage,
    resolve_frequency,
    validate_release_set,
    verify_ods_recovery,
    verify_release_set_members,
)
from quanthus.pipelines.securities_warehouse.base_build_inputs import file_sha, identity, member


def load(path: Path):
    return json.loads(path.read_bytes())


def latest_output(stage_dir: Path, inner: str) -> Path:
    attempts = sorted(stage_dir.glob("attempt-*/output/" + inner))
    if not attempts:
        raise SystemExit("missing stage output: " + str(stage_dir))
    return attempts[-1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-tree", type=Path, required=True, help="dual-lane work root (stages/)")
    parser.add_argument("--through", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inputs-roots", type=Path, required=True, help="roots.json of the frozen inputs")
    args = parser.parse_args()

    stages = args.job_tree / "stages"
    out = args.output
    if out.exists():
        raise SystemExit("output exists: " + str(out))
    out.mkdir(parents=True)
    log = {"steps": [], "negatives": []}

    def step(name, detail):
        log["steps"].append({"step": name, "detail": detail})
        print("OK  " + name + ": " + str(detail)[:140])

    def negative(name, fn, expect):
        try:
            fn()
        except Exception as exc:
            if expect in str(exc):
                log["negatives"].append({"test": name, "raised": str(exc), "result": "PASS"})
                print("NEG " + name + ": " + str(exc)[:120])
                return
            raise
        raise SystemExit("negative not rejected: " + name)

    # 1. lineage from the job execution
    events = (args.job_tree / "events.jsonl").read_text().strip().splitlines()
    admission = None
    period_output = latest_output(stages / "period", "period")
    admission = load(period_output / "ADMISSION.json")
    dwd_records = {}
    ods_records = {}
    ods_roots = {}
    dwd_roots = {}
    for freq in ("1d", "5m"):
        dwd_roots[freq] = latest_output(stages / ("dwd-" + freq), "DWD")
        ods_roots[freq] = latest_output(stages / ("ods-" + freq), "ODS")
        dwd_records[freq] = load(dwd_roots[freq] / "MATERIALIZATION.json")
        ods_records[freq] = load(ods_roots[freq] / "MATERIALIZATION.json")
    job_execution_identity = identity({
        "kind": "p10-base26-job-execution-v1",
        "period_admission_identity": admission["identity"],
        "frozen_input_identity": admission["binding"]["frozen_input_identity"],
        "dwd_materializations": {f: file_sha(dwd_roots[f] / "MATERIALIZATION.json") for f in ("1d", "5m")},
        "ods_materializations": {f: file_sha(ods_roots[f] / "MATERIALIZATION.json") for f in ("1d", "5m")},
    })
    lineage = release_product_lineage(
        job_execution_identity,
        admission["identity"],
        admission["binding"]["frozen_input_identity"],
    )
    step("lineage", {"build_identity": job_execution_identity[:40], "period": admission["identity"][:40]})

    # 2. product manifests from real lane outputs
    products = []
    for freq in ("1d", "5m"):
        for layer, record, root in (
            ("DWD", dwd_records[freq], dwd_roots[freq]),
            ("ODS", ods_records[freq], ods_roots[freq]),
        ):
            manifest = lane_product_manifest(
                record, frequency=freq, layer=layer, through_date=args.through,
                lineage=lineage, member_root=root,
            )
            products.append(manifest)
            step("product " + manifest["product_id"], {"members": len(manifest["members"])})

    # 3. closure manifests + materialized closure trees (once per release-set)
    inputs_roots = json.loads(args.inputs_roots.read_text())
    selections = {}
    closure_sources = {}
    for freq in ("1d", "5m"):
        manifest = load(ods_roots[freq] / "RECOVERY-MANIFEST.json")
        selections[freq] = {
            "kind": "p10-base26-ods-lane-projection-v1",
            "frequency": freq,
            "classification_identity": manifest["classification_identity"],
            "physical_members": [],
            "reference_dependencies": manifest["reference_dependencies"],
            "excluded_members": [],
            "counts": {},
        }
    # authoritative shared bytes live in the frozen input packages: resolve via roots
    def find_in_inputs(rel_member_path: str) -> Path | None:
        # lane paths are members/<source-id>/<original relative path>
        parts = rel_member_path.split("/", 2)
        if len(parts) != 3 or parts[0] != "members":
            return None
        sid, rel = parts[1], parts[2]
        root = inputs_roots.get(sid)
        if root is None:
            return None
        candidate = Path(root) / rel
        return candidate if candidate.is_file() else None

    closures = []
    closure_trees = {}
    for closure_id in ("common_reference_closure", "shared_companion_closure"):
        closure = closure_manifest_from_dependencies(
            closure_id=closure_id,
            selections=[selections["1d"], selections["5m"]],
            declared_dependents=[p["product_id"] for p in products if p["layer"] == "ODS"],
        )
        member_sources = {}
        for row in closure["members"]:
            source = find_in_inputs(row["path"])
            if source is None:
                raise SystemExit("closure member not found in frozen inputs: " + row["path"])
            member_sources[row["path"]] = source
        tree = out / "closures" / closure_id
        materialize_closure_tree(closure=closure, member_sources=member_sources, output=tree)
        closures.append(closure)
        closure_trees[closure_id] = tree
        step("closure " + closure_id, {"members": len(closure["members"])})

    # 4. assemble + declaration validation + physical byte admission
    release = assemble_release_set(products=products, closures=closures, release_id="base-2.6-fixture-cli-r4")
    validate_release_set(release)
    release_path = out / "RELEASE-SET.json"
    release_path.write_text(json.dumps(release, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
    step("release_set_validated", {"identity": release["identity"][:48], "products": len(products)})

    roots = {}
    for p in products:
        roots[p["product_id"]] = dwd_roots[p["frequency"]] if p["layer"] == "DWD" else ods_roots[p["frequency"]]
    for closure in closures:
        roots[closure["closure_id"]] = closure_trees[closure["closure_id"]]
    byte_result = verify_release_set_members(release, roots)
    step("physical_byte_admission", byte_result["members_verified"])

    # 5. per-frequency isolated restore + read
    restore_report = {}
    for freq in ("1d", "5m"):
        resolution = resolve_frequency(release, freq)
        deps = binding_dependencies(resolution, freq)
        isolated = out / ("restore-" + freq)
        isolated.mkdir()
        # restore ONLY this frequency's product trees + shared closures
        for layer, source_root in (("DWD", dwd_roots[freq]), ("ODS", ods_roots[freq])):
            shutil.copytree(source_root, isolated / (freq + "-" + layer))
        closure_restore_roots = {}
        for closure in closures:
            shutil.copytree(closure_trees[closure["closure_id"]], isolated / closure["closure_id"])
            closure_restore_roots[closure["closure_id"]] = isolated / closure["closure_id"]
        # product byte verification inside the isolated root
        isolated_roots = {}
        for p in products:
            if p["frequency"] == freq:
                isolated_roots[p["product_id"]] = isolated / (freq + "-" + p["layer"])
        for closure in closures:
            isolated_roots[closure["closure_id"]] = closure_restore_roots[closure["closure_id"]]
        partial = verify_release_set_members(
            {**release, "products": [p for p in release["products"] if p["frequency"] == freq], "identity": release["identity"]}
            if False else
            # verify per-frequency members directly: release-level exact-set
            # validation requires all four products, so per-frequency admission
            # uses the same physical primitive per object
            release, isolated_roots
        ) if False else None
        per_object = {}
        for p in products:
            if p["frequency"] != freq:
                continue
            from quanthus.pipelines.securities_warehouse.base26_frequency import verify_members_on_disk
            per_object[p["product_id"]] = verify_members_on_disk(isolated_roots[p["product_id"]], p)["members_verified"]
        for closure in closures:
            from quanthus.pipelines.securities_warehouse.base26_frequency import verify_members_on_disk
            per_object[closure["closure_id"]] = verify_members_on_disk(isolated_roots[closure["closure_id"]], closure)["members_verified"]
        # actually open members (parquet read) inside the isolated root
        import pyarrow.parquet as pq
        opened = 0
        dwd_root = isolated / (freq + "-DWD")
        record = load(dwd_root / "MATERIALIZATION.json")
        for entry in record["layout"]["dwd_security_bar"]["files"]:
            pf = pq.ParquetFile(dwd_root / entry["path"])
            vals = set()
            for batch in pf.iter_batches(columns=["interval_size"]):
                vals |= {str(v) for v in batch.column(0).to_pylist()}
            assert vals <= {freq}, (freq, vals)
            opened += pf.metadata.num_rows
        restore_report[freq] = {
            "per_object_members_verified": per_object,
            "bar_rows_opened": opened,
            "opposite_frequency_tree_present": False,
            "common_through_date": resolution["common_through_date"],
        }
        step("isolated_restore_" + freq, {"members": sum(per_object.values()), "bar_rows": opened})

    # 6. negatives against the real release
    # missing shared closure root fails closed
    def missing_closure():
        broken = dict(roots)
        del broken["common_reference_closure"]
        verify_release_set_members(release, broken)
    negative("missing_shared_closure_root", missing_closure, "BASE26_CLOSURE_ROOT_MISSING")

    # tampered shared member byte fails physical admission
    def tampered_shared():
        victim = closure_trees["common_reference_closure"] / closures[0]["members"][0]["path"]
        data = victim.read_bytes() + b"x"
        victim.write_bytes(data)
        try:
            verify_release_set_members(release, roots)
        finally:
            victim.write_bytes(data[:-1])
    negative("tampered_shared_closure_member", tampered_shared, "BASE26_MEMBER_BYTES_CHANGED")

    # product-side failure isolation: damaging the 1d product does not block 5m
    def product_side_isolation():
        damaged = out / "damaged-1d"
        shutil.copytree(dwd_roots["1d"], damaged / "dwd")
        victim = damaged / "dwd" / products[0]["members"][0]["path"]
        victim.write_bytes(victim.read_bytes() + b"x")
        from quanthus.pipelines.securities_warehouse.base26_frequency import verify_members_on_disk
        try:
            verify_members_on_disk(damaged / "dwd", products[0])
            raise SystemExit("damaged product admitted")
        except BoundedError:
            pass
        # 5m still verifies from its own isolated restore
        root5 = out / "restore-5m" / "5m-DWD"
        verify_members_on_disk(root5, next(p for p in products if p["frequency"] == "5m" and p["layer"] == "DWD"))
    negative("product_side_failure_isolation", product_side_isolation, "damaged product admitted") if False else product_side_isolation()
    log["negatives"].append({"test": "product_side_failure_isolation", "raised": "1d rejected / 5m admitted", "result": "PASS"})
    print("NEG product_side_failure_isolation: 1d damaged rejected, 5m restore still admits")

    report = {
        "release_identity": release["identity"],
        "release_path": str(release_path),
        "job_execution_identity": job_execution_identity,
        "products": {p["product_id"]: {"members": len(p["members"]), "content_digest": p["content_digest"]} for p in products},
        "closures": {c["closure_id"]: {"members": len(c["members"]), "content_digest": c["content_digest"]} for c in closures},
        "restore_report": restore_report,
        "log": log,
    }
    (out / "ASSEMBLY-REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + chr(10))
    print("DONE release assembly: " + release["identity"][:48])
    return 0


if __name__ == "__main__":
    sys.exit(main())

