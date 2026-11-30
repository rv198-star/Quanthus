"""Read-only prospective sentiment evaluation on a fixed P10 news cohort."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic, sleep
from typing import Any

from quanthus.decision_api import (
    ChoiceAnswer,
    ChoiceOption,
    ChoiceQuestion,
    DecisionError,
    DecisionRequest,
    PredicateQuestion,
    ScoreAnswer,
    ScoreLevel,
    ScoreQuestion,
    request_digest,
)
from quanthus.decision_api.backends import parse_openai_ga_response

from .decisions import PublicCase, batch_request
from .evaluation import freeze_json
from .evaluation_market import BJT
from .evaluation_r1 import entry_request, materiality_level
from .evaluation_r1b import after_entry, from_joint, from_split, select_brief
from .runtime import ACTUAL, run
from .shadow_input import load_shadow
from .trees import Policy

MODEL = "google/gemini-decision-1"
VERSIONS = ("v2.6.13", "v2.6.14", "v2.6.15")
R0_SHA = "c1224dd42f5b3da5e2040cb92c692238c5a24e3051caac49654d6cdfaeb35fab"
R1B_SHA = "096c213e1bbcb2aa41aed33ece35b543d5dd4eb7327650be6d741ab126974cc2"
MOVES = re.compile(r"(?:涨超|跌超|上涨|下跌|涨|跌)\s*[+-]?\d+(?:[.．]\d+)?\s*[%％]")
BATCHES = ("day", "night")
# Reserve 30 seconds before the strict opening cutoff for the on-disk seal.
SEAL_RESERVE = timedelta(seconds=30)


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def read(path: Path, expected: str | None = None) -> Any:
    blob = path.read_bytes()
    if expected is not None and sha256(blob).hexdigest() != expected:
        raise ValueError(f"EVIDENCE_SHA256_MISMATCH:{path.name}")
    return json.loads(blob)


def wire(request: DecisionRequest) -> DecisionRequest:
    return replace(
        request,
        questions=tuple(
            replace(atom, name=atom.name.replace(".", "_")) if atom.name else atom
            for atom in request.questions
        ),
    )


def _r0_atoms(path: Path) -> tuple[Any, ...]:
    atoms = []
    for item in read(path, R0_SHA):
        text, name = item["instructions"], item["name"]
        if item["type"] == "predicate":
            atoms.append(PredicateQuestion(text, name))
        elif item["type"] == "choice":
            atoms.append(
                ChoiceQuestion(text, tuple(ChoiceOption(**opt) for opt in item["choices"]), name)
            )
        else:
            atoms.append(
                ScoreQuestion(text, tuple(ScoreLevel(**level) for level in item["levels"]), name)
            )
    return tuple(atoms)


def request_for(text: str, config: Path) -> DecisionRequest:
    request = batch_request(
        MODEL,
        (PublicCase("news", MOVES.sub("[行情涨跌幅略]", text), ("未指定",), known_material=()),),
    )
    return replace(request, questions=_r0_atoms(config / "daily-eval/r0-questions.json"))


def verify_versions(config: Path) -> dict[str, str]:
    candidates = read(config / "daily-eval/r1b-candidates.json", R1B_SHA)["candidates"]
    hashes = {"v2.6.13": R0_SHA}
    for row in candidates:
        policy = config.parents[1] / row["configuration"]
        read(policy, row["configuration_sha256"])
        module = config.parents[1] / "src/quanthus/sentiment/evaluation_r1b.py"
        if digest(module) != row["runner_sha256"]:
            raise ValueError("FROZEN_CANDIDATE_SOURCE_MISMATCH")
        hashes[row["version"]] = row["configuration_sha256"]
    legacy = config / "dag.v2.6.json"
    baseline = read(config / "daily-eval/v2.6.13.json")
    read(legacy, baseline["policy_sha256"])
    read(config / "daily-eval/r0-questions.json", R0_SHA)
    return hashes


@dataclass(frozen=True)
class Day:
    previous: date
    result: date

    @property
    def opening(self) -> datetime:
        return datetime.combine(self.result, time(9, 30), BJT)

    def bounds(self, slot: str) -> tuple[datetime, datetime]:
        split = datetime.combine(self.previous, time(22, 30), BJT)
        if slot == "day":
            return datetime.combine(self.previous, time(8), BJT), split
        return split, datetime.combine(self.result, time(8), BJT)


def parse_clock(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return value.astimezone(BJT)


def _atomic(path: Path, value: Any) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    freeze_json(tmp, value)
    os.replace(tmp, path)


def load_slot(control: Path, day: Day, slot: str, now: datetime) -> dict[str, Any]:
    descriptor = read(control)
    sources = descriptor["slots"][slot]
    owner_path = Path(sources["owner_path"])
    if not owner_path.is_absolute():
        raise ValueError("P10_OWNER_PATH_NOT_ABSOLUTE")
    owner_sha = sources["owner_sha256"]
    owner = read(owner_path, owner_sha)
    lower, upper = day.bounds(slot)
    expected = (
        (day.bounds("day")[0], day.bounds("night")[1])
        if sources.get("whole_window")
        else (lower, upper)
    )
    metadata = owner["window"]
    if (
        (parse_clock(metadata["start_exclusive"]), parse_clock(metadata["end_inclusive"]))
        != expected
        or (parse_clock(sources["start_exclusive"]), parse_clock(sources["end_inclusive"]))
        != expected
        or metadata["prev_trade_session"] != day.previous.isoformat()
        or metadata["result_date"] != day.result.isoformat()
        or (
            descriptor.get("next_session")
            and metadata["next_trade_session"] != descriptor["next_session"]
        )
    ):
        raise ValueError("P10_WINDOW_MISMATCH")
    package = load_shadow(owner_path, owner_sha, day.result.isoformat())
    if date.fromisoformat(package["signal_date"]) != day.previous:
        raise ValueError("P10_SIGNAL_DAY_MISMATCH")
    first_seen = {
        row["source_document_id"]: parse_clock(
            row.get("first_seen_at") or row["version_first_seen_at"]
        )
        for row in metadata["rows"]
    }
    admitted = []
    for row in package["records"]:
        seen = first_seen[row["id"]]
        if row["kind"] != "news" or not expected[0] < seen <= expected[1]:
            raise ValueError("P10_ROW_OUTSIDE_WINDOW")
        if not lower < seen <= upper:
            continue
        ready_at = parse_clock(row["received_at"])
        if ready_at > min(now, expected[1]):
            raise ValueError("P10_BODY_NOT_AVAILABLE_BY_WINDOW")
        row["body_available_at"] = ready_at.isoformat()
        row["first_seen"] = seen.isoformat()
        row["input_cutoff"] = expected[1].isoformat()
        row["received_at"] = max(seen, ready_at).isoformat()
        admitted.append(row)
    package["records"] = admitted
    package["input_rejections"] = [
        rejection
        for rejection in package["input_rejections"]
        if lower < first_seen[rejection["id"]] <= upper
    ]
    package["owner_sha256"] = owner_sha
    return package


class Calls:
    """One shared paced Gemini transport, with retry receipts and a hard stop."""

    def __init__(self, backend: Any, stop: datetime, secret: str = ""):
        self.backend, self.stop, self.secret = backend, stop, secret
        self.lock = Lock()
        self.next_dispatch = 0.0

    def request(self, request: DecisionRequest, directory: Path) -> Any:
        from quanthus.decision_api import DecisionDeadline

        directory.mkdir(parents=True, exist_ok=True)
        outgoing = wire(request)
        fingerprint = request_digest(request)
        for n in (1, 2):
            path = directory / f"{n}.json"
            if path.exists():
                old = read(path)
                if old["request_sha256"] != fingerprint:
                    raise ValueError("REQUEST_CHECKPOINT_MISMATCH")
                if old.get("state") == "answer":
                    return parse_openai_ga_response(old["raw"], outgoing)
                continue
            with self.lock:
                wait = max(0.0, self.next_dispatch - monotonic())
                remaining = (self.stop - datetime.now(BJT)).total_seconds()
                if remaining <= wait + 1:
                    return None
                sleep(wait)
                now = datetime.now(BJT)
                seconds = min((self.stop - now).total_seconds(), 60)
                if seconds <= 0:
                    return None
                self.next_dispatch = monotonic() + 3
                pin = dict(
                    request_sha256=fingerprint,
                    wire_sha256=request_digest(outgoing),
                    requested_at=now.isoformat(),
                )
                _atomic(path, {**pin, "state": "started"})
            try:
                reply = self.backend.decide(
                    outgoing, deadline=DecisionDeadline(monotonic() + seconds)
                )
            except DecisionError as error:
                payload = {
                    "state": type(error).__name__,
                    "attempts": getattr(error, "attempts", ()),
                }
            else:
                payload = {
                    "state": "answer",
                    "raw": reply.raw,
                    "attempts": reply.attempts,
                    "usage": asdict(reply.usage),
                }
            finished = datetime.now(BJT)
            if finished >= self.stop:
                payload = {"state": "late", "attempts": payload["attempts"]}
            blob = json.dumps(
                {**pin, **payload, "frozen_at": finished.isoformat()}, ensure_ascii=False
            )
            _atomic(
                path, json.loads(blob.replace(self.secret, "[REDACTED]") if self.secret else blob)
            )
            if payload["state"] == "answer":
                return reply
        return None


def _choice(reply: Any, name: str) -> ChoiceAnswer:
    result = reply.require_named(f"c000_{name}")
    if not isinstance(result, ChoiceAnswer):
        raise ValueError("CHOICE_EXPECTED")
    return result


def _grade(reply: Any) -> int:
    result = reply.require_named("c000_market_materiality_level")
    if not isinstance(result, ScoreAnswer):
        raise ValueError("SCORE_EXPECTED")
    return materiality_level(result.probabilities)


def evaluate(
    row: dict[str, Any],
    gate: str,
    base: DecisionRequest,
    calls: Calls,
    directory: Path,
    day: Day,
    slot: str,
) -> dict[str, Any]:
    common = dict(
        id=row["id"],
        matter=row["id"],
        result_date=day.result.isoformat(),
        signal_date=day.previous.isoformat(),
        cutoff=row.get("input_cutoff", day.bounds(slot)[1].isoformat()),
        first_seen=row.get("first_seen", row["received_at"]),
        received_at=row["received_at"],
        body_available_at=row["body_available_at"],
        content_sha256=row["content_sha256"],
    )
    cards = {}
    shared_entry = calls.request(entry_request(base), directory / "entry")
    try:
        entry_level = _grade(shared_entry) if shared_entry else None
    except (ValueError, DecisionError):
        shared_entry, entry_level = None, None
    for version in VERSIONS:
        if version == VERSIONS[0]:
            if gate != "MODEL_PENDING_756":
                cards[version] = {**common, "state": "FILTERED", "entry_reason": gate}
                continue
            request = base
        else:
            if shared_entry is None:
                cards[version] = {**common, "state": "MISSING", "stage": "entry"}
                continue
            if entry_level is not None and entry_level < 2:
                cards[version] = {**common, "state": "FILTERED", "ordinal": entry_level}
                continue
            # The ordinal entry response has the underscore wire name.
            canonical = replace(
                shared_entry,
                answers=tuple(
                    replace(a, name="c000.market_materiality_level") for a in shared_entry.answers
                ),
            )
            request = after_entry(base, canonical, revised=(version == VERSIONS[2]))
            assert request is not None
        response = calls.request(request, directory / version)
        if response is None:
            cards[version] = {**common, "state": "MISSING", "stage": "judgment"}
            continue
        try:
            outcome = (
                from_joint(_choice(response, "target_direction"))
                if version == VERSIONS[2]
                else from_split(_choice(response, "primary_target"), _choice(response, "direction"))
            )
            level = _grade(response) if version == VERSIONS[0] else entry_level
        except (ValueError, DecisionError):
            cards[version] = {**common, "state": "MISSING", "stage": "interpretation"}
            continue
        cards[version] = {
            **common,
            **{k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(outcome).items()},
            "state": "JUDGED",
            "business_direction": outcome.direction,
            "ordinal": level,
            "model": response.model,
            "request_sha256": request_digest(request),
        }
    return cards


def seal(
    folder: Path, day: Day, versions: dict[str, str], slots: dict[str, Any], prereg_sha: str
) -> dict[str, Any]:
    cards = {version: [] for version in VERSIONS}
    for slot, source in slots.items():
        for item in source["items"]:
            path = folder / "work" / slot / item["key"] / "CARD.json"
            packet = read(path) if path.exists() else {}
            for version in VERSIONS:
                cards[version].append(
                    packet.get(
                        version,
                        {
                            "id": item["id"],
                            "state": "MISSING",
                            "stage": "cutoff",
                        },
                    )
                )
    ready = datetime.now(BJT)
    if ready >= day.opening:
        raise ValueError("FORECAST_FREEZE_DEADLINE_PASSED")
    _atomic(folder / "FORECASTS.json", cards)
    _atomic(
        folder / "BRIEF-CARDS.json",
        {
            key: select_brief([row for row in rows if row["state"] == "JUDGED"])
            for key, rows in cards.items()
        },
    )
    files = sorted(
        [folder / "FORECASTS.json", folder / "BRIEF-CARDS.json", *folder.glob("work/**/*.json")]
    )
    receipt = {
        "schema": "quanthus.sentiment.daily-eval.receipt.v1",
        "result_date": day.result.isoformat(),
        "previous_session": day.previous.isoformat(),
        "versions": versions,
        "preregistration_sha256": prereg_sha,
        "cutoff": day.opening.isoformat(),
        "frozen_at": datetime.now(BJT).isoformat(),
        "slots": slots,
        "missing_slots": sorted(set(BATCHES) - slots.keys()),
        "counts": {
            version: {
                state: sum(row["state"] == state for row in rows)
                for state in ("JUDGED", "FILTERED", "MISSING")
            }
            for version, rows in cards.items()
        },
        "members": {str(path.relative_to(folder)): digest(path) for path in files},
    }
    if parse_clock(receipt["frozen_at"]) >= day.opening:
        raise ValueError("FORECAST_FREEZE_DEADLINE_PASSED")
    _atomic(folder / "SEALED.json", receipt)
    return receipt


def _live(control: Path, out: Path, config: Path, adapter: Path, slot: str) -> None:
    from quanthus.decision_api import build_priority_backend, load_provider_chain

    control_data = read(control)
    prereg_path = Path(control_data["preregistration_path"])
    prereg_sha = control_data["preregistration_sha256"]
    if sha256(prereg_path.read_bytes()).hexdigest() != prereg_sha:
        raise ValueError("PREREGISTRATION_SHA256_MISMATCH")
    day = Day(*(date.fromisoformat(control_data[k]) for k in ("previous_session", "result_date")))
    now = datetime.now(BJT)
    folder = out / day.result.isoformat()
    if (folder / "SEALED.json").exists():
        print("ALREADY_SEALED")
        return
    if slot != "seal" and not day.bounds(slot)[1] <= now < day.opening - SEAL_RESERVE:
        raise ValueError("EVALUATION_WINDOW_NOT_OPEN")
    versions = verify_versions(config)
    folder.mkdir(exist_ok=True)
    slots_path = folder / "INPUTS.json"
    slots = read(slots_path) if slots_path.exists() else {}
    packages = {}
    for name in BATCHES:
        if name not in control_data["slots"] or day.bounds(name)[1] > now:
            continue
        try:
            package = load_slot(control, day, name, now)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{name} INPUT_NOT_ADMITTED {type(error).__name__}", file=sys.stderr)
            continue
        items = [
            dict(id=row["id"], key=sha256(f"{row['source_id']}:{row['id']}".encode()).hexdigest())
            for row in package["records"]
        ]
        binding = dict(
            owner_sha256=package["owner_sha256"],
            items=items,
            input_rejections=package["input_rejections"],
        )
        if name in slots and slots[name] != binding:
            raise ValueError("P10_SLOT_CANNOT_BE_REPLACED")
        packages[name] = package
        slots[name] = binding
    _atomic(slots_path, slots)
    if slot == "seal":
        print(json.dumps(seal(folder, day, versions, slots, prereg_sha)["counts"]))
        return
    if not packages:
        print("WAIT_P10_WINDOW")
        return
    all_rows = [row for pack in packages.values() for row in pack["records"]]
    if len({(row["source_id"], row["id"]) for row in all_rows}) != len(all_rows):
        raise ValueError("P10_DUPLICATE_ACROSS_SLOTS")
    seed = next(iter(packages.values()))
    gates = {
        card["id"]: card["status"]
        for stage in run(
            dict(seed, records=all_rows), Policy.load(config / "dag.v2.6.json"), ACTUAL
        )["stages"]
        for card in stage["cards"]
    }
    chain = load_provider_chain(adapter)
    (provider,) = chain.enabled()
    if (
        provider.id != "gw72-gemini-decision-1"
        or provider.model != MODEL
        or chain.max_attempts != 1
        or provider.input_price_usd_per_mtok != 0
        or provider.output_price_usd_per_mtok != 0
    ):
        raise ValueError("GEMINI_CONFIGURATION_MISMATCH")
    key = os.environ[provider.api_key_env]
    backend = build_priority_backend(
        replace(chain, providers=(replace(provider, timeout_seconds=60),)),
        environ={provider.api_key_env: key},
    )
    stop = day.opening - SEAL_RESERVE
    morning = day.bounds("night")[1]
    if now < morning:
        stop = min(stop, morning)
    calls = Calls(backend, stop, key)

    def one(pair: tuple[str, dict[str, Any], dict[str, str]]) -> None:
        name, row, item = pair
        directory = folder / "work" / name / item["key"]
        path = directory / "CARD.json"
        if datetime.now(BJT) >= stop:
            return
        old = read(path) if path.exists() else {}
        if old and not any(c["state"] == "MISSING" for c in old.values()):
            return
        directory.mkdir(parents=True, exist_ok=True)
        try:
            cards = evaluate(
                row,
                gates.get(row["id"], "NOT_ROUTED"),
                request_for(row["content"], config),
                calls,
                directory,
                day,
                name,
            )
        except (ValueError, DecisionError, KeyError) as error:
            cards = {
                v: {"id": row["id"], "state": "MISSING", "stage": type(error).__name__}
                for v in VERSIONS
            }
        for version, card in old.items():
            if card["state"] != "MISSING":
                cards[version] = card
        _atomic(path, cards)

    jobs = (
        (name, row, item)
        for name, payload in packages.items()
        for row, item in zip(payload["records"], slots[name]["items"], strict=True)
    )
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(one, jobs))
    if set(slots) == set(BATCHES) and now >= morning:
        print(json.dumps(seal(folder, day, versions, slots, prereg_sha)["counts"]))
    else:
        print(json.dumps({"slots": sorted(slots), "time": datetime.now(BJT).isoformat()}))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("slot", choices=(*BATCHES, "seal", "check"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--adapter", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.slot == "check":
        print(json.dumps(verify_versions(args.config)))
        return
    if not all((args.control, args.out, args.adapter)):
        parser.error("control, out and adapter are required")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _live(args.control, args.out, args.config, args.adapter, args.slot)


if __name__ == "__main__":
    main()
