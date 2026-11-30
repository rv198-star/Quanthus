"""Real business entry for the #541 first-batch reproduction on Prefect.

Prepares the frozen budget closure, verifies the eight input members byte by
byte, invokes the fixed runtime entry once, and verifies receipt/READY. The
adapter treats the produced receipts as the idempotency authority; nothing
here re-derives or relaxes the frozen contract.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXPECTED = {
    # filled by the manifest beside this script (inputs-manifest.json)
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--utility", action="store_true")
    parser.add_argument("--manifest", type=Path, default=None)
    args = parser.parse_args()

    manifest_path = args.manifest or Path(__file__).with_name("inputs-manifest.json")
    manifest = json.loads(manifest_path.read_text())
    members = manifest["members"]
    verification = []
    ok = True
    for member in members:
        path = args.source / member["path"]
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        digest = sha256_file(path) if exists else ""
        match = exists and size == member["size_bytes"] and digest == member["sha256"]
        ok = ok and match
        verification.append(
            {
                "path": member["path"],
                "exists": exists,
                "size_bytes": size,
                "sha256": digest,
                "expected_size": member["size_bytes"],
                "expected_sha256": member["sha256"],
                "match": match,
            }
        )
    evidence = {
        "schema": "quanthus.scheduler-first-batch.input-verification.v1",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "members": verification,
        "all_match": ok,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    (args.output.parent / "input-verification.json").write_text(json.dumps(evidence, indent=2))
    if not ok:
        print(
            json.dumps({"status": "INPUT_MEMBER_MISMATCH", "members": verification}),
            file=sys.stderr,
        )
        return 2

    now = datetime.now(timezone.utc)
    budget = {
        "purpose": "RETROSPECTIVE_RESEARCH_REVIEW_QUEUE_ONLY",
        "source_root": str(args.source.resolve()),
        "output": str(args.output.resolve()),
        "deadline": (now + timedelta(minutes=30)).isoformat(),
        "maximum_seconds": 1500,
        "rss_bytes": 2 * 1024**3,
        "minimum_free_bytes": 2 * 1024**3,
        "maximum_output_bytes": 512 * 1024**2,
        "new_source_requests": 0,
        "source_handoff_sha256": manifest["source_handoff_sha256"],
    }
    if args.utility:
        budget["utility_contract_sha256"] = manifest["utility_contract_sha256"]
    # The frozen budget binds the exact executable closure, computed from the
    # fixed runtime checkout itself.
    closure_proc = subprocess.run(
        [
            args.python,
            "-c",
            "import sys, json; sys.path.insert(0, sys.argv[1]); "
            "from quanthus.stage_learning.factor_slice import execution_members; "
            "from pathlib import Path; print(json.dumps(execution_members(Path(sys.argv[2]))))",
            str(args.repo / "src"),
            str(args.repo),
        ],
        capture_output=True,
        text=True,
    )
    if closure_proc.returncode != 0:
        print(
            json.dumps({"status": "CLOSURE_COMPUTE_FAILED", "stderr": closure_proc.stderr[-300:]}),
            file=sys.stderr,
        )
        return 2
    budget["code_and_config_members"] = json.loads(closure_proc.stdout)
    budget_path = args.output.parent / "budget.json"
    budget_path.write_text(json.dumps(budget, indent=2))

    env = dict(os.environ)
    env["PYTHONPATH"] = str(args.repo / "src") + os.pathsep + env.get("PYTHONPATH", "")
    started = time.monotonic()
    proc = subprocess.run(
        [
            args.python,
            "-m",
            "quanthus.stage_learning.factor_slice",
            "--source",
            str(args.source),
            "--repo",
            str(args.repo),
            "--output",
            str(args.output),
            "--budget",
            str(budget_path),
        ]
        + (["--utility"] if args.utility else []),
        capture_output=True,
        text=True,
        env=env,
    )
    elapsed = time.monotonic() - started
    ready = args.output / "READY"
    receipt = args.output / "receipt.safe.json"
    result = {
        "status": "COMPLETE"
        if proc.returncode == 0 and ready.exists() and receipt.exists()
        else "FAILED",
        "exit_code": proc.returncode,
        "elapsed_seconds": elapsed,
        "ready_exists": ready.exists(),
        "receipt_exists": receipt.exists(),
        "stdout_tail": proc.stdout[-600:],
        "stderr_tail": proc.stderr[-600:],
    }
    if receipt.exists():
        result["receipt_digest"] = sha256_file(receipt)
    if ready.exists():
        result["ready_content"] = json.loads(ready.read_text())
    (args.output.parent / "entry-result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, sort_keys=True)[:800])
    return 0 if result["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main())
