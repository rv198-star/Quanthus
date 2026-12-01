"""Prefect first-batch adapter layer (Quanthus scheduler migration).

Versioned pilot infrastructure implementing the migration plan's adapter
contract on top of Prefect 3.9.5 OSS:

1. three-layer idempotency with distinct success/skipped/rejected mapping,
2. pool/queue-level stop-intake and full-pool cleanup drill,
3. Submitting/Running worker-zombie detection with auto disposal and alert,
4. alert delivery through a loopback webhook sink plus durable receipt files.

Business receipts remain the authority for data admission and idempotency;
the platform layer only records delivery, queueing, attempts, terminal state
and alert linkage.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PILOT_ROOT = Path(os.environ.get("PILOT_ROOT", "/srv/agentdock/scheduler-first-batch"))
API = os.environ.get("PREFECT_API_URL", "http://127.0.0.1:4200/api")
ALERT_SINK = os.environ.get("PILOT_ALERT_SINK", "http://127.0.0.1:4299/alert")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def api_request(path: str, body: dict | None = None, method: str = "POST", timeout: int = 10):
    data = json.dumps(body if body is not None else {}).encode() if body is not None else None
    req = urllib.request.Request(
        f"{API}/{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    raw = urllib.request.urlopen(req, timeout=timeout).read()
    return json.loads(raw) if raw else {}


def flow_runs(state_types: list[str] | None = None, limit: int = 50) -> list[dict]:
    body: dict[str, Any] = {"sort": "START_TIME_DESC", "limit": limit}
    if state_types:
        body["flow_runs"] = {"state": {"type": {"any_": state_types}}}
    return api_request("flow_runs/filter", body)


def deployments() -> list[dict]:
    return api_request("deployments/filter", {})


def send_alert(kind: str, subject: str, detail: dict, evidence_dir: Path) -> dict:
    """Deliver one alert through the loopback webhook sink and persist the receipt."""
    alert = {
        "schema": "quanthus.scheduler-first-batch.alert.v1",
        "kind": kind,
        "subject": subject,
        "detail": detail,
        "sent_at": utcnow().isoformat(),
        "recipient_role": "P10 data-line Owner",
    }
    delivered = False
    error = None
    try:
        req = urllib.request.Request(
            ALERT_SINK,
            data=json.dumps(alert).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        resp = urllib.request.urlopen(req, timeout=5)
        delivered = 200 <= resp.status < 300
    except Exception as exc:  # delivery failure must be visible, never silent
        error = str(exc)
    alert["delivery"] = {
        "sink": ALERT_SINK,
        "delivered": delivered,
        "error": error,
        "recorded_at": utcnow().isoformat(),
    }
    evidence_dir.mkdir(parents=True, exist_ok=True)
    name = f"alert-{kind}-{utcnow().strftime('%Y%m%dT%H%M%S%f')}.json"
    (evidence_dir / name).write_text(json.dumps(alert, indent=2))
    return alert


# ---------------------------------------------------------------------------
# Layer 1-3 idempotency
# ---------------------------------------------------------------------------


def business_key(flow_name: str, market_date: str, input_digest: str) -> str:
    return f"{flow_name}:{market_date}:{input_digest[:16]}"


def platform_idempotency_key(flow_name: str, market_date: str, input_digest: str) -> str:
    return business_key(flow_name, market_date, input_digest)


def completed_receipt(run_dir: Path) -> dict | None:
    receipt = run_dir / "standin-receipt.json"
    if receipt.exists():
        try:
            data = json.loads(receipt.read_text())
        except (OSError, ValueError):
            return None
        if data.get("status") == "COMPLETE":
            return data
    return None


def refusal_receipt(run_dir: Path) -> dict | None:
    refusal = run_dir / "standin-concurrent-refusal.json"
    if refusal.exists() and not completed_receipt(run_dir):
        try:
            return json.loads(refusal.read_text())
        except (OSError, ValueError):
            return {"outcome": {"status": "DATE_WRITER_ALREADY_ACTIVE"}}
    return None


def classify_business_outcome(run_dir: Path, exit_code: int) -> dict:
    """Map the business result onto one distinct platform-level outcome."""
    refusal = refusal_receipt(run_dir)
    if refusal is not None:
        return {
            "mapping": "REJECTED_DUPLICATE",
            "state_type": "FAILED",
            "state_name": "RejectedDuplicate",
            "reason": "concurrent duplicate refused by the business lock",
        }
    receipt = completed_receipt(run_dir)
    if receipt is not None and exit_code == 0:
        return {
            "mapping": "SUCCESS",
            "state_type": "COMPLETED",
            "state_name": "Completed",
            "reason": "business receipt complete",
            "receipt": receipt,
        }
    if receipt is not None and exit_code != 0:
        return {
            "mapping": "REJECTED_CONFLICT",
            "state_type": "FAILED",
            "state_name": "RejectedConflict",
            "reason": "exit nonzero while a complete receipt exists",
        }
    if exit_code != 0:
        return {
            "mapping": "FAILED",
            "state_type": "FAILED",
            "state_name": "Failed",
            "reason": f"business entry exited {exit_code}",
        }
    return {
        "mapping": "FAILED",
        "state_type": "FAILED",
        "state_name": "Failed",
        "reason": "exit zero without a complete business receipt",
    }


def run_business_entry(standin: Path, run_dir: str, market_date: str, extra: list[str]) -> dict:
    """Layer 2+3: completed-key short-circuit, then execute and classify."""
    out = Path(run_dir)
    existing = completed_receipt(out)
    if existing is not None and "--force" not in extra:
        return {
            "exit_code": 0,
            "mapping": "SKIPPED_IDEMPOTENT",
            "state_type": "COMPLETED",
            "state_name": "Skipped",
            "reason": "same business key already complete; adapter short-circuit",
            "receipt": existing,
        }
    started = utcnow()
    proc = subprocess.run(
        [sys.executable, str(standin), run_dir, "--market-date", market_date, *extra],
        capture_output=True,
        text=True,
    )
    record = {
        "run_dir": run_dir,
        "market_date": market_date,
        "started_at": started.isoformat(),
        "finished_at": utcnow().isoformat(),
        "exit_code": proc.returncode,
        "stdout_tail": proc.stdout[-600:],
        "stderr_tail": proc.stderr[-400:],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "adapter-record.json").write_text(json.dumps(record, indent=2))
    verdict = classify_business_outcome(out, proc.returncode)
    verdict["adapter_record"] = record
    return verdict


# ---------------------------------------------------------------------------
# Stop-intake and full-pool cleanup (B3)
# ---------------------------------------------------------------------------


def pause_deployments(names: list[str] | None = None) -> list[dict]:
    results = []
    for dep in deployments():
        if names and dep["name"] not in names:
            continue
        api_request(f"deployments/{dep['id']}", {"paused": True}, method="PATCH")
        results.append({"deployment": dep["name"], "paused": True})
    return results


def resume_deployments(names: list[str] | None = None) -> list[dict]:
    results = []
    for dep in deployments():
        if names and dep["name"] not in names:
            continue
        api_request(f"deployments/{dep['id']}", {"paused": False}, method="PATCH")
        results.append({"deployment": dep["name"], "paused": False})
    return results


ACTIVE_TYPES = ["SCHEDULED", "PENDING", "RUNNING", "CANCELLING", "PAUSED"]
CANCELABLE_TYPES = ["SCHEDULED", "PENDING"]


def cancel_run(run_id: str, message: str) -> dict:
    body = {"state": {"type": "CANCELLED", "name": "Cancelled", "message": message}}
    return api_request(f"flow_runs/{run_id}/set_state", body)


def full_pool_cleanup(evidence_dir: Path, message: str = "first-batch stop-intake cleanup") -> dict:
    """Cancel every non-terminal run in the pool and verify zero activity."""
    timeline = []
    runs = flow_runs(ACTIVE_TYPES, limit=100)
    for run in runs:
        if run["state_type"] in CANCELABLE_TYPES:
            resp = cancel_run(run["id"], message)
            timeline.append(
                {
                    "run": run["name"],
                    "was": run["state_type"],
                    "action": "cancel",
                    "result": resp.get("status"),
                    "at": utcnow().isoformat(),
                }
            )
        else:
            timeline.append(
                {
                    "run": run["name"],
                    "was": run["state_type"],
                    "action": "leave-in-flight-for-drain",
                    "at": utcnow().isoformat(),
                }
            )
    deadline = time.monotonic() + 120
    remaining = []
    while time.monotonic() < deadline:
        remaining = flow_runs(ACTIVE_TYPES, limit=100)
        if not remaining:
            break
        time.sleep(2)
    result = {
        "timeline": timeline,
        "zero_activity": not remaining,
        "remaining": [{"name": r["name"], "state": r["state_type"]} for r in remaining],
        "verified_at": utcnow().isoformat(),
    }
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "pool-cleanup.json").write_text(json.dumps(result, indent=2))
    return result


# ---------------------------------------------------------------------------
# Worker-zombie watchdog (B4)
# ---------------------------------------------------------------------------


def workers(pool: str) -> list[dict]:
    try:
        return api_request(f"work_pools/{pool}/workers/filter", {})
    except Exception:
        return []


def watchdog_once(
    pool: str,
    pending_grace_s: float,
    running_grace_s: float,
    evidence_dir: Path,
    alert: bool = True,
) -> dict:
    """Detect zombie runs: PENDING/Submitting or RUNNING beyond grace without progress.

    A run counts as zombie when no worker heartbeats at all, or when the run
    has stayed in its non-terminal state beyond the grace window while the
    worker that should own it is gone. Auto disposal: mark the run CRASHED so
    it never silently lingers, then alert with the business-lock evidence.
    """
    now = utcnow()
    live_workers = workers(pool)
    findings = []
    disposals = []
    alerted_path = evidence_dir / "watchdog-alerted.json"
    try:
        # entries are (kind, run-id) pairs; legacy plain run names are kept as
        # legacy-kind entries so they never collide with UUID-keyed dedupe
        alerted = set(
            tuple(e) if isinstance(e, list) else ("legacy", e)
            for e in json.loads(alerted_path.read_text())
        )
    except Exception:
        alerted = set()
    for run in flow_runs(["PENDING", "RUNNING", "SCHEDULED"], limit=100):
        state = run.get("state") or {}
        updated = state.get("timestamp") or run.get("updated") or run.get("created")
        try:
            last_change = datetime.fromisoformat(updated.replace("Z", "+00:00"))
        except Exception:
            last_change = now
        age = (now - last_change).total_seconds()
        grace = running_grace_s if run["state_type"] == "RUNNING" else pending_grace_s
        zombie = age > grace
        if not live_workers:
            zombie = True
        if not zombie:
            continue
        finding = {
            "run": run["name"],
            "run_id": run["id"],
            "state": run["state_type"],
            "age_seconds": age,
            "live_workers": len(live_workers),
        }
        findings.append(finding)
        body = {
            "state": {
                "type": "CRASHED",
                "name": "Crashed",
                "message": "watchdog: zombie run auto-disposed (worker loss or no progress)",
            }
        }
        try:
            resp = api_request(f"flow_runs/{run['id']}/set_state", body)
            finding["disposal"] = resp.get("status")
            disposals.append(finding)
        except Exception as exc:
            finding["disposal"] = f"error: {exc}"
    # Consistency audit: terminal CRASHED/FAILED runs whose parameters carry a
    # run_dir holding a completed business receipt. The orphan runner finished
    # the business work after the platform gave up on the run - exactly the
    # mismatch a rollback or re-trigger must not silently inherit.
    inconsistencies = []
    crash_losses = []
    for run in flow_runs(["CRASHED", "FAILED"], limit=25):
        params = run.get("parameters") or {}
        run_dir = params.get("run_dir")
        if not run_dir:
            continue
        rd = Path(run_dir)
        receipt = rd / "standin-receipt.json"
        if receipt.exists():
            item = {
                "run": run["name"],
                "run_id": run["id"],
                "state": run["state_type"],
                "run_dir": run_dir,
                "orphan_receipt": True,
            }
            if ("orphan", run["id"]) not in alerted:
                inconsistencies.append(item)
                findings.append({**item, "age_seconds": 0.0, "disposal": "consistency-alert-only"})
                alerted.add(("orphan", run["id"]))
            continue
        # Crash-loss audit: business demonstrably started (attempts recorded or
        # the lock file exists) yet ended without any terminal business artifact -
        # no receipt, no refusal and no business self-failure alert. That shape
        # means the business entry was terminated externally (OOM/kill) and the
        # platform terminal state must not be read as a business decision.
        started = (rd / "state.json").exists() or (rd / "chain.lock").exists()
        refusal = (rd / "standin-concurrent-refusal.json").exists()
        self_failure = (rd / "cutoff-alert.json").exists()
        if started and not receipt.exists() and not refusal and not self_failure:
            item = {
                "run": run["name"],
                "run_id": run["id"],
                "state": run["state_type"],
                "run_dir": run_dir,
                "crash_loss": True,
            }
            if ("crash-loss", run["id"]) not in alerted:
                crash_losses.append(item)
                findings.append(
                    {**item, "age_seconds": 0.0, "disposal": "crash-loss-consistency-alert-only"}
                )
                alerted.add(("crash-loss", run["id"]))
    report = {
        "checked_at": now.isoformat(),
        "pool": pool,
        "live_workers": [w.get("name") for w in live_workers],
        "findings": findings,
        "disposed": len(disposals),
        "crashed_with_orphan_receipt": inconsistencies,
        "crash_loss_without_receipt": crash_losses,
    }
    evidence_dir.mkdir(parents=True, exist_ok=True)
    # Only findings earn a durable report; routine checks overwrite one heartbeat.
    if findings:
        (evidence_dir / f"watchdog-{now.strftime('%Y%m%dT%H%M%S%f')}.json").write_text(
            json.dumps(report, indent=2)
        )
    (evidence_dir / "watchdog-heartbeat.json").write_text(json.dumps(report, indent=2))
    if (disposals or inconsistencies or crash_losses) and alert:
        send_alert(
            "worker-zombie",
            f"{len(disposals)} zombie run(s) auto-disposed, {len(inconsistencies)} orphan-receipt, "
            f"{len(crash_losses)} crash-loss inconsistency(ies)",
            report,
            evidence_dir,
        )
    with contextlib.suppress(Exception):
        alerted_path.write_text(json.dumps(sorted(list(e) for e in alerted)))
    return report


def watchdog_loop(
    pool: str,
    pending_grace_s: float,
    running_grace_s: float,
    evidence_dir: Path,
    interval_s: float = 5.0,
) -> None:
    while True:
        try:
            watchdog_once(pool, pending_grace_s, running_grace_s, evidence_dir)
        except Exception as exc:
            send_alert("watchdog-error", str(exc), {"pool": pool}, evidence_dir)
        time.sleep(interval_s)


# ---------------------------------------------------------------------------
# Alert sink (B7 evidence of actual delivery)
# ---------------------------------------------------------------------------

SINK_PAGE = """<!doctype html><title>alert sink</title><pre>loopback alert sink</pre>"""


def run_alert_sink(port: int, spool: Path) -> None:
    """Minimal loopback webhook sink recording every delivered alert."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    spool.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            if self.path == "/alert":
                name = f"delivered-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}.json"
                (spool / name).write_bytes(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *args):
            pass

    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sink")
    wl = sub.add_parser("watchdog")
    wl.add_argument("--pool", default="first-batch-pool")
    wl.add_argument("--pending-grace", type=float, default=30.0)
    wl.add_argument("--running-grace", type=float, default=60.0)
    wl.add_argument("--interval", type=float, default=5.0)
    cl = sub.add_parser("cleanup")
    cl.add_argument("--evidence", required=True)
    args = parser.parse_args()
    evidence = PILOT_ROOT / "evidence"
    if args.cmd == "sink":
        run_alert_sink(4299, evidence / "alert-spool")
    elif args.cmd == "watchdog":
        watchdog_loop(
            args.pool, args.pending_grace, args.running_grace, evidence / "watchdog", args.interval
        )
    elif args.cmd == "cleanup":
        print(json.dumps(full_pool_cleanup(Path(args.evidence)), indent=2))


if __name__ == "__main__":
    main()
