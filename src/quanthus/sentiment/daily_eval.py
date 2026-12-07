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

from .daily_contract import (
    GROUP_POLICY,
    NON_DIRECTIONAL,
    interval_ends,
    matter_evidence,
    matters,
    publication,
    receipts,
    stage_status,
    tally,
    unique_documents,
    version_order,
)
from .decisions import PublicCase, batch_request
from .evaluation import freeze_json
from .evaluation_market import BJT
from .evaluation_r1 import entry_request, materiality_level
from .evaluation_r1b import (
    after_entry,
    collapse_matter_rows,
    from_joint,
    from_split,
    revised_request,
    select_brief,
    split_request,
)
from .runtime import ACTUAL, run
from .shadow_input import load_shadow
from .trees import Policy

MODEL = "google/gemini-decision-1"
PRIMARY_PROVIDER_ID = "gemini-decision-gemini-decision-1"
PRIMARY_WIRE_MODEL = "gemini-decision/gemini-decision-1"
DECISION_CHAIN_PROVIDER_IDS = (
    PRIMARY_PROVIDER_ID,
    "magpie-gpt-6-luna",
    "magpie-jev-latest",
    "opencode-go-gemini-decision-1",
    "opencode-go-gpt-6-luna-decision",
    "opencode-go-jev-1-14",
)
DECISION_CHAIN_MODELS = (
    PRIMARY_WIRE_MODEL,
    "gpt-6-luna",
    "typesafe/jev-latest",
    "opencode-go/gemini-decision-1",
    "opencode-go/gpt-6-luna-decision",
    "opencode-go/jev-1.14",
)
VERSIONS = ("v2.6.13", "v2.6.14", "v2.6.15")
R0_SHA = "c1224dd42f5b3da5e2040cb92c692238c5a24e3051caac49654d6cdfaeb35fab"
R1B_SHA = "096c213e1bbcb2aa41aed33ece35b543d5dd4eb7327650be6d741ab126974cc2"
MOVES = re.compile(r"(?:涨超|跌超|上涨|下跌|涨|跌)\s*[+-]?\d+(?:[.．]\d+)?\s*[%％]")
BATCHES = ("day", "night")


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def read(path: Path, expected: str | None = None) -> Any:
    blob = path.read_bytes()
    if expected is not None and sha256(blob).hexdigest() != expected:
        raise ValueError(f"EVIDENCE_SHA256_MISMATCH:{path.name}")
    return json.loads(blob)


def validate_decision_chain(chain: Any) -> tuple[Any, ...]:
    """Validate the exact unified six-channel chain pinned for this runtime revision."""
    enabled = chain.enabled()
    expected_types = (
        "openai-ga",
        "openai-ga",
        "openai-ga",
        "opencode-go-ga",
        "opencode-go-ga",
        "opencode-go-ga",
    )
    if (
        tuple(spec.id for spec in enabled) != DECISION_CHAIN_PROVIDER_IDS
        or tuple(spec.model for spec in enabled) != DECISION_CHAIN_MODELS
        or tuple(spec.type for spec in enabled) != expected_types
        or chain.max_attempts != 6
    ):
        raise ValueError("DECISION_CHAIN_CONFIGURATION_MISMATCH")
    for spec in enabled:
        if (
            spec.api_key_env != "QUANTHUS_DECISION_KEY_MAGPIE"
            or spec.base_url != "https://gw.72live.com"
            or spec.endpoint_path != "/v1/decisions"
            or spec.input_price_usd_per_mtok != 0
            or spec.output_price_usd_per_mtok != 0
        ):
            raise ValueError("DECISION_CHAIN_CONFIGURATION_MISMATCH")
    return tuple(enabled)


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
    segment = sources.get("segment", slot)
    owner_path = Path(sources["owner_path"])
    if not owner_path.is_absolute():
        raise ValueError("P10_OWNER_PATH_NOT_ABSOLUTE")
    owner_sha = sources["owner_sha256"]
    owner = read(owner_path, owner_sha)
    lower, upper = day.bounds(segment)
    expected = (
        (day.bounds("day")[0], day.bounds("night")[1])
        if sources.get("whole_window")
        else (lower, upper)
    )
    if sources.get("incremental"):
        expected = (parse_clock(sources["start_exclusive"]), parse_clock(sources["end_inclusive"]))
        if not lower <= expected[0] < expected[1] <= upper:
            raise ValueError("P10_INCREMENTAL_OUTSIDE_SEGMENT")
    if expected[1] > now:
        raise ValueError("P10_WINDOW_IN_FUTURE")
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
        class FallbackDeadline:
            def __init__(self, deadline: float):
                self.deadline = deadline

        decision_api = __import__("quanthus.decision_api", fromlist=["DecisionDeadline"])
        deadline_type = getattr(decision_api, "DecisionDeadline", FallbackDeadline)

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
                reply = self.backend.decide(outgoing, deadline=deadline_type(monotonic() + seconds))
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


