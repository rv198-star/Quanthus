"""CN02 cron entry for the isolated daily sentiment study."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import quanthus

ADAPTER = "8cdab48908d4598dfbdd67fba252ede34f525334"
ADAPTER_CONFIG = "2af9b10badc0b8e9df68ccf19d5c4d9b1d9c0c059b8b61306aa9b07edb71169c"


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "day", "night", "seal"))
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    root = args.root.resolve()
    repo = root / "code"
    adapter = root / "adapter"
    if git(adapter, "rev-parse", "HEAD") != ADAPTER or git(adapter, "status", "--porcelain"):
        raise SystemExit("ADAPTER_REVISION_OR_TREE_MISMATCH")
    current = git(repo, "rev-parse", "HEAD")
    if current != (root / "CODE-REVISION").read_text().strip() or git(
        repo, "status", "--porcelain"
    ):
        raise SystemExit("EVALUATION_REVISION_OR_TREE_MISMATCH")
    quanthus.__path__.insert(0, str(adapter / "src/quanthus"))

    from quanthus.sentiment.daily_eval import Day, _atomic, digest, read
    from quanthus.sentiment.daily_eval import main as evaluate
    from quanthus.sentiment.evaluation_market import BJT

    provider = adapter / "config/decision-providers-primary-gemini.v2.json"
    if digest(provider) != ADAPTER_CONFIG:
        raise SystemExit("ADAPTER_CONFIG_MISMATCH")
    config = repo / "config/sentiment"
    if args.mode == "check":
        sys.argv = ["daily_eval", "check", "--config", str(config)]
        evaluate()
        return

    registration = root / "REGISTRATION.json"
    if not registration.is_file():
        print("WAIT_APPROVED_PREREGISTRATION")
        return
    approved = read(registration)
    preregistration = Path(approved["path"])
    if digest(preregistration) != approved["sha256"]:
        raise SystemExit("PREREGISTRATION_DIGEST_MISMATCH")
    now = datetime.now(BJT)
    key = "previous_session" if args.mode == "day" else "result_date"
    active = [row for row in approved["sessions"] if row[key] == now.date().isoformat()]
    if not active:
        print("OUTSIDE_REGISTERED_SESSIONS")
        return
    if len(active) != 1:
        raise SystemExit("AMBIGUOUS_REGISTERED_SESSION")
    selected = active[0]
    day = Day(
        date.fromisoformat(selected["previous_session"]),
        date.fromisoformat(selected["result_date"]),
    )
    if now >= day.opening:
        print("CUTOFF_REACHED")
        return
    site_path = root / "P10-INTERFACE.json"
    if not site_path.is_file():
        print("WAIT_P10_INTERFACE")
        return
    site = read(site_path)
    slots = {}
    for slot in ("day", "night"):
        lower, upper = day.bounds(slot)
        if upper > now:
            continue
        receipt = Path(site["ready_template"].format(result_date=day.result.isoformat(), slot=slot))
        if not receipt.is_file():
            continue
        row = read(receipt)
        if row[site["status_field"]] not in site["ready_statuses"]:
            continue
        owner = row[site["owner_field"]]
        owner_sha = row[site["sha_field"]]
        slots[slot] = {
            "start_exclusive": row[site["start_field"]],
            "end_inclusive": row[site["end_field"]],
            "owner_path": owner,
            "owner_sha256": owner_sha,
        }
    control = root / "control" / f"{day.result.isoformat()}-{args.mode}.json"
    control.parent.mkdir(exist_ok=True)
    _atomic(
        control,
        {
            **selected,
            "slots": slots,
            "preregistration_path": str(preregistration),
            "preregistration_sha256": approved["sha256"],
        },
    )
    if args.mode != "seal" and not slots:
        print("WAIT_P10_WINDOW")
        return
    sys.argv = [
        "daily_eval",
        args.mode,
        "--config",
        str(config),
        "--control",
        str(control),
        "--out",
        str(root / "sealed"),
        "--adapter",
        str(provider),
    ]
    try:
        evaluate()
    except BlockingIOError:
        print("ANOTHER_WINDOW_RUNNING")


if __name__ == "__main__":
    main()
