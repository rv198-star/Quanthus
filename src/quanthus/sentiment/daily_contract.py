"""Frozen prospective study policy for admission, grouping and publication."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

GROUP_POLICY = {
    "version": 1,
    "min_title_length": 12,
    "min_book_title_length": 8,
    "title_ngram": 3,
    "jaccard_percent": 92,
    "anchor_only": True,
}
NON_DIRECTIONAL = {"ABSTAINED", "NEUTRAL_OR_UNCLEAR", "CHAIN_SPLIT", "NO_DIRECTION"}


def _title(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def matter_evidence(row: dict[str, Any]) -> dict[str, Any]:
    books = {_title(value) for value in re.findall(r"《([^《》\n]{1,160})》", row["content"])}
    title = _title(row.get("title") or "")
    book = next(iter(books)) if len(books) == 1 else ""
    width = GROUP_POLICY["title_ngram"]
    trigrams = {
        sha256(title[index : index + width].encode()).hexdigest()
        for index in range(len(title) - width + 1)
    }
    return {
        "document": [row["source_id"], row["id"]],
        "book_sha256": sha256(book.encode()).hexdigest() if book else None,
        "book_length": len(book),
        "title_length": len(title),
        "title_trigrams": sorted(trigrams),
    }


def _same_matter(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left["document"] == right["document"]:
        return True
    if left["book_sha256"] and right["book_sha256"]:
        return (
            left["book_sha256"] == right["book_sha256"]
            and left["book_length"] >= GROUP_POLICY["min_book_title_length"]
        )
    if min(left["title_length"], right["title_length"]) < GROUP_POLICY["min_title_length"]:
        return False
    sa, sb = left["title_trigrams"], right["title_trigrams"]
    common = len(sa & sb)
    return common * 100 >= (len(sa) + len(sb) - common) * GROUP_POLICY["jaccard_percent"]


def matters(items: dict[str, dict[str, Any]]) -> dict[str, str]:
    anchors: dict[str, dict[str, Any]] = {}
    documents: dict[tuple[str, str], str] = {}
    result = {}
    for key, item in sorted(items.items(), key=lambda pair: (pair[1]["first_seen"], pair[0])):
        evidence = dict(item["matter_evidence"])
        evidence["title_trigrams"] = frozenset(evidence["title_trigrams"])
        document = tuple(evidence["document"])
        matches = [anchor for anchor, other in anchors.items() if _same_matter(evidence, other)]
        existing = documents.get(document)
        matter = existing or (matches[0] if len(matches) == 1 else key)
        if matter == key:
            anchors[matter] = evidence
        documents[document] = matter
        result[key] = matter
    return result


def unique_documents(slots: dict[str, Any]) -> dict[str, Any]:
    """Keep each result day's first admitted body, including across whole-window recovery."""
    picked: set[tuple[str, str]] = set()
    selected = {}
    for name in sorted(slots, key=lambda key: (slots[key]["source_window"][1], key)):
        source = slots[name]
        useful = []
        for item in source["items"]:
            document = tuple(item["matter_evidence"]["document"])
            if document in picked:
                continue
            useful.append(item)
            picked.add(document)
        selected[name] = dict(source, items=useful, supplied_count=len(source["items"]))
    return selected


def version_order(content_sha256: str, versions: tuple[str, ...]) -> tuple[str, ...]:
    shift = int(content_sha256, 16) % len(versions)
    return versions[shift:] + versions[:shift]


def interval_ends(start: datetime, split: datetime, end: datetime) -> tuple[datetime, ...]:
    hourly = []
    point = start + timedelta(hours=1)
    while point < end:
        hourly.append(point)
        point += timedelta(hours=1)
    return tuple(sorted({*hourly, split, end}))


def receipts(directory: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_bytes()) for path in sorted(directory.glob("[12].json"))]


def stage_status(attempts: list[dict[str, Any]]) -> str:
    if not attempts:
        return "UNDISPATCHED"
    states = {row["state"] for row in attempts}
    if "answer" in states:
        return "ANSWERED"
    if any(state in {"started", "late"} or "timeout" in state.lower() for state in states):
        return "TIMEOUT"
    if any("timeout" in str(row.get("attempts", ())).lower() for row in attempts):
        return "TIMEOUT"
    return "FAILED"


def tally(counters: dict[str, Any], window: str, version: str, stage: str, status: str) -> None:
    by_version = counters.setdefault(window, {}).setdefault(version, {})
    by_version.setdefault(stage, Counter())[status] += 1


def publication(path: Path, opening: datetime, clock: datetime) -> dict[str, Any]:
    # Read the clock after the final receipt has been atomically published.
    return {
        "schema": "quanthus.sentiment.daily-eval.publication.v1",
        "receipt_sha256": sha256(path.read_bytes()).hexdigest(),
        "published_at": clock.isoformat(),
        "status": "ON_TIME" if clock < opening else "LATE",
    }


def verified_publication(folder: Path) -> dict[str, Any]:
    proof = json.loads((folder / "PUBLICATION.json").read_bytes())
    seal = folder / "SEALED.json"
    data = seal.read_bytes()
    if sha256(data).hexdigest() != proof["receipt_sha256"]:
        raise ValueError("FORECAST_PUBLICATION_HASH_MISMATCH")
    cutoff = datetime.fromisoformat(json.loads(data)["cutoff"])
    actual = datetime.fromisoformat(proof["published_at"])
    if proof["status"] != ("ON_TIME" if actual < cutoff else "LATE"):
        raise ValueError("FORECAST_PUBLICATION_STATUS_MISMATCH")
    return proof


def activate_gate(root: Path, revision: str, prereg_sha: str) -> dict[str, Any]:
    pin = json.loads((root / "PRE-RUN.json").read_bytes())
    if (pin["code_revision"], pin["preregistration_sha256"], pin["matter_policy"]) != (
        revision,
        prereg_sha,
        GROUP_POLICY,
    ):
        raise ValueError("PRE_RUN_CONTRACT_MISMATCH")
    if pin["request_mode"] != "frozen-staged":
        raise ValueError("PRE_RUN_REQUEST_MODE_MISMATCH")
    if os.stat(root / "PRE-RUN.json").st_mode & 0o077:
        raise ValueError("PRE_RUN_CONTRACT_PERMISSIONS")
    return pin
