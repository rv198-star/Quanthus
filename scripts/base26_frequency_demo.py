"""End-to-end recheckable Base 2.6 frequency slice demonstration.

Runs entirely on synthetic bytes: builds a small November-shaped input
selection, passes the month-end census, derives both frequency views,
assembles RELEASE-SET.json from synthetic product/closure manifests, resolves
each frequency, verifies member bytes on disk, and executes the negative
tests required by the phase-A contract (missing closed-day rejection,
foreign-interval isolation, frequency-scope mismatch).  Usage:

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
    frequency_view,
    month_end_census,
    resolve_frequency,
    validate_frequency_view,
    verify_members_on_disk,
)

SHA_ZERO = "sha256:" + "0" * 64


def sha_bytes(b: bytes) -> str:
    return "sha256:" + hashlib.sha256(b).hexdigest()


def write_blob(root: Path, rel: str, payload: bytes) -> dict:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return {"path": rel, "sha256": sha_bytes(payload), "size_bytes": len(payload)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    log = {"steps": [], "negative_tests": []}

    def step(name, detail):
        log["steps"].append({"step": name, "detail": detail})
        print("OK  " + name + ": " + str(detail)[:120])

    def negative(name, fn, expect):
        try:
            fn()
        except BoundedError as exc:
            if str(exc) == expect or expect in str(exc):
                log["negative_tests"].append({"test": name, "raised": str(exc), "result": "PASS"})
                print("NEG " + name + ": correctly rejected with " + str(exc))
                return
            log["negative_tests"].append({"test": name, "raised": str(exc), "result": "WRONG_REASON"})
            print("FAIL " + name + ": wrong reason " + str(exc))
            return
        log["negative_tests"].append({"test": name, "raised": None, "result": "NOT_REJECTED"})
        print("FAIL " + name + ": was not rejected")

    # 1. synthetic November-shaped selection (first week, complete)
    trading = ["2026-11-02", "2026-11-03"]
    closed = ["2026-11-01"]

    def selection(trading_days, closed_days):
        packages = [
            {"id": "base-ods", "role": "ods", "day": None, "manifest_sha256": SHA_ZERO},
            {"id": "base-dwd", "role": "dwd", "day": None, "manifest_sha256": SHA_ZERO},
        ] + [
            {"id": "delivery-" + d, "role": "daily", "day": d, "manifest_sha256": SHA_ZERO}
            for d in trading_days
        ]
        evidence = [
            {
                "id": "delivery-" + d,
                "purpose": "daily_source_evidence",
                "parent_manifests": [SHA_ZERO],
                "files": [{"path": "manifest.json", "sha256": SHA_ZERO, "size_bytes": 1}],
            }
            for d in closed_days
        ]
        return {
            "contract": "p10-base-build-input-selection-v2",
            "predecessor_version": "2.5.1",
            "target_version": "2.6",
            "predecessor_through": "2026-10-31",
            "through_date": "2026-11-03",
            "expected_days": sorted(trading_days),
            "expected_days_evidence": {"package_id": "delivery-2026-11-02", "path": "projection/trading_calendar.parquet", "sha256": SHA_ZERO},
            "packages": sorted(packages, key=lambda p: p["id"]),
            "evidence": sorted(evidence, key=lambda p: p["id"]),
        }

    sel = selection(trading, closed)
    json.dump(sel, open(out / "selection.synthetic.json", "w"), indent=1, sort_keys=True)

    census = month_end_census(sel)
    step("month_end_census", {"days": len(census["days"]), "trading": census["trading"], "closed": census["closed"]})

    negative("missing closed day rejected", lambda: month_end_census(selection(trading, [])), "BASE26_MONTH_END_DELIVERY_CENSUS_INCOMPLETE")

    # 2. frequency views
    views = {}
    for freq in ("1d", "5m"):
        views[freq] = frequency_view(sel, freq)
        validate_frequency_view(views[freq], freq)
    json.dump(views, open(out / "frequency-views.json", "w"), indent=1, sort_keys=True)
    step("frequency_views", {"1d": views["1d"]["identity"][:20], "5m": views["5m"]["identity"][:20]})

    negative("frequency scope mismatch rejected", lambda: validate_frequency_view(views["1d"], "5m"), "BASE26_FREQUENCY_SCOPE_MISMATCH")

    # 3. synthetic product trees with real bytes on disk
    products = []
    trees = {}
    for freq in ("1d", "5m"):
        for layer in ("ODS", "DWD"):
            tree = out / "products" / freq / layer
            members = [
                write_blob(tree, "payload/dwd_security_bar/interval_size=" + freq + "/part-000000.parquet", ("synthetic-" + freq + "-" + layer).encode()),
                write_blob(tree, "manifest-content.json", b"{}"),
            ]
            digest = sha_bytes(json.dumps(members, sort_keys=True).encode())
            products.append({
                "product_id": "base-2.6/" + freq + "/" + layer,
                "frequency": freq,
                "layer": layer,
                "content_digest": digest,
                "through_date": "2026-11-03",
                "members": members,
            })
            trees[(freq, layer)] = tree

    closures = []
    shared = out / "shared"
    cal_member = write_blob(shared, "common_reference_closure/dwd_trading_calendar/part.parquet", b"calendar")
    fin_member = write_blob(shared, "shared_companion_closure/dwd_financial_fact/part.parquet", b"financial")
    closures = [
        {"closure_id": "common_reference_closure", "content_digest": sha_bytes(json.dumps([cal_member], sort_keys=True).encode()), "members": [cal_member], "declared_dependents": ["base-2.6/1d/DWD", "base-2.6/5m/DWD"]},
        {"closure_id": "shared_companion_closure", "content_digest": sha_bytes(json.dumps([fin_member], sort_keys=True).encode()), "members": [fin_member], "declared_dependents": ["base-2.6/1d/DWD"]},
    ]

    release = assemble_release_set(products=products, closures=closures, release_id="base-2.6-20261103-synthetic-demo")
    json.dump(release, open(out / "RELEASE-SET.json", "w"), indent=1, sort_keys=True)
    step("release_set_assembled", {"identity": release["identity"][:24], "products": len(release["products"]), "closures": len(release["closures"])})

    # 4. resolve both frequencies and verify bytes
    for freq in ("1d", "5m"):
        resolution = resolve_frequency(release, freq)
        deps = binding_dependencies(resolution, freq)
        own = verify_members_on_disk(trees[(freq, "ODS")], resolution["ods"])
        own2 = verify_members_on_disk(trees[(freq, "DWD")], resolution["dwd"])
        step("resolve_" + freq, {"common_through": resolution["common_through_date"], "members_verified": own["members_verified"] + own2["members_verified"], "companion_required": deps["shared_companion_closure"]["required_for_frequency"]})
        assert_frequency_isolation(resolution["dwd"], freq)

    step("frequency_isolation_positive", "both lanes clean of foreign interval members")

    # 5. negative: foreign interval member inside a product
    bad = dict(products[0])
    bad["members"] = products[0]["members"] + [{"path": "x/interval_size=5m/part.parquet", "sha256": SHA_ZERO, "size_bytes": 1}]
    negative("foreign 5m member inside 1d product rejected", lambda: assert_frequency_isolation(bad, "1d"), "BASE26_FREQUENCY_FOREIGN_MEMBER_PRESENT")

    # 6. negative: byte substitution detected
    victim = trees[("1d", "ODS")] / "payload/dwd_security_bar/interval_size=1d/part-000000.parquet"
    original = victim.read_bytes()
    victim.write_bytes(b"tampered")
    negative("byte substitution detected", lambda: verify_members_on_disk(trees[("1d", "ODS")], products[0]), "BASE26_MEMBER_BYTES_CHANGED")
    victim.write_bytes(original)

    # 7. negative: undeclared frequency
    negative("undeclared frequency rejected", lambda: resolve_frequency(release, "1m"), "BASE26_FREQUENCY_DECLARATION_INVALID")

    finished = datetime.now(timezone.utc)
    log["started_utc"] = started.isoformat()
    log["finished_utc"] = finished.isoformat()
    failures = [t for t in log["negative_tests"] if t["result"] != "PASS"]
    log["result"] = "PASS" if not failures else "FAIL"
    json.dump(log, open(out / "demo-log.json", "w"), indent=1, sort_keys=True)
    print("RESULT:", log["result"], "- log at", out / "demo-log.json")
    return 0 if log["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
