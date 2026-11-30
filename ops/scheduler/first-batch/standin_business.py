"""Stand-in business entry for scheduler pilot R2 platform tests.

Simulates the #724 chain entry contract ONLY for platform-mechanics testing:
flock single-writer per market date, persisted attempt budget, exit codes,
business timeliness/cutoff fields, and hold time. Not the real business chain;
admission conclusions are limited to this simulated contract.
"""

import argparse
import fcntl
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def now_utc():
    return datetime.now(timezone.utc)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_dir")
    p.add_argument("--market-date", required=True)
    p.add_argument("--hold-seconds", type=float, default=0.0)
    p.add_argument("--fail", action="store_true", help="always fail the stage")
    p.add_argument("--fail-once", action="store_true", help="fail first attempt only")
    p.add_argument("--cutoff", default=None, help="ISO business cutoff for timeliness record")
    p.add_argument(
        "--allocate-mb",
        type=int,
        default=0,
        help="commit this many MB of memory before finishing (cgroup drill only)",
    )
    p.add_argument(
        "--arrival", default=None, help="ISO input arrival/commit time for timeliness record"
    )
    args = p.parse_args()
    run = Path(args.run_dir).resolve()
    run.mkdir(parents=True, exist_ok=True)
    lock = (run / "chain.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        out = {"status": "DATE_WRITER_ALREADY_ACTIVE", "market_date": args.market_date}
        print(json.dumps(out, sort_keys=True))
        (run / "standin-concurrent-refusal.json").write_text(
            json.dumps({"outcome": out, "observed_at": now_utc().isoformat()}, indent=2)
        )
        return 0  # mirrors the real chain contract: exit 0, status carries the refusal
    state_path = run / "state.json"
    state = (
        json.loads(state_path.read_text())
        if state_path.exists()
        else {"attempts": 0, "failed_once": False}
    )
    state["attempts"] += 1
    state_path.write_text(json.dumps(state))
    if args.hold_seconds:
        time.sleep(args.hold_seconds)
    if args.allocate_mb > 0:
        chunks = []
        total = max(1, args.allocate_mb // 16)
        for _i in range(total):
            chunks.append(bytearray(16 * 1024 * 1024))
            time.sleep(0.2)
        (run / "allocation-committed.json").write_text(
            json.dumps({"allocated_mb": args.allocate_mb, "chunks": len(chunks)})
        )
        del chunks
    if args.fail or (args.fail_once and state["attempts"] == 1):
        state["failed_once"] = True
        state_path.write_text(json.dumps(state))
        alert = {
            "market_date": args.market_date,
            "observed_at": now_utc().isoformat(),
            "recipient_role": "P10 data-line Owner",
            "attempts": state["attempts"],
        }
        if state["attempts"] >= 3 or args.fail:
            (run / "cutoff-alert.json").write_text(json.dumps(alert, indent=2))
        print(
            json.dumps(
                {"status": "HELD", "reason": "stage failure", "attempts": state["attempts"]},
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1
    cutoff = args.cutoff and datetime.fromisoformat(args.cutoff)
    arrival = args.arrival and datetime.fromisoformat(args.arrival)
    finished = now_utc()
    timeliness = None
    if cutoff and arrival:
        timeliness = "ON_TIME" if arrival <= cutoff else "LATE"
    receipt = {
        "status": "COMPLETE",
        "market_date": args.market_date,
        "timeliness": timeliness,
        "cutoff": args.cutoff,
        "arrival": args.arrival,
        "attempts": state["attempts"],
        "finished_at": finished.isoformat(),
        "simulated_contract": True,
    }
    (run / "standin-receipt.json").write_text(json.dumps(receipt, indent=2))
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