def sentinel_request(spec: dict[str, Any], config: Path) -> DecisionRequest:
    # Use the exact R1b staged request, monitoring one fixed question on each item.
    base = replace(request_for("", config), input=spec["input"])
    if spec["arm"] not in {"split", "revised"}:
        raise ValueError("SENTINEL_ARM_INVALID")
    request = (split_request if spec["arm"] == "split" else revised_request)(base)
    if request_digest(request) != spec["request_sha256"]:
        raise ValueError("SENTINEL_REQUEST_MISMATCH")
    if spec["question"] not in {q.name for q in wire(request).questions}:
        raise ValueError("SENTINEL_QUESTION_MISMATCH")
    return request


def freeze_sentinels(folder: Path, specs: list[dict[str, Any]], calls: Calls, config: Path) -> None:
    outcome_file = folder / "SENTINELS.json"
    if outcome_file.exists():
        return
    if len(specs) != 3 or len({spec["id"] for spec in specs}) != 3:
        raise ValueError("SENTINEL_COHORT_MISMATCH")
    requests = [(spec, sentinel_request(spec, config)) for spec in specs]
    rows = []
    for index, (spec, request) in enumerate(requests):
        response = calls.request(request, folder / "sentinels" / str(index))
        answer = response.named().get(spec["question"]) if response else None
        selected = answer.choice if isinstance(answer, ChoiceAnswer) else None
        status = (
            "UNAVAILABLE"
            if selected is None
            else "UNCHANGED"
            if selected == spec["expected"]
            else "CHANGED"
        )
        rows.append(
            {
                "id": spec["id"],
                "question": spec["question"],
                "expected": spec["expected"],
                "selected": selected,
                "status": status,
                "request_sha256": spec["request_sha256"],
            }
        )
    states = {row["status"] for row in rows}
    status = (
        "MODEL_CONDITION_UNCERTAIN"
        if "CHANGED" in states
        else "SENTINEL_UNAVAILABLE"
        if "UNAVAILABLE" in states
        else "UNCHANGED"
    )
    _atomic(outcome_file, {"status": status, "rows": rows})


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
    for version in version_order(row["content_sha256"], VERSIONS):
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
    cards: dict[str, list[dict[str, Any]]] = {version: [] for version in VERSIONS}
    counters: dict[str, Any] = {}
    items = {item["key"]: item for source in slots.values() for item in source["items"]}
    mapping = matters({key: item for key, item in items.items() if "matter_evidence" in item})
    _atomic(folder / "MATTERS.json", {"policy": GROUP_POLICY, "items": mapping})
    request_times = []
    for window, source in sorted(slots.items()):
        for item in source["items"]:
            directory = folder / "work" / item.get("work_slot", window) / item["key"]
            path = directory / "CARD.json"
            packet = read(path) if path.exists() else {}
            entry = receipts(directory / "entry")
            for version in VERSIONS:
                card = packet.get(
                    version, {"id": item["id"], "state": "MISSING", "stage": "cutoff"}
                )
                card = dict(card, matter=mapping.get(item["key"], item["id"]), item_key=item["key"])
                cards[version].append(card)
                judged = receipts(directory / version)
                entry_status = (
                    stage_status(entry)
                    if version != VERSIONS[0]
                    else (
                        "FILTERED"
                        if card["state"] == "FILTERED"
                        else "PASSED"
                        if judged or card["state"] == "JUDGED"
                        else "UNDISPATCHED"
                    )
                )
                if card["state"] == "FILTERED":
                    entry_status = "FILTERED"
                    judgment = "NOT_APPLICABLE"
                elif card["state"] == "JUDGED":
                    judgment = (
                        "ABSTAINED" if card["business_direction"] in NON_DIRECTIONAL else "ANSWERED"
                    )
                else:
                    judgment = (
                        "FAILED" if card.get("stage") == "interpretation" else stage_status(judged)
                    )
                tally(counters, window, version, "entry", entry_status)
                tally(counters, window, version, "judgment", judgment)
                request_times.extend(record["requested_at"] for record in judged)
            request_times.extend(record["requested_at"] for record in entry)
    _atomic(folder / "FORECASTS.json", cards)
    market_member = None
    try:
        from quanthus.sentiment.market_temperature_facts import produce_sealed_market_member

        market_member = produce_sealed_market_member(
            sealed_dir=folder,
            market_date=day.previous.isoformat(),
            seal_at=day.opening.isoformat(),
            contract_path=Path(__file__).resolve().parents[3]
            / "config/sentiment/market-temperature-minimum.v1.json",
        )
    except Exception:
        market_member = None
    market_member = None
    try:
        from quanthus.sentiment.market_temperature_facts import produce_sealed_market_member

        market_member = produce_sealed_market_member(
            sealed_dir=folder,
            market_date=day.previous.isoformat(),
            seal_at=day.opening.isoformat(),
            contract_path=Path(__file__).resolve().parents[3]
            / "config/sentiment/market-temperature-minimum.v1.json",
        )
    except Exception:
        market_member = None
    _atomic(
        folder / "BRIEF-CARDS.json",
        {
            key: select_brief(
                collapse_matter_rows([row for row in rows if row["state"] == "JUDGED"])
            )
            for key, rows in cards.items()
        },
    )
    files = sorted(
        [
            folder / "FORECASTS.json",
            folder / "BRIEF-CARDS.json",
            folder / "MATTERS.json",
            *folder.glob("work/**/*.json"),
            *folder.glob("sentinels/**/*.json"),
        ]
        + ([market_member] if market_member is not None else [])
    )
    for name in ("SESSION.json", "INPUTS.json", "SENTINELS.json", "TITLES.json"):
        if (folder / name).is_file():
            files.append(folder / name)
    start, split = day.bounds("day")
    _, end = day.bounds("night")
    windows = [
        tuple(map(parse_clock, slot["source_window"]))
        for slot in slots.values()
        if "source_window" in slot
    ]
    schedule = (start, *interval_ends(start, split, end))
    gaps = [
        [left.isoformat(), right.isoformat()]
        for left, right in zip(schedule[:-1], schedule[1:], strict=True)
        if not any(begin <= left and right <= finish for begin, finish in windows)
    ]
    receipt = {
        "schema": "quanthus.sentiment.daily-eval.receipt.v1.1",
        "result_date": day.result.isoformat(),
        "previous_session": day.previous.isoformat(),
        "next_session": (
            read(folder / "SESSION.json").get("next_session")
            if (folder / "SESSION.json").is_file()
            else None
        ),
        "versions": versions,
        "preregistration_sha256": prereg_sha,
        "cutoff": day.opening.isoformat(),
        "decision_cutoff": datetime.combine(day.result, time(9, 25), BJT).isoformat(),
        "slots": {
            window: {k: v for k, v in source.items() if k != "items"}
            | {
                "accepted": len(source["items"]),
                "replayed": source.get("supplied_count", len(source["items"]))
                - len(source["items"]),
                "status": "READY"
                if source.get("supplied_count", len(source["items"]))
                or source.get("input_rejections")
                else "EMPTY",
            }
            for window, source in slots.items()
        },
        "missing_slots": [
            segment
            for segment in BATCHES
            if (
                segment not in slots
                if not windows
                else any(
                    day.bounds(segment)[0] < parse_clock(right) <= day.bounds(segment)[1]
                    for _, right in gaps
                )
            )
        ],
        "missing_windows": gaps,
        "stage_counts": counters,
        "request_clock_range": [min(request_times), max(request_times)] if request_times else None,
        "model_condition": (
            read(folder / "SENTINELS.json")["status"]
            if (folder / "SENTINELS.json").is_file()
            else "SENTINEL_UNAVAILABLE"
        ),
        "counts": {
            version: {
                state: sum(row["state"] == state for row in rows)
                for state in ("JUDGED", "FILTERED", "MISSING")
            }
            for version, rows in cards.items()
        },
        "members": {str(path.relative_to(folder)): digest(path) for path in files},
    }
    receipt["sealed_at"] = datetime.now(BJT).isoformat()
    _atomic(folder / "SEALED.json", receipt)
    proof = publication(folder / "SEALED.json", day.opening, datetime.now(BJT))
    _atomic(folder / "PUBLICATION.json", proof)
    completed_at = datetime.now(BJT)
    if completed_at.isoformat() != proof["published_at"]:
        proof = publication(folder / "SEALED.json", day.opening, completed_at)
        _atomic(folder / "PUBLICATION.json", proof)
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
        if not (folder / "PUBLICATION.json").exists():
            proof = publication(folder / "SEALED.json", day.opening, datetime.now(BJT))
            proof["observed_after_recovery"] = True
            _atomic(folder / "PUBLICATION.json", proof)
        print("ALREADY_SEALED")
        return
    processing_end = datetime.combine(day.result, time(9, 25), BJT)
    if slot != "seal" and not day.bounds("day")[0] <= now < processing_end:
        raise ValueError("EVALUATION_WINDOW_NOT_OPEN")
    versions = verify_versions(config)
    folder.mkdir(exist_ok=True)
    session = {k: control_data[k] for k in ("previous_session", "result_date", "next_session")}
    session["preregistration_sha256"] = prereg_sha
    session["runtime_revision"] = control_data["runtime_revision"]
    session_path = folder / "SESSION.json"
    if session_path.is_file():
        existing_session = read(session_path)
        comparable_existing = dict(existing_session)
        comparable_expected = dict(session)
        comparable_existing.pop("runtime_revision", None)
        comparable_expected.pop("runtime_revision", None)
        if comparable_existing != comparable_expected:
            raise ValueError("EVALUATION_SESSION_CHANGED")
        # A recovery or notification-only code upgrade keeps the original session binding.
        session = existing_session
    else:
        _atomic(session_path, session)
    slots_path = folder / "INPUTS.json"
    slots = read(slots_path) if slots_path.exists() else {}
    packages = {}
    for name, source in control_data["slots"].items():
        if parse_clock(source["end_inclusive"]) > now:
            continue
        try:
            package = load_slot(control, day, name, now)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{name} INPUT_NOT_ADMITTED {type(error).__name__}", file=sys.stderr)
            continue
        segment = source.get("segment", name)
        items = []
        for row in package["records"]:
            key_fields = (row["source_id"], row["id"], row["content_sha256"])
            key = sha256(json.dumps(key_fields, ensure_ascii=False).encode()).hexdigest()
            items.append(
                dict(
                    id=row["id"],
                    key=key,
                    work_slot=segment,
                    first_seen=row["first_seen"],
                    matter_evidence=matter_evidence(row),
                )
            )
        binding = dict(
            owner_sha256=package["owner_sha256"],
            items=items,
            source_window=[source["start_exclusive"], source["end_inclusive"]],
            input_rejections=package["input_rejections"],
        )
        if name in slots and slots[name] != binding:
            raise ValueError("P10_SLOT_CANNOT_BE_REPLACED")
        packages[name] = (segment, package)
        slots[name] = binding
    effective = unique_documents(slots)
    _atomic(slots_path, slots)
    display = {}
    for name, (segment, package) in packages.items():
        for row in package["records"]:
            display.setdefault(
                row["id"],
                {
                    "title": row.get("title") or "",
                    "grade": row.get("grade")
                    or ("official" if row.get("kind") == "disclosure" else "attributed"),
                    "source_id": row.get("source_id"),
                },
            )
    if display:
        existing_titles = read(folder / "TITLES.json") if (folder / "TITLES.json").exists() else {}
        merged_titles = {**display, **existing_titles}
        _atomic(folder / "TITLES.json", merged_titles)
    if slot == "seal":
        print(json.dumps(seal(folder, day, versions, effective, prereg_sha)["counts"]))
        return
    if not packages:
        print("WAIT_P10_WINDOW")
        return
    jobs = []
    for name, (segment, package) in packages.items():
        wanted = {item["key"]: item for item in effective[name]["items"]}
        for row, item in zip(package["records"], slots[name]["items"], strict=True):
            if item["key"] in wanted:
                jobs.append((segment, row, item))
    all_rows = [row for _, row, _ in jobs]
    seed = next(iter(packages.values()))[1]
    gates = {
        card["id"]: card["status"]
        for stage in run(
            dict(seed, records=all_rows), Policy.load(config / "dag.v2.6.json"), ACTUAL
        )["stages"]
        for card in stage["cards"]
    }
    chain = load_provider_chain(adapter)
    providers = validate_decision_chain(chain)
    key = os.environ[providers[0].api_key_env]
    backend = build_priority_backend(
        replace(chain, providers=tuple(replace(spec, timeout_seconds=60) for spec in providers)),
        environ={providers[0].api_key_env: key},
    )
    boundary = next(
        (
            clock
            for clock in interval_ends(
                day.bounds("day")[0], day.bounds("day")[1], day.bounds("night")[1]
            )
            if clock > now
        ),
        processing_end,
    )
    calls = Calls(backend, min(processing_end, boundary + timedelta(minutes=5)), key)
    sentinel_specs = read(Path(control_data["sentinels_path"]), control_data["sentinels_sha256"])
    freeze_sentinels(folder, sentinel_specs, calls, config)
    stop = calls.stop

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

    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(one, jobs))
    print(json.dumps({"slots": sorted(slots), "time": datetime.now(BJT).isoformat()}))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("slot", choices=(*BATCHES, "rolling", "seal", "check"))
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
