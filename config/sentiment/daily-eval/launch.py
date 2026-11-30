"""CN02 cron entry for the isolated daily sentiment study."""

from __future__ import annotations

import argparse
import json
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


def load_p10_slot(site, day, slot, start, end, seconds):
    p10_code = Path(site["p10_code"])
    if git(p10_code, "rev-parse", "HEAD") != site["p10_revision"]:
        raise ValueError("P10_CODE_REVISION_MISMATCH")
    command = [
        "/usr/bin/python3",
        "-B",
        "-m",
        "quanthus.forward_news_window",
        "--result-date",
        day.result.isoformat(),
        "--start-exclusive",
        start.isoformat(),
        "--end-inclusive",
        end.isoformat(),
        "--batch",
        {"day": "2230", "night": "0800"}[slot],
        *site.get("producer_args", []),
    ]
    # The producer reads its existing archives and does not inherit gateway credentials.
    producer_env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG") if k in os.environ}
    producer_env["PYTHONPATH"] = str(p10_code / "src")
    proc = subprocess.run(
        command,
        cwd=p10_code,
        env=producer_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=seconds,
    )
    if proc.returncode == 75:
        return None
    if proc.returncode:
        raise ValueError(f"P10_PRODUCER_FAILED_{proc.returncode}")
    row = json.loads(proc.stdout)
    if row["status"] != "ready" or row["result_date"] != day.result.isoformat():
        raise ValueError("P10_READY_RECEIPT_MISMATCH")
    if row["batch"] != {"day": "2230", "night": "0800"}[slot]:
        raise ValueError("P10_READY_BATCH_MISMATCH")
    expected = (
        Path(site["input_root"]) / day.result.isoformat() / row["batch"] / "P10-OWNER-RETURN.json"
    )
    if Path(row["owner_manifest"]) != expected:
        raise ValueError("P10_OWNER_RECEIPT_PATH_MISMATCH")
    return {
        "start_exclusive": start.isoformat(),
        "end_inclusive": end.isoformat(),
        "owner_path": row["owner_manifest"],
        "owner_sha256": row["owner_manifest_sha256"],
    }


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
    control_folder = root / "control"
    day_snapshot = control_folder / f"{day.result.isoformat()}-day.json"
    night_snapshot = control_folder / f"{day.result.isoformat()}-night.json"
    source_snapshot = night_snapshot if night_snapshot.is_file() else day_snapshot
    slots = read(source_snapshot)["slots"] if source_snapshot.is_file() else {}
    if args.mode != "seal":
        wanted = "day" if args.mode == "day" else "night"
        lower, upper = day.bounds(wanted)
        if wanted not in slots and now >= upper:
            if wanted == "night" and "day" not in slots:
                lower = day.bounds("day")[0]
            budget = min(180, (day.opening - now).total_seconds() - 35)
            if budget > 1:
                try:
                    ready = load_p10_slot(site, day, wanted, lower, upper, budget)
                except subprocess.TimeoutExpired:
                    print("WAIT_P10_COMMAND_TIMEOUT")
                    return
                if ready:
                    slots[wanted] = ready
                    if wanted == "night" and "day" not in slots:
                        slots["day"] = dict(ready, whole_window=True)
                        slots["night"] = dict(ready, whole_window=True)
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
