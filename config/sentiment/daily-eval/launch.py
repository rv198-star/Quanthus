"""CN02 cron entry for the isolated daily sentiment study."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import quanthus

CATCHUP_GRACE = timedelta(minutes=10)

ADAPTER = "c5632f71ccbe8a947bee24436eae17551510611d"
ADAPTER_CONFIG = "54461d06edf1ce228ebbdf3a517c05ed7e59ff2cd5445e851e7de5d13f7a499a"


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def load_p10_slot(site, day, next_session, batch, start, end, seconds, *, whole=False):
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
        "--signal-date",
        day.previous.isoformat(),
        "--prev-trade-session",
        day.previous.isoformat(),
        "--next-trade-session",
        next_session,
        "--start-exclusive",
        start.isoformat(),
        "--end-inclusive",
        end.isoformat(),
        "--batch",
        batch,
        *site.get("producer_args", []),
        *(("--whole-window",) if whole else ()),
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
    if row["batch"] != batch:
        raise ValueError("P10_READY_BATCH_MISMATCH")
    expected = (
        Path(site["input_root"]) / day.result.isoformat() / row["batch"] / "P10-OWNER-RETURN.json"
    )
    if Path(row["owner_manifest"]) != expected:
        raise ValueError("P10_OWNER_RECEIPT_PATH_MISMATCH")
    return {
        "batch": batch,
        "start_exclusive": start.isoformat(),
        "end_inclusive": end.isoformat(),
        "owner_path": row["owner_manifest"],
        "owner_sha256": row["owner_manifest_sha256"],
    }


def select_session(active: list[dict[str, str]], current_day: str) -> dict[str, str]:
    """Choose the new result-day session when its input window has opened."""
    same_day = [row for row in active if row["previous_session"] == current_day]
    selected = (
        same_day[0] if len(same_day) == 1 else min(active, key=lambda row: row["result_date"])
    )
    if sum(row["result_date"] == selected["result_date"] for row in active) != 1:
        raise SystemExit("AMBIGUOUS_REGISTERED_SESSION")
    return selected


def result_day_catchup_due(root: Path, row: dict[str, str], now: datetime) -> bool:
    """Keep an unfinished 08:00 boundary ahead of the newly opened session."""
    result_day = date.fromisoformat(row["result_date"])
    boundary = datetime.combine(result_day, time(8), now.tzinfo)
    if now < boundary or now >= boundary + CATCHUP_GRACE:
        return False
    control = root / "control" / f"{row['result_date']}.json"
    if not control.is_file():
        return True
    try:
        slots = json.loads(control.read_text())["slots"].values()
    except (OSError, KeyError, TypeError, ValueError):
        return True
    boundary_iso = boundary.isoformat()
    return not any(slot.get("end_inclusive") == boundary_iso for slot in slots)


def should_skip_initial_prewindow(
    current_time: time, selected_result_date: str, first_result_date: str
) -> bool:
    return current_time < time(8) and selected_result_date == first_result_date


def should_skip_initial_seal(mode: str, current_day: str, first_result_date: str) -> bool:
    return mode == "seal" and current_day == first_result_date


def can_skip_closed_day(root: Path, sessions: list[dict[str, str]], current_day: str) -> bool:
    """Only skip gaps between registered trading days with no work for the date."""
    linked_dates = {
        row[key] for row in sessions for key in ("previous_session", "result_date", "next_session")
    }
    return (
        current_day not in linked_dates
        and any(row["previous_session"] < current_day < row["result_date"] for row in sessions)
        and not (root / "control" / f"{current_day}.json").exists()
        and not (root / "sealed" / current_day).exists()
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "day", "night", "rolling", "seal"))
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

    from quanthus.sentiment.daily_contract import activate_gate, interval_ends
    from quanthus.sentiment.daily_eval import Day, _atomic, digest, parse_clock, read
    from quanthus.sentiment.daily_eval import main as evaluate
    from quanthus.sentiment.evaluation_market import BJT

    provider = adapter / "config/decision-providers-three-model.v2.json"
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
    if not (root / "PRE-RUN.json").is_file():
        print("WAIT_REGISTERED_DEPLOYMENT")
        return
    pin = activate_gate(root, current, approved["sha256"])
    sentinel_path = Path(pin["sentinels_path"])
    read(sentinel_path, pin["sentinels_sha256"])
    now = datetime.now(BJT)
    current_day = now.date().isoformat()
    sessions = approved["sessions"]
    active = [
        row
        for row in sessions
        if (
            row["result_date"] == current_day
            if args.mode == "seal"
            else row["previous_session"] <= current_day <= row["result_date"]
            and datetime.combine(date.fromisoformat(row["previous_session"]), time(8), BJT)
            < now
            < datetime.combine(date.fromisoformat(row["result_date"]), time(9, 25), BJT)
        )
    ]
    if not active:
        if args.mode == "seal" and can_skip_closed_day(root, sessions, current_day):
            print("SEAL_MARKET_CLOSED")
            return
        print("OUTSIDE_REGISTERED_SESSIONS")
        return
    # At 08:00 both adjacent result days can have a window. Complete the
    # previous result day's boundary before selecting the newly opened session.
    catchup = [
        row
        for row in active
        if args.mode != "seal"
        and row["result_date"] == current_day
        and result_day_catchup_due(root, row, now)
    ]
    selected = catchup[0] if len(catchup) == 1 else select_session(active, current_day)
    if should_skip_initial_prewindow(
        now.time(), selected["result_date"], sessions[0]["result_date"]
    ):
        print("FIRST_FORMAL_SESSION_NOT_STARTED")
        return
    if should_skip_initial_seal(args.mode, current_day, sessions[0]["result_date"]):
        print("FIRST_FORMAL_SESSION_NOT_STARTED")
        return
    day = Day(
        date.fromisoformat(selected["previous_session"]),
        date.fromisoformat(selected["result_date"]),
    )
    if args.mode == "seal" and now < datetime.combine(day.result, time(9, 25), BJT):
        print("PROCESSING_WINDOW_OPEN")
        return
    site_path = root / "P10-INTERFACE.json"
    if not site_path.is_file():
        print("WAIT_P10_INTERFACE")
        return
    site = read(site_path)
    if site.get("window_contract") != "hourly-disjoint-v1":
        raise SystemExit("P10_HOURLY_INTERFACE_REQUIRED")
    folder = root / "sealed" / day.result.isoformat()
    if (folder / "PUBLICATION.json").exists():
        print("ALREADY_SEALED")
        return
    control_folder = root / "control"
    control_folder.mkdir(exist_ok=True)
    control = control_folder / f"{day.result.isoformat()}.json"
    slots = read(control)["slots"] if control.is_file() else {}
    opening_input, split = day.bounds("day")
    _, end = day.bounds("night")
    processing_end = datetime.combine(day.result, time(9, 25), BJT)
    if args.mode != "seal":
        last = max(
            (parse_clock(row["end_inclusive"]) for row in slots.values()), default=opening_input
        )
        for boundary in interval_ends(opening_input, split, end):
            if boundary <= last or boundary > now:
                continue
            batch = (
                "2230"
                if boundary == split
                else ("0800" if boundary == end else boundary.strftime("%Y%m%dT%H%M"))
            )
            budget = min(180, (processing_end - datetime.now(BJT)).total_seconds())
            if budget <= 1:
                break
            lower = last
            whole = False
            if now >= end and boundary != end:
                # The scheduled morning batch collects a missed span up to T 08:00.
                boundary, batch, lower, whole = (
                    end,
                    end.strftime("%Y%m%dT%H%M"),
                    opening_input,
                    True,
                )
            try:
                ready = load_p10_slot(
                    site, day, selected["next_session"], batch, lower, boundary, budget, whole=whole
                )
            except subprocess.TimeoutExpired:
                print("WAIT_P10_COMMAND_TIMEOUT")
                break
            if ready is None:
                print(f"WAIT_P10_WINDOW {batch}")
                break
            if whole:
                slots["recovery_day"] = dict(ready, segment="day", whole_window=True)
                slots["recovery_night"] = dict(ready, segment="night", whole_window=True)
                break
            name = "day" if batch == "2230" else "night" if batch == "0800" else batch
            segment = "day" if boundary <= split else "night"
            slots[name] = dict(ready, segment=segment, incremental=True)
            last = boundary
            if boundary == end:
                break
    _atomic(
        control,
        {
            **selected,
            "slots": slots,
            "preregistration_path": str(preregistration),
            "preregistration_sha256": approved["sha256"],
            "sentinels_path": str(sentinel_path),
            "sentinels_sha256": pin["sentinels_sha256"],
            "runtime_revision": current,
        },
    )
    if args.mode != "seal" and not slots:
        print("WAIT_P10_WINDOW")
        return
    sys.argv = [
        "daily_eval",
        "seal" if args.mode == "seal" else "rolling",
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
