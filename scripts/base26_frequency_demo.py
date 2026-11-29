"""End-to-end recheckable Base 2.6 frequency slice demonstration (repaired).

Authority chain: real existing freeze() and cold_verify() over small synthetic
packages produce the VerifiedInputs frozen identity; the frequency view binds
it; census_projection runs strictly as a diagnostic over the versioned
closed-days configuration; RELEASE-SET assembly/read validation share one
validator; frequency admission reads real parquet members.  Usage:

    python scripts/base26_frequency_demo.py --output DEMO_ROOT
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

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
from quanthus.pipelines.securities_warehouse.base_build_freeze import cold_verify, freeze
from quanthus.pipelines.securities_warehouse.base_build_inputs import canonical, file_sha, identity
from quanthus.pipelines.securities_warehouse.base_build_inputs import BuildInputError
from quanthus.pipelines.securities_warehouse.base_build_period import VerifiedInputs

SHA_ZERO = "sha256:" + "0" * 64
LINEAGE = {
    "build_identity": "sha256:" + "b" * 64,
    "period_identity": "sha256:" + "p" * 64,
    "frozen_input_identity": "sha256:" + "f" * 64,
}


def sha_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical(value) + b"\n")


def make_daily_package(root: Path, day: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "reference.json").write_text("calendar-evidence")
    row = {"path": "reference.json", "size_bytes": 17, "sha256": file_sha(root / "reference.json")}
    manifest = {"kind": "cn02_base24_daily_1d_native5m_v1", "market_date": day, "files": [row]}
    write_json(root / "manifest.json", manifest)
    (root / "READY").write_text(file_sha(root / "manifest.json") + "\n")


def make_base_packages(ods: Path, dwd: Path) -> None:
    for root, role in ((ods, "ods"), (dwd, "dwd")):
        root.mkdir(parents=True, exist_ok=True)
        (root / "reference.json").write_text("calendar-evidence")
        row = {"path": "reference.json", "size_bytes": 17, "sha256": file_sha(root / "reference.json")}
        if role == "dwd":
            descriptor = {"layout": {}, "evidence": {row["path"]: row["sha256"]}}
            write_json(root / "MATERIALIZATION.json", descriptor)
            manifest = {"kind": "dwd_base24_native_1d5m_purpose_qualified_candidate_v1", "business_through": "2026-10-31", "materialization_sha256": file_sha(root / "MATERIALIZATION.json")}
        else:
            manifest = {"kind": "quanthus_ods_base24_bundle", "content": {"through_date": "2026-10-31", "files": [row]}}
        write_json(root / "manifest.json", manifest)
        (root / "READY").write_text(file_sha(root / "manifest.json") + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    log = {"steps": [], "negative_tests": [], "authority": "freeze/cold_verify + prepare-period own the month-end gate; census is diagnostic-only"}

    def step(name, detail):
        log["steps"].append({"step": name, "detail": detail})
        print("OK  " + name + ": " + str(detail)[:130])

    def negative(name, fn, expect, kinds=(BoundedError, BuildInputError)):
        try:
            fn()
        except kinds as exc:
            if expect in str(exc):
                log["negative_tests"].append({"test": name, "raised": str(exc), "result": "PASS"})
                print("NEG " + name + ": correctly rejected with " + str(exc))
                return
            log["negative_tests"].append({"test": name, "raised": str(exc), "result": "WRONG_REASON"})
            print("FAIL " + name + ": wrong reason " + str(exc))
            return
        log["negative_tests"].append({"test": name, "raised": None, "result": "NOT_REJECTED"})
        print("FAIL " + name + ": was not rejected")

    # 1. synthetic packages and a v2 selection covering 2026-11-01..03
    pkg_root = out / "packages"
    trading = ["2026-11-02", "2026-11-03"]
    closed = ["2026-11-01"]
    make_base_packages(pkg_root / "previous-ods", pkg_root / "previous-dwd")
    for d in trading:
        make_daily_package(pkg_root / ("daily-" + d), d)
    (pkg_root / "evidence-2026-11-01").mkdir(parents=True, exist_ok=True)
    (pkg_root / "evidence-2026-11-01" / "manifest.json").write_text("closed-day-evidence")

    roots = {}
    packages = []
    for key, role, day in [("previous-ods", "ods", None), ("previous-dwd", "dwd", None)] + [("daily-" + d, "daily", d) for d in trading]:
        root = pkg_root / key
        roots[key] = str(root)
        packages.append({"id": key, "role": role, "day": day, "manifest_sha256": file_sha(root / "manifest.json")})
    ev_root = pkg_root / "evidence-2026-11-01"
    roots["evidence-2026-11-01"] = str(ev_root)
    evidence_files = [{"path": "manifest.json", "sha256": file_sha(ev_root / "manifest.json"), "size_bytes": (ev_root / "manifest.json").stat().st_size}]
    selection = {
        "contract": "p10-base-build-input-selection-v2",
        "predecessor_version": "2.4",
        "target_version": "2.6",
        "predecessor_through": "2026-10-31",
        "through_date": "2026-11-03",
        "expected_days": sorted(trading),
        "expected_days_evidence": {"package_id": "previous-ods", "path": "reference.json", "sha256": file_sha(pkg_root / "previous-ods/reference.json")},
        "packages": sorted(packages, key=lambda p: p["id"]),
        "evidence": [{"id": "evidence-2026-11-01", "purpose": "daily_source_evidence", "parent_manifests": [SHA_ZERO], "files": evidence_files}],
    }
    # v2 rule: evidence parent_manifests must be retained identities - use the
    # file sha of the evidence itself which IS in the available set per contract
    selection["evidence"][0]["parent_manifests"] = [evidence_files[0]["sha256"]]
    json.dump(selection, open(out / "selection.json", "w"), indent=1, sort_keys=True)

    frozen = freeze(selection, roots)
    step("existing_freeze", {"status": frozen["status"], "identity": frozen["identity"][:28]})

    same = cold_verify(frozen, roots)
    step("existing_cold_verify_reproduces", same == frozen)

    inputs = VerifiedInputs.verify(frozen, roots)
    step("verified_inputs", {"identity": inputs.verified_identity[:28]})

    negative("tail-day byte substitution rejected by cold_verify", lambda: cold_verify({**frozen, "content": {**frozen["content"], "selection": {**frozen["content"]["selection"], "through_date": "2026-11-30"}}}, roots), "BUILD_FROZEN_IDENTITY")

    # 2. frequency views bound to the frozen identity
    views = {}
    for freq in ("1d", "5m"):
        views[freq] = frequency_view(selection, freq, verified_input_identity=inputs.verified_identity)
        validate_frequency_view(views[freq], freq)
    json.dump(views, open(out / "frequency-views.json", "w"), indent=1, sort_keys=True)
    step("frequency_views_bound", {"1d": views["1d"]["identity"][:24], "selection_identity": views["1d"]["selection_identity"][:24]})

    negative("frequency scope mismatch rejected", lambda: validate_frequency_view(views["1d"], "5m"), "BASE26_FREQUENCY_SCOPE_MISMATCH")

    tampered = json.loads(json.dumps(selection))
    tampered["packages"][2]["manifest_sha256"] = "sha256:" + "1" * 64
    if frequency_view(tampered, "1d")["identity"] != views["1d"]["identity"]:
        step("substitution_changes_view", "package manifest substitution changes view identity (review counterexample fixed)")
    else:
        print("FAIL substitution did not change view identity")
        log["negative_tests"].append({"test": "substitution changes view", "result": "FAIL"})

    config1d = frequency_stage_configuration(views["1d"], "1d")
    step("stage_configuration_ready", {"keys": sorted(config1d["frequency_scope"].keys())})

    # 3. census as diagnostic only, driven by the versioned closed-days config
    closed_config = [{"evidence_id": "evidence-2026-11-01", "day": "2026-11-01", "release_path": "p", "release_id": "r", "manifest_sha256": SHA_ZERO}]
    proj = census_projection(selection, closed_config)
    step("census_projection_diagnostic", {"trading": proj["trading"], "closed": proj["closed"], "uncovered": proj["uncovered_or_conflicting"], "diagnostic_only": proj["diagnostic_only"]})

    # 4. RELEASE-SET with real bytes and real parquet frequency admission
    import pyarrow as pa
    import pyarrow.parquet as pq

    products = []
    trees = {}
    for freq in ("1d", "5m"):
        for layer in ("ODS", "DWD"):
            tree = out / "products" / freq / layer
            rel = "payload/dwd_security_bar/interval_size=" + freq + "/part-000000.parquet"
            target = tree / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            pq.write_table(pa.Table.from_pylist([{"interval_size": freq, "security_id": "s1"}]), target)
            members = [
                {"path": rel, "sha256": file_sha(target), "size_bytes": target.stat().st_size},
                {"path": "manifest-content.json", "sha256": sha_bytes(b"{}"), "size_bytes": 2},
            ]
            (tree / "manifest-content.json").write_bytes(b"{}")
            products.append({
                "product_id": "base-2.6/" + freq + "/" + layer,
                "frequency": freq, "layer": layer,
                "content_digest": sha_bytes(json.dumps(members, sort_keys=True).encode()),
                "through_date": "2026-11-03",
                "members": members,
                "lineage": dict(LINEAGE, frozen_input_identity=inputs.verified_identity),
            })
            trees[(freq, layer)] = tree

    shared = out / "shared"
    cal = shared / "common_reference_closure/dwd_trading_calendar/part.parquet"
    cal.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist([{"venue_id": "v", "trade_date": "2026-11-02", "is_open": 1}]), cal)
    fin = shared / "shared_companion_closure/dwd_financial_fact/part.parquet"
    fin.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist([{"security_id": "s1"}]), fin)
    cal_m = {"path": "common_reference_closure/dwd_trading_calendar/part.parquet", "sha256": file_sha(cal), "size_bytes": cal.stat().st_size}
    fin_m = {"path": "shared_companion_closure/dwd_financial_fact/part.parquet", "sha256": file_sha(fin), "size_bytes": fin.stat().st_size}
    closures = [
        {"closure_id": "common_reference_closure", "content_digest": sha_bytes(json.dumps([cal_m], sort_keys=True).encode()), "members": [cal_m], "declared_dependents": ["base-2.6/1d/DWD", "base-2.6/5m/DWD"]},
        {"closure_id": "shared_companion_closure", "content_digest": sha_bytes(json.dumps([fin_m], sort_keys=True).encode()), "members": [fin_m], "declared_dependents": ["base-2.6/1d/DWD"]},
    ]

    release = assemble_release_set(products=products, closures=closures, release_id="base-2.6-20261103-synthetic-demo")
    json.dump(release, open(out / "RELEASE-SET.json", "w"), indent=1, sort_keys=True)
    validate_release_set(release)
    step("release_set_assembled_and_validated", {"identity": release["identity"][:24]})

    for freq in ("1d", "5m"):
        resolution = resolve_frequency(release, freq)
        deps = binding_dependencies(resolution, freq)
        adm = validate_frequency_members(trees[(freq, "DWD")], resolution["dwd"], freq)
        own = verify_members_on_disk(trees[(freq, "ODS")], resolution["ods"])
        step("resolve_" + freq, {"rows_admitted": adm["rows"], "members_verified": own["members_verified"], "companion_required": deps["shared_companion_closure"]["required_for_frequency"]})
        assert_frequency_isolation(resolution["dwd"], freq)

    # 5. negatives: resigned wrong combinations must fail at read validation
    doc = json.loads(json.dumps(release))
    doc["closures"] = [c for c in doc["closures"] if c["closure_id"] == "common_reference_closure"]
    doc["identity"] = identity({k: v for k, v in doc.items() if k != "identity"})
    negative("resigned release missing companion rejected", lambda: validate_release_set(doc), "BASE26_CLOSURE_SET_INCOMPLETE")

    doc2 = json.loads(json.dumps(release))
    doc2["closures"][0]["members"][0]["sha256"] = "bad-sha"
    doc2["identity"] = identity({k: v for k, v in doc2.items() if k != "identity"})
    negative("resigned damaged closure member rejected", lambda: validate_release_set(doc2), "BASE26_CLOSURE_MEMBER_SHA_INVALID")

    # 6. negative: real parquet foreign-interval rows fail semantic admission
    evil_tree = out / "evil" / "1d" / "DWD"
    rel = "payload/dwd_security_bar/interval_size=1d/part-000000.parquet"
    evil_file = evil_tree / rel
    evil_file.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist([{"interval_size": "1d", "security_id": "s1"}, {"interval_size": "5m", "security_id": "s2"}]), evil_file)
    evil_product = dict(products[3] if products[3]["frequency"] == "1d" and products[3]["layer"] == "DWD" else products[1])
    evil_product["members"] = [{"path": rel, "sha256": file_sha(evil_file), "size_bytes": evil_file.stat().st_size}]
    def evil_check():
        assert verify_members_on_disk(evil_tree, evil_product)["members_verified"] == 1
        validate_frequency_members(evil_tree, evil_product, "1d")
    negative("mixed-frequency parquet rows rejected", evil_check, "BASE26_FREQUENCY_FOREIGN_INTERVAL_ROWS")

    finished = datetime.now(timezone.utc)
    log["started_utc"] = started.isoformat()
    log["finished_utc"] = finished.isoformat()
    failures = [t for t in log["negative_tests"] if t["result"] != "PASS"] + ([] if "substitution_changes_view" in [s["step"] for s in log["steps"]] else [{"test": "substitution", "result": "FAIL"}])
    log["result"] = "PASS" if not failures else "FAIL"
    log["failures"] = failures
    json.dump(log, open(out / "demo-log.json", "w"), indent=1, sort_keys=True)
    print("RESULT:", log["result"])
    return 0 if log["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
