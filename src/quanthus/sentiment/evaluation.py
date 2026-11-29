"""Freeze individual Decision API evaluations before reading their labels or outcomes."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Any

from quanthus.decision_api import DecisionError, DecisionRequest, DecisionResponse, ReplayBackend
from quanthus.decision_api.types import request_digest


@dataclass(frozen=True)
class EvaluationItem:
    item_id: str
    request: DecisionRequest


@dataclass(frozen=True)
class EvaluationReply:
    response: DecisionResponse
    requested_at: datetime
    elapsed_seconds: float


def _read(path: Path, expected_sha256: str) -> Any:
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != expected_sha256:
        raise ValueError("EVALUATION_DIGEST_MISMATCH")
    return json.loads(blob)


def freeze_json(path: Path, value: Any) -> str:
    """Write an immutable-by-convention evidence file with its byte digest."""
    data = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return hashlib.sha256(data).hexdigest()


def _metadata(raw: dict[str, Any]) -> str | None:
    for field in ("model_version", "modelVersion"):
        value = raw.get(field)
        if isinstance(value, str) and value.strip():
            return value
    return None


def freeze_batch(
    items: Iterable[EvaluationItem],
    output: Path,
    *,
    replay: ReplayBackend | None = None,
    call: Callable[[DecisionRequest], EvaluationReply] | None = None,
    redact: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> str:
    """Run each supplied item once. An explicit injected callback is required for live use."""
    if (replay is None) == (call is None) or (call is not None and redact is None):
        raise ValueError("EVALUATION_REQUIRES_REPLAY_OR_REDACTED_TRANSPORT")
    requests = tuple(items)
    ids = {item.item_id for item in requests}
    if not requests or len(ids) != len(requests) or "" in ids:
        raise ValueError("EVALUATION_ITEM_ID_INVALID")
    for item in requests:
        item.request.validate()
        if not isinstance(item.request.input, str) or set(json.loads(item.request.input)) != {
            "c000"
        }:
            raise ValueError("EVALUATION_REQUIRES_ONE_ITEM_PER_REQUEST")

    output.mkdir(mode=0o700, exist_ok=False)
    entries = []
    for number, item in enumerate(requests, start=1):
        requested_at = datetime.now(timezone.utc)
        start = monotonic()
        piece: dict[str, Any] = {
            "item_id": item.item_id,
            "request_sha256": request_digest(item.request),
            "requested_model": item.request.model,
        }
        try:
            if call is not None:
                reply = call(item.request)
            else:
                assert replay is not None
                response = replay.decide(item.request)
                reply = EvaluationReply(response, requested_at, monotonic() - start)
        except (DecisionError, TimeoutError) as exc:
            piece.update(
                failure=type(exc).__name__,
                attempts=getattr(exc, "attempts", ()),
                requested_at=getattr(exc, "requested_at", requested_at).isoformat(),
                elapsed_seconds=getattr(exc, "elapsed_seconds", monotonic() - start),
            )
        else:
            if reply.requested_at.utcoffset() is None or reply.elapsed_seconds < 0:
                raise ValueError("EVALUATION_RECEIPT_CLOCK_INVALID")
            response = reply.response
            raw = response.raw if redact is None else redact(response.raw)
            piece.update(
                requested_at=reply.requested_at.isoformat(),
                elapsed_seconds=reply.elapsed_seconds,
                actual_model=response.model or None,
                actual_model_version=_metadata(raw),
                answers=[asdict(answer) for answer in response.answers],
                usage=asdict(response.usage),
                attempts=getattr(response, "attempts", ()),
                raw=raw,
            )
        piece["frozen_at"] = datetime.now(timezone.utc).isoformat()
        path = output / f"{number:04d}.json"
        entries.append({"file": path.name, "sha256": freeze_json(path, piece)})
    return freeze_json(
        output / "FROZEN.json",
        {
            "schema": "quanthus.sentiment.evaluation-responses.v1",
            "items": entries,
            "mode": "replay" if replay is not None else "injected",
        },
    )


def read_frozen_batch(index: Path, expected_sha256: str) -> list[dict[str, Any]]:
    manifest = _read(index, expected_sha256)
    if manifest["schema"] != "quanthus.sentiment.evaluation-responses.v1":
        raise ValueError("EVALUATION_RESPONSE_SCHEMA")
    rows = []
    for number, entry in enumerate(manifest["items"], start=1):
        name = f"{number:04d}.json"
        if entry["file"] != name:
            raise ValueError("EVALUATION_RESPONSE_PATH")
        rows.append(_read(index.parent / name, entry["sha256"]))
    return rows
