"""First-batch Prefect flows: #541 bounded reproduction plus platform drills.

The flow layer only delivers the versioned business entry and maps its result
through the three-layer idempotency contract. Business receipts stay the
authority; nothing here rewrites admission, PIT or business state.
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from prefect import flow, task
from prefect.states import Completed, Failed

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prefect_adapter import run_business_entry, send_alert

ROOT = Path(os.environ.get("PILOT_ROOT", "/srv/agentdock/scheduler-first-batch"))
STANDIN = ROOT / "adapter" / "standin_business.py"
REAL_ENTRY = ROOT / "adapter" / "factor541_entry.py"
EVIDENCE = ROOT / "evidence"


def utcnow():
    return datetime.now(timezone.utc)


@task
def deliver_standin(run_dir: str, market_date: str, extra: list) -> dict:
    verdict = run_business_entry(STANDIN, run_dir, market_date, extra)
    if verdict["state_type"] != "COMPLETED":
        if verdict["mapping"] == "REJECTED_DUPLICATE":
            return Failed(name="RejectedDuplicate", message=verdict["reason"])
        return Failed(message=verdict["reason"])
    if verdict.get("mapping") == "SKIPPED_IDEMPOTENT":
        return Completed(name="Skipped", message=verdict["reason"], data=verdict)
    return verdict


def factor541_verdict(run_dir: Path, result: dict) -> dict:
    receipt = run_dir / "receipt.safe.json"
    ready = run_dir / "READY"
    entry = run_dir.parent / "entry-result.json"
    if result["exit_code"] == 0 and receipt.exists() and ready.exists():
        return {
            "mapping": "SUCCESS",
            "state_type": "COMPLETED",
            "state_name": "Completed",
            "reason": "factor541 receipt and READY verified",
            "entry": entry.name,
        }
    if entry.exists():
        data = json.loads(entry.read_text())
        if not data.get("ready_exists") and result["exit_code"] == 0:
            return {
                "mapping": "FAILED",
                "state_type": "FAILED",
                "state_name": "Failed",
                "reason": "exit zero without READY",
            }
    return {
        "mapping": "FAILED",
        "state_type": "FAILED",
        "state_name": "Failed",
        "reason": f"factor541 entry failed: exit {result['exit_code']}",
    }


@task
def deliver_factor541(source: str, repo: str, output: str, utility: bool) -> dict:
    out = Path(output)
    receipt = out / "receipt.safe.json"
    ready = out / "READY"
    if receipt.exists() and ready.exists():
        return Completed(
            name="Skipped",
            message="same #541 output already complete with receipt/READY",
            data={"mapping": "SKIPPED_IDEMPOTENT", "output": output},
        )
    parent = out.parent
    parent.mkdir(parents=True, exist_ok=True)
    started = utcnow()
    argv = [
        sys.executable,
        str(REAL_ENTRY),
        "--source",
        source,
        "--repo",
        repo,
        "--output",
        output,
    ] + (["--utility"] if utility else [])
    proc = subprocess.run(argv, capture_output=True, text=True)
    result = {
        "exit_code": proc.returncode,
        "stdout_tail": proc.stdout[-500:],
        "stderr_tail": proc.stderr[-500:],
        "started_at": started.isoformat(),
        "finished_at": utcnow().isoformat(),
    }
    (parent / "flow-invocation.json").write_text(json.dumps(result, indent=2))
    verdict = factor541_verdict(out, result)
    if verdict["state_type"] != "COMPLETED":
        send_alert("factor541-failure", verdict["reason"], result, EVIDENCE / "factor541")
        raise RuntimeError(f"{verdict['mapping']}: {verdict['reason']}")
    return verdict


@flow(name="first-batch-daily")
def first_batch_flow(market_date: str, run_dir: str, extra: list | None = None) -> dict:
    return deliver_standin(run_dir, market_date, extra or [])


@flow(name="first-batch-backfill")
def first_batch_backfill(market_date: str, run_dir: str, extra: list | None = None) -> dict:
    return deliver_standin(run_dir, market_date, extra or [])


@flow(name="factor541-reproduction")
def factor541_flow(source: str, repo: str, output: str, utility: bool = True) -> dict:
    return deliver_factor541(source, repo, output, utility)


if __name__ == "__main__":
    first_batch_flow(*sys.argv[1:])
