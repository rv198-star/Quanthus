"""P12 consumer-evidence record output (task #726, planner ruling path A).

After each daily run receipt is persisted, the job writes one internal
consumer-evidence record to the configured evidence directory.  The record
is deliberately minimal: it binds the actual run and purpose, the trading
day, the fixed manifest plus the actual member identities and digests, the
run receipt digest (run_id + the receipt file sha256 - never a copy of the
receipt body), the processing status, each member actual received / first
read / verified clock values as observed, and the named gaps.  Precheck,
blocked and missing-clock states are recorded exactly as they happened;
nothing is backfilled, and a file mtime or the write moment is never
substituted for a missing clock.

Write semantics: tmp + fsync + rename (the same atomic pattern as
package_store._write_atomic).  The evidence file is group-readable (0640)
because the isolated service runs with UMask=0077 while the consuming
operator identity reads through the agentdock group; newly created evidence
directories are made group-accessible (0750) for the same reason.  Neither
mode widens access to world.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

EVIDENCE_SCHEMA = "quanthus.p12.consumer-evidence-record.v1"

EVIDENCE_FILE_MODE = 0o640
EVIDENCE_DIR_MODE = 0o750


def _write_atomic_mode(path: Path, value: dict, mode: int) -> None:
    if not path.parent.is_dir():
        # Created here only: an operator-provisioned directory keeps its own
        # owner/group/mode (deployment doc: agentdock group-writable).
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, EVIDENCE_DIR_MODE)
        except OSError:
            pass
    tmp = path.with_name(path.name + f".{os.getpid():d}.tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _bounds_dict(pair: Any) -> dict:
    if isinstance(pair, dict):
        return {"start": pair.get("start"), "end": pair.get("end")}
    return {"start": None, "end": None}


def _member_entry(member: dict, gaps: list[str]) -> dict:
    mid = str(member.get("member_id") or "")
    source_clocks = {
        "source_available_at": _bounds_dict(member.get("source_available_at")),
        "validated_at": _bounds_dict(member.get("validated_at")),
        "available_at": _bounds_dict(member.get("available_at")),
    }
    consumer_stamps = {
        "received_at": member.get("received_at"),
        "first_read_at": member.get("first_read_at"),
        "verified_at": member.get("verified_at"),
    }
    member_gaps: list[str] = []
    for name, pair in source_clocks.items():
        if pair.get("end") is None:
            member_gaps.append(mid + "." + name + " clock unknown")
    for name, value in consumer_stamps.items():
        if value is None:
            member_gaps.append(mid + ".consumer_" + name + " not recorded")
    if member.get("clock_note"):
        member_gaps.append(mid + " clock_note: " + str(member["clock_note"]))
    gaps.extend(member_gaps)
    return {
        "member_id": mid,
        "required": member.get("required"),
        "state": member.get("state"),
        "path": member.get("path"),
        "size_bytes": member.get("size_bytes"),
        "declared_sha256": member.get("sha256"),
        "p12_recomputed_sha256": member.get("p12_recomputed_sha256"),
        "source_version": member.get("source_version"),
        "unavailable_reason": member.get("unavailable_reason"),
        "source_clocks": source_clocks,
        "consumer_stamps": consumer_stamps,
        "member_gaps": member_gaps,
    }


def build_evidence_record(
    *,
    receipt: dict,
    run_receipt_path: Path,
    state_dir: Path,
    purpose_id: str | None,
) -> dict:
    """Assemble the minimal evidence record for one persisted run receipt.

    The run receipt digest is recomputed over the exact file bytes the store
    persisted; the receipt body itself is never copied into this record.
    """
    receipt_bytes = Path(run_receipt_path).read_bytes()
    receipt_sha = "sha256:" + hashlib.sha256(receipt_bytes).hexdigest()
    try:
        rel_path = Path(run_receipt_path).relative_to(Path(state_dir)).as_posix()
    except ValueError:
        rel_path = str(run_receipt_path)
    gaps: list[str] = []
    consumer = receipt.get("consumer_receipt")
    effective_purpose = purpose_id
    if effective_purpose is None and isinstance(consumer, dict):
        record_purpose = consumer.get("purpose_id")
        if isinstance(record_purpose, str) and record_purpose:
            effective_purpose = record_purpose
    members: list[dict] = []
    fixed_manifest: dict[str, Any] | None = None
    fixed_descriptor: dict[str, Any] | None = None
    covered_inventory_sha256: str | None = None
    if isinstance(consumer, dict):
        descriptor = consumer.get("descriptor")
        manifest = consumer.get("manifest")
        if isinstance(descriptor, dict):
            fixed_descriptor = {
                "uri": descriptor.get("uri"),
                "sha256": descriptor.get("sha256"),
            }
        if isinstance(manifest, dict):
            fixed_manifest = {
                "uri": manifest.get("uri"),
                "sha256": manifest.get("sha256"),
            }
        covered_inventory_sha256 = consumer.get("covered_inventory_sha256")
        for member in consumer.get("members") or []:
            if isinstance(member, dict):
                members.append(_member_entry(member, gaps))
    else:
        stages = receipt.get("stages") or []
        stage_names = [
            str(item.get("stage")) for item in stages if isinstance(item, dict)
        ]
        if "sidecar" in stage_names:
            gaps.append(
                "consumer_sidecar unreadable or not consumable; run blocked "
                "at the sidecar stage"
            )
        elif receipt.get("status") == "PRECHECK":
            gaps.append(
                "run stopped at readiness precheck before the sidecar stage"
            )
        else:
            gaps.append(
                "run ended before the sidecar stage; no consumer record read"
            )
    if effective_purpose is None:
        gaps.append("no sidecar purpose bound to this run")
    input_block = receipt.get("input_block")
    if isinstance(input_block, dict):
        for member in input_block.get("missing_members") or []:
            gaps.append("input_block missing member: " + str(member))
    resolution = receipt.get("consumer_sidecar_resolution")
    record = {
        "schema": EVIDENCE_SCHEMA,
        "run": {
            "run_id": receipt.get("run_id"),
            "account_id": receipt.get("account_id"),
            "purpose_id": effective_purpose,
            "started_at": receipt.get("started_at"),
        },
        "market_date": receipt.get("market_date"),
        "status": receipt.get("status"),
        "run_receipt_ref": {
            "run_id": receipt.get("run_id"),
            "path": rel_path,
            "sha256": receipt_sha,
        },
        "fixed_manifest": fixed_manifest,
        "fixed_descriptor": fixed_descriptor,
        "covered_inventory_sha256": covered_inventory_sha256,
        "consumer_receipt_identity": (
            {
                "record_id": consumer.get("record_id"),
                "event": consumer.get("event"),
                "record_file_sha256": consumer.get("record_file_sha256"),
                "disposition": consumer.get("disposition"),
                "evidence_grade": consumer.get("evidence_grade"),
            }
            if isinstance(consumer, dict)
            else None
        ),
        "members": members,
        "named_gaps": gaps,
    }
    if isinstance(resolution, dict):
        record["sidecar_resolution"] = resolution
    return record


def write_evidence_record(
    evidence_dir: Path,
    *,
    receipt: dict,
    run_receipt_path: Path,
    state_dir: Path,
    purpose_id: str | None,
) -> Path:
    """Write the atomic evidence record for one run and return its path."""
    record = build_evidence_record(
        receipt=receipt,
        run_receipt_path=run_receipt_path,
        state_dir=state_dir,
        purpose_id=purpose_id,
    )
    path = Path(evidence_dir) / (str(receipt["run_id"]) + ".json")
    _write_atomic_mode(path, record, EVIDENCE_FILE_MODE)
    return path
