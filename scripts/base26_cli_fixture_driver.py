"""R3 fixture preparation driver for the real base_build.py CLI run (test-only).

Builds the same synthetic fixture chain the lane tests use, but as a plain
script (no pytest).  Writes inputs/ (packages), jobs/ (job+contract JSONs for
freeze/prepare-period/materialize in default, single-lane and dual-lane form)
and a MANIFEST.json recording identities.  Read-only enforcement for the
actual CLI run comes from the kernel (:ro bind mounts), not from this script.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pyarrow  # noqa: F401


class MonkeyPatchShim:
    """Minimal stand-in for pytest's monkeypatch: setattr only, no undo needed
    inside a short-lived preparation process."""

    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        self._undo.append((target, name, getattr(target, name)))
        setattr(target, name, value)


def main(outdir: str) -> None:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    tmp_path = out / "scratch"
    tmp_path.mkdir(exist_ok=True)

    from tests.base_build_full_fixture import source_pair, standard_next_inputs
    from tests.unit.test_base24_ods_image import source_closure as sc_fn
    from tests.unit.test_native5m_daily_source import original as orig_fn
    from quanthus.pipelines.securities_warehouse.base_build_freeze import freeze
    from quanthus.pipelines.securities_warehouse.base_build_inputs import canonical, identity
    from quanthus.pipelines.securities_warehouse.base_build_profile import delivery_contract
    from quanthus.pipelines.securities_warehouse.base26_frequency import frequency_view

    monkeypatch = MonkeyPatchShim()
    (tmp_path / "sc").mkdir(exist_ok=True)
    (tmp_path / "nat").mkdir(exist_ok=True)
    source_closure = sc_fn.__wrapped__(tmp_path / "sc")
    original = orig_fn.__wrapped__(tmp_path / "nat", day="2026-10-08")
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

    inputs_dir = out / "inputs"
    jobs_dir = out / "jobs"
    inputs_dir.mkdir(exist_ok=True)
    jobs_dir.mkdir(exist_ok=True)

    # relocate the input packages into a stable layout the CLI can mount ro
    import shutil
    final_roots = {}
    for sid, path in sorted(roots.items()):
        target = inputs_dir / sid
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(path, target)
        final_roots[sid] = str(target)

    frozen = freeze(selection, final_roots)
    sel_path = jobs_dir / "selection.json"
    roots_path = jobs_dir / "roots.json"
    frozen_path = jobs_dir / "frozen.json"
    sel_path.write_bytes(canonical(selection) + b"\n")
    roots_path.write_text(json.dumps(final_roots, indent=1, sort_keys=True) + "\n")
    frozen_path.write_bytes(canonical(frozen) + b"\n")

    c = delivery_contract(
        json.loads(Path("config/pipelines/base24-delivery.v1.json").read_bytes()),
        version="2.6", predecessor_version="2.5", through="2026-10-13",
    )
    contract_path = jobs_dir / "contract.json"
    contract_path.write_bytes(canonical(c) + b"\n")

    # inputs must be verified to construct views bound to the real identity
    from quanthus.pipelines.securities_warehouse.base_build_period import VerifiedInputs
    inputs = VerifiedInputs.verify(json.loads(frozen_path.read_bytes()), final_roots)

    limits_dict = {
        "batch_rows": 16384, "memory_bytes": 2**31, "temp_bytes": 2**31,
        "allocated_bytes": 6 * 2**30, "free_floor_bytes": 2 * 2**30,
        "rss_bytes": 4 * 2**30, "wall_seconds": 1800,
    }

    def job(work_root, extra=None):
        base = {
            "contract": "p10-standard-base-build-job-v1",
            "builder_revision": os.environ.get("FIXTURE_CODE_REVISION", "a" * 40),
            "selection": str(sel_path),
            "frozen": str(frozen_path),
            "roots": str(roots_path),
            "work_root": str(work_root),
            "environment_lock": os.environ.get("FIXTURE_ENV_LOCK", str(Path("ops/data/base-build-environment.v1.json").resolve())),
            "wheelhouse": os.environ.get("FIXTURE_WHEELHOUSE", "/wheelhouse"),
            "source_evidence_id": configuration["source_evidence_id"],
            "calendar_reference": configuration["calendar_reference"],
            "closed_days": configuration["closed_days"],
            "limits": limits_dict,
        }
        if extra:
            base.update(extra)
        return base

    # NOTE: builder_revision must equal the checkout HEAD at run time; the
    # caller substitutes HEAD before writing final job files.
    head = os.environ.get("CHECKOUT_HEAD")
    if not head:
        raise SystemExit("CHECKOUT_HEAD env required (exact pinned revision)")
    views = {f: frequency_view(selection, f, verified_input_identity=inputs.verified_identity) for f in ("1d", "5m")}

    def write_job(name, extra=None):
        j = job(jobs_dir / ("work-" + name), extra)
        j["builder_revision"] = head
        (jobs_dir / ("job-" + name + ".json")).write_text(json.dumps(j, indent=1, sort_keys=True) + "\n")
        return j

    write_job("default")
    write_job("lane-1d", {"frequency_scope": {"frequency": "1d", "view": views["1d"]}})

    # dual form requires a classification; tests/test_base26_lane_materialize's
    # helper is fixture-scoped - reimplement the same shape here for the closure.
    entries = []
    for sid, package in sorted(frozen["content"]["packages"].items()):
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
    classification = {
        "kind": "p10-base26-ods-member-classification-v1",
        "source_manifest": "fixture-cli",
        "entries": entries,
    }
    write_job("lane-dual", {"frequency_scope": {"frequencies": ["1d", "5m"], "views": views, "ods_classification": classification}})

    manifest = {
        "selection_sha256": "sha256:" + __import__("hashlib").sha256(sel_path.read_bytes()).hexdigest(),
        "frozen_sha256": "sha256:" + __import__("hashlib").sha256(frozen_path.read_bytes()).hexdigest(),
        "frozen_identity": frozen["identity"],
        "verified_input_identity": inputs.verified_identity,
        "contract_sha256": "sha256:" + __import__("hashlib").sha256(contract_path.read_bytes()).hexdigest(),
        "builder_revision": head,
        "jobs": ["default", "lane-1d", "lane-dual"],
        "note": "inputs/ trees must be mounted kernel-read-only for the real CLI run",
    }
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/work/fixture-cli")

