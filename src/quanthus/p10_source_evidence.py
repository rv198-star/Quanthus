"""Local P10 source-chain verification and evidence-writing preparation for issue 726.

This module is the bounded local verification entry that entitled source loaders can
reuse. It reuses the accepted ODS release contract, the daily-core catalog verifier,
the Core increment verifier, member byte checks and purpose binding to verify one
same-day source chain on real bytes. It also prepares byte-bound
"p10-daily-core-sidecar-attestation.v1" payloads for the validation, publication
and visibility semantics already consumed by the default-off publisher adapter.

Revision r2 contract corrections (Owner disposition d0e19b2d):

- Publication preparation takes the event and the actual action clock from the occurred
  Core commit credential (DATES index entry plus the committed immutable core bytes),
  never from caller strings. The Core build receipt is used only for validation binding.
- Visibility preparation requires both the same verified commit credential and a
  same-channel read credential, and verifies the complete binding (same day, purpose,
  members, version, role and causality) on real bytes. Missing either credential or a
  self-reported clock without byte-bound committed state fails closed.
- A first version without predecessors must be declared by an authoritative lineage
  input. Upstream COMPLETE requires byte-verified handoff originals plus both members
  verified; missing lineage or unverified members keep the chain UNKNOWN/INCOMPLETE.
- write_attestation is idempotent for identical content and fails closed on conflicting
  bytes, preserving the original evidence.

Authority boundaries preserved here:

- Configuration names, URIs or timestamps never grant source qualification. A prepared
  attestation only records the verification facts its writer observed. The library gate
  SOURCE_QUALIFICATION_UNBOUND still applies until a formally trusted source loader and
  authorized role binding are qualified and audited.
- Missing upstream linkage evidence stays UNKNOWN; this module never fabricates chain
  completeness and never mutates Core, ODS or pointer files.
- Writing is restricted to the caller-selected output directory inside a temporary or
  evidence root. Core roots, catalog roots, job roots and ODS release roots are
  read-only inputs.

Minimal named contract gaps fixed by this revision (new local input schemas, additive
only, no change to any shared v1 contract):

- quanthus.p10.726.core-commit-credential.v1: the occurred commit capture written by the
  entitled publisher-side observer at commit time. It records event, publisher, channel,
  job root, market date and the observed action clock interval.
- quanthus.p10.726.channel-read-credential.v1: the same-channel read capture written by
  the entitled channel reader. It records reader, channel, job root, market date, the
  observed byte identities (DATES index, optional CURRENT pointer, core receipt,
  manifest, member closure) and the read clock interval.
- quanthus.p10.726.upstream-lineage.v1: the byte-bound handoff original per lane,
  listing verified predecessor releases or an explicit authoritative first-version
  declaration. Absent or malformed lineage input keeps the chain UNKNOWN.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.pipelines.contracts import OdsReleaseError, verify_ods_release
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.daily_core_domain import (
    verify_daily_domain_increment,
)
from quanthus.pipelines.securities_warehouse.daily_core_ods_catalog import (
    verify_daily_ods_catalog,
)

VERIFY_SCHEMA = "quanthus.p10.726.source-chain-verification.v2"
ATTESTATION_SCHEMA = "quanthus.p10.daily-core-sidecar-attestation.v1"
COMMIT_CREDENTIAL_SCHEMA = "quanthus.p10.726.core-commit-credential.v1"
READ_CREDENTIAL_SCHEMA = "quanthus.p10.726.channel-read-credential.v1"
LINEAGE_SCHEMA = "quanthus.p10.726.upstream-lineage.v1"
SHANGHAI = ZoneInfo("Asia/Shanghai")

MEMBER_SOURCE_ARTIFACTS = {
    "dwd_security_bar": ("market_daily_core", "daily_ohlcv_none_delta"),
    "dwd_trading_calendar": ("market_daily_core", "trading_calendar"),
}
HARD_MEMBERS = {
    "dwd_security_bar": (
        "payload/security_market_observation/dwd_security_bar/market_date={day}/part-00000.parquet"
    ),
    "dwd_trading_calendar": (
        "payload/tradability_state/dwd_trading_calendar/market_date={day}/part-00000.parquet"
    ),
}
COMMON_BINDING_FIELDS = {
    "market_date",
    "purpose_id",
    "consumer_id",
    "m0_ref",
    "descriptor_sha256",
    "manifest_sha256",
    "member_ids",
}
COMMIT_CREDENTIAL_FIELDS = {
    "schema",
    "event",
    "publisher",
    "channel",
    "job_root",
    "market_date",
    "clock",
}
READ_CREDENTIAL_FIELDS = {
    "schema",
    "reader",
    "channel",
    "job_root",
    "market_date",
    "observed",
    "clock",
}
OBSERVED_FIELDS = {
    "dates_sha256",
    "current_pointer_sha256",
    "core_receipt_sha256",
    "manifest_sha256",
    "members",
}


class SourceEvidenceError(ValueError):
    """Stable local-verification boundary failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise SourceEvidenceError(reason)


def _sha256_prefixed_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise SourceEvidenceError("JSON_INPUT_UNREADABLE") from exc
    _require(isinstance(value, dict), "JSON_OBJECT_REQUIRED")
    return value


def _file_uri(path: Path) -> str:
    return "file://" + str(path.absolute())


def _instant(value: Any) -> datetime:
    result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    _require(result.tzinfo is not None, "TIMEZONE_REQUIRED")
    return result


def _require_clock(start: datetime, end: datetime) -> None:
    _require(start.tzinfo is not None and end.tzinfo is not None, "TIMEZONE_REQUIRED")
    _require(start <= end, "CLOCK_INTERVAL_REVERSED")


def _clock_field(raw: Any, reason: str = "INVALID_CLOCK") -> tuple[datetime, datetime]:
    _require(isinstance(raw, dict) and set(raw) == {"start", "end"}, reason)
    start = _instant(raw["start"])
    end = _instant(raw["end"])
    _require_clock(start, end)
    return start, end


def _canonical_bytes(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        + b"\n"
    )


def _write_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".pending-" + path.name + "-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary is not None:
            with suppress(FileNotFoundError):
                temporary.unlink()


def write_attestation(path: Path, payload: dict[str, Any]) -> dict[str, str]:
    """Write one prepared attestation idempotently; conflicting bytes fail closed.

    A rewrite with byte-identical content retains the original file untouched. Any
    pre-existing different content is a conflict: the original bytes are preserved and
    the write is refused, so one evidence identity never silently mutates.
    """
    payload = dict(payload)
    _require(payload.get("schema") == ATTESTATION_SCHEMA, "ATTESTATION_SCHEMA_MISMATCH")
    binding = payload.get("binding")
    _require(
        isinstance(binding, dict) and set(binding) == COMMON_BINDING_FIELDS,
        "BINDING_FIELDS_MISMATCH",
    )
    clock = payload.get("clock")
    _require(
        isinstance(clock, dict)
        and set(clock) == {"start", "end", "evidence_ref", "semantic"}
        and clock.get("evidence_ref") == payload.get("evidence_id")
        and clock.get("semantic") == payload.get("semantic"),
        "ATTESTATION_CLOCK_IDENTITY_MISMATCH",
    )
    raw = _canonical_bytes(payload)
    if path.exists():
        try:
            existing = path.read_bytes()
        except OSError as exc:
            raise SourceEvidenceError("ATTESTATION_EXISTING_UNREADABLE") from exc
        if existing == raw:
            return {
                "path": str(path),
                "uri": _file_uri(path),
                "sha256": _sha256_prefixed_file(path),
                "action": "RETAINED_EXISTING_IDENTICAL",
            }
        raise SourceEvidenceError("ATTESTATION_PATH_CONTENT_CONFLICT")
    _write_atomic(path, raw)
    return {
        "path": str(path),
        "uri": _file_uri(path),
        "sha256": _sha256_prefixed_file(path),
        "action": "WRITE_NEW",
    }


def _catalog_lane(catalog: dict[str, Any], lane: str) -> dict[str, Any]:
    lanes = catalog.get("lanes")
    _require(isinstance(lanes, list), "CORE_CATALOG_LANES_REQUIRED")
    matches = [row for row in lanes if isinstance(row, dict) and row.get("lane") == lane]
    _require(len(matches) == 1, "CORE_CATALOG_LANE_MISSING")
    return matches[0]


def _catalog_artifact(catalog: dict[str, Any], lane: str, name: str) -> dict[str, Any]:
    artifacts = _catalog_lane(catalog, lane).get("artifacts")
    _require(isinstance(artifacts, list), "CORE_CATALOG_ARTIFACTS_REQUIRED")
    matches = [row for row in artifacts if isinstance(row, dict) and row.get("name") == name]
    _require(len(matches) == 1, "CORE_SOURCE_ARTIFACT_MISSING")
    return matches[0]


@dataclass(frozen=True)
class VerifiedArtifact:
    """One byte-verified source artifact anchored to the catalog release selection."""

    lane: str
    name: str
    release_id: str
    source_revision: str
    sha256: str
    size_bytes: int
    knowledge_cutoff: str


def _verify_artifact_in_release(
    *,
    lane: str,
    artifact_name: str,
    catalog: dict[str, Any],
    ods_root: Path,
    release_cache: dict[str, tuple[Any, str, Path]],
) -> VerifiedArtifact:
    """Re-verify one artifact inside its immutable ODS release, byte-for-byte."""
    lane_row = _catalog_lane(catalog, lane)
    catalog_artifact = _catalog_artifact(catalog, lane, artifact_name)
    release_path = lane_row.get("release_path")
    _require(isinstance(release_path, str) and release_path, "CATALOG_RELEASE_PATH_REQUIRED")
    relative = PurePosixPath(release_path)
    _require(
        not relative.is_absolute() and ".." not in relative.parts and relative.as_posix() != ".",
        "UNSAFE_CATALOG_RELEASE_PATH",
    )
    release_dir = ods_root.resolve() / relative.as_posix()
    _require(release_dir.is_dir(), "ODS_RELEASE_ROOT_ABSENT")
    cache_key = lane + ":" + relative.as_posix()
    cached = release_cache.get(cache_key)
    if cached is None:
        try:
            verification = verify_ods_release(release_dir)
        except OdsReleaseError as exc:
            raise SourceEvidenceError("ODS_RELEASE_BYTE_VERIFICATION_FAILED") from exc
        cached = (verification.release, verification.manifest_sha256, release_dir)
        release_cache[cache_key] = cached
    release, manifest_sha256, _dir = cached
    _require(release.release_id == lane_row.get("release_id"), "RELEASE_ID_MISMATCH")
    catalog_manifest_sha = str(lane_row.get("release_manifest_sha256"))
    _require(
        manifest_sha256 == catalog_manifest_sha
        or "sha256:" + manifest_sha256.removeprefix("sha256:") == catalog_manifest_sha,
        "RELEASE_MANIFEST_SHA_MISMATCH",
    )
    matches = [item for item in release.artifacts if item.name == artifact_name]
    _require(len(matches) == 1, "RELEASE_ARTIFACT_MISSING")
    artifact = matches[0]
    catalog_sha = str(catalog_artifact.get("sha256"))
    artifact_sha = artifact.sha256
    _require(
        catalog_sha == artifact_sha
        or "sha256:" + catalog_sha.removeprefix("sha256:") == artifact_sha,
        "ARTIFACT_CATALOG_SHA_MISMATCH",
    )
    _require(
        artifact.source_revision == catalog_artifact.get("source_revision"),
        "ARTIFACT_SOURCE_REVISION_MISMATCH",
    )
    catalog_cutoff = _instant(str(catalog_artifact.get("knowledge_cutoff"))).isoformat()
    _require(
        artifact.knowledge_cutoff.isoformat() == catalog_cutoff,
        "ARTIFACT_KNOWLEDGE_CUTOFF_MISMATCH",
    )
    return VerifiedArtifact(
        lane=lane,
        name=artifact_name,
        release_id=release.release_id,
        source_revision=artifact.source_revision,
        sha256=artifact_sha if artifact_sha.startswith("sha256:") else "sha256:" + artifact_sha,
        size_bytes=artifact.size_bytes,
        knowledge_cutoff=artifact.knowledge_cutoff.isoformat(),
    )


def _verify_member_closure(
    core_root: Path, day: str, member_ids: tuple[str, ...] | list[str]
) -> list[dict[str, Any]]:
    """Verify every required member byte row against the core manifest inventory."""
    manifest = _read_json(core_root / "manifest.json")
    manifest_files = manifest.get("files")
    _require(isinstance(manifest_files, list), "CORE_FILE_INVENTORY_REQUIRED")
    by_path = {row.get("path"): row for row in manifest_files if isinstance(row, dict)}
    member_rows = []
    for member_id in sorted(member_ids):
        relative = HARD_MEMBERS[member_id].format(day=day)
        row = by_path.get(relative)
        _require(row is not None, "CORE_MEMBER_ROW_MISSING")
        member_file = core_root / relative
        _require(member_file.is_file(), "CORE_MEMBER_FILE_ABSENT")
        actual = file_sha(member_file)
        expected = str(row.get("sha256"))
        _require(
            actual == expected or "sha256:" + actual.removeprefix("sha256:") == expected,
            "CORE_MEMBER_SHA_MISMATCH",
        )
        _require(
            member_file.stat().st_size == row.get("size_bytes"),
            "CORE_MEMBER_SIZE_MISMATCH",
        )
        member_rows.append(
            {
                "member_id": member_id,
                "state": "VERIFIED",
                "path": relative,
                "sha256": expected if expected.startswith("sha256:") else "sha256:" + expected,
                "size_bytes": row.get("size_bytes"),
            }
        )
    return member_rows


@dataclass(frozen=True)
class CoreContext:
    """The validated Core receipt contract: day, core path, manifest and members."""

    day: str
    core_root: Path
    receipt_path: Path
    receipt_sha256: str
    manifest_sha256: str
    members: tuple[dict[str, Any], ...]


def validate_core_context(
    *,
    core_root: Path,
    day: str,
    member_ids: tuple[str, ...] | list[str] = ("dwd_security_bar", "dwd_trading_calendar"),
) -> CoreContext:
    """Reuse the Core receipt contract for date, manifest and member verification.

    The immutable core-receipt.json is the validation anchor: its market_date must
    equal the declared day, its core path must resolve to the inspected core root, and
    its core_manifest_sha256 must match the actual manifest bytes. Member closure is
    verified byte-for-byte against the manifest inventory.
    """
    core_root = core_root.resolve()
    receipt_path = core_root.parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
    receipt = _read_json(receipt_path)
    _require(receipt.get("market_date") == day, "CORE_RECEIPT_DATE_MISMATCH")
    receipt_core = receipt.get("core")
    _require(isinstance(receipt_core, str) and receipt_core, "CORE_RECEIPT_PATH_REQUIRED")
    _require(Path(receipt_core).resolve() == core_root, "CORE_RECEIPT_PATH_MISMATCH")
    manifest_path = core_root / "manifest.json"
    _require(manifest_path.is_file(), "CORE_MANIFEST_REQUIRED")
    manifest_sha = _sha256_prefixed_file(manifest_path)
    receipt_manifest = str(receipt.get("core_manifest_sha256"))
    _require(
        receipt_manifest in {manifest_sha, file_sha(manifest_path)},
        "CORE_RECEIPT_MANIFEST_MISMATCH",
    )
    members = _verify_member_closure(core_root, day, tuple(sorted(member_ids)))
    return CoreContext(
        day=day,
        core_root=core_root,
        receipt_path=receipt_path,
        receipt_sha256=_sha256_prefixed_file(receipt_path),
        manifest_sha256=manifest_sha,
        members=tuple(members),
    )


def verify_lineage(
    *,
    lineage_path: Path,
    lane: str,
    release_id: str,
    ods_root: Path,
    current_market_date: str,
) -> dict[str, Any]:
    """Verify one byte-bound upstream handoff original, or fail closed.

    The lineage input is the minimal contract gap named for the missing upstream
    handoff evidence: it either lists predecessor releases (each re-verified on real
    bytes through the accepted ODS contract) or carries an explicit authoritative
    first-version declaration. Anything else keeps the chain UNKNOWN.
    """
    raw = _read_json(lineage_path)
    _require(raw.get("schema") == LINEAGE_SCHEMA, "LINEAGE_SCHEMA_MISMATCH")
    _require(raw.get("lane") == lane, "LINEAGE_LANE_MISMATCH")
    _require(raw.get("release_id") == release_id, "LINEAGE_RELEASE_MISMATCH")
    predecessors = raw.get("predecessors")
    _require(isinstance(predecessors, list), "LINEAGE_PREDECESSORS_INVALID")
    verified_predecessors = []
    for row in predecessors:
        _require(isinstance(row, dict), "LINEAGE_PREDECESSOR_ROW_INVALID")
        pred_id = row.get("release_id")
        _require(isinstance(pred_id, str) and pred_id, "LINEAGE_PREDECESSOR_ID_REQUIRED")
        pred_dir_raw = row.get("release_dir")
        _require(isinstance(pred_dir_raw, str) and pred_dir_raw, "LINEAGE_PREDECESSOR_DIR_REQUIRED")
        pred_path = Path(pred_dir_raw)
        if not pred_path.is_absolute():
            pred_path = (ods_root.resolve() / pred_dir_raw).resolve()
        _require(pred_path.is_dir(), "LINEAGE_PREDECESSOR_ROOT_ABSENT")
        try:
            verification = verify_ods_release(pred_path)
        except OdsReleaseError as exc:
            raise SourceEvidenceError("LINEAGE_PREDECESSOR_BYTE_FAILURE") from exc
        _require(
            verification.release.release_id == pred_id,
            "LINEAGE_PREDECESSOR_ID_MISMATCH",
        )
        _require(
            verification.release.market_date.isoformat() < current_market_date,
            "LINEAGE_PREDECESSOR_NOT_EARLIER",
        )
        verified_predecessors.append(
            {
                "release_id": pred_id,
                "manifest_sha256": verification.manifest_sha256,
                "market_date": verification.release.market_date.isoformat(),
            }
        )
    declaration = raw.get("no_predecessor_declaration")
    if not predecessors:
        _require(isinstance(declaration, dict), "LINEAGE_NO_PREDECESSOR_UNDECLARED")
        assert isinstance(declaration, dict)
        _require(
            isinstance(declaration.get("authority"), str) and bool(declaration["authority"]),
            "LINEAGE_DECLARATION_AUTHORITY_REQUIRED",
        )
        _require(
            isinstance(declaration.get("reason"), str) and bool(declaration["reason"]),
            "LINEAGE_DECLARATION_REASON_REQUIRED",
        )
        declared_at = declaration.get("declared_at")
        _require(
            isinstance(declared_at, str) and declared_at, "LINEAGE_DECLARATION_TIME_REQUIRED"
        )
        _instant(str(declared_at))
    else:
        _require(declaration is None, "LINEAGE_MIXED_PREDECESSOR_STATE")
    return {
        "lane": lane,
        "release_id": release_id,
        "status": "VERIFIED",
        "predecessors": verified_predecessors,
        "first_version_declaration": dict(declaration) if isinstance(declaration, dict) else None,
    }


def verify_source_chain(
    *,
    core_root: Path,
    catalog_root: Path,
    ods_root: Path,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] = ("dwd_security_bar", "dwd_trading_calendar"),
    lineage_paths: dict[str, Path] | None = None,
    verified_at: datetime | None = None,
) -> dict[str, Any]:
    """Verify the same-day same-purpose source chain on real bytes, or fail closed.

    VERIFIED requires all of: the validated Core receipt contract, both members
    byte-verified, every source artifact byte-verified inside its immutable release,
    and per-lane lineage inputs verified through byte-bound handoff originals (or an
    explicit authoritative first-version declaration). Missing lineage or unverified
    members keep the chain CHAIN_INCOMPLETE with per-lane UNKNOWN lineage state.
    """
    _require(sorted(member_ids) == sorted(MEMBER_SOURCE_ARTIFACTS), "MEMBER_CLOSURE_UNSUPPORTED")
    core_root = core_root.resolve()
    catalog_root = catalog_root.resolve()
    context = validate_core_context(core_root=core_root, day=day, member_ids=member_ids)
    verified_core = verify_daily_domain_increment(core_root)
    _require(str(verified_core.market_date) == day, "CORE_MARKET_DATE_MISMATCH")
    verified_catalog = verify_daily_ods_catalog(catalog_root)
    _require(str(verified_catalog.market_date) == day, "CATALOG_MARKET_DATE_MISMATCH")
    catalog_file = catalog_root / "catalog.json"
    catalog = _read_json(catalog_file)
    manifest = _read_json(core_root / "manifest.json")
    catalog_sha = _sha256_prefixed_file(catalog_file)
    _require(
        manifest.get("catalog_sha256") in {catalog_sha, file_sha(catalog_file)},
        "CORE_CATALOG_MANIFEST_MISMATCH",
    )
    selected_releases = manifest.get("selected_releases")
    _require(isinstance(selected_releases, dict), "CORE_SELECTED_RELEASES_REQUIRED")
    artifacts = []
    artifact_failures = []
    release_cache: dict[str, tuple[Any, str, Path]] = {}
    lanes_in_use: dict[str, str] = {}
    for member_id in sorted(member_ids):
        lane, artifact_name = MEMBER_SOURCE_ARTIFACTS[member_id]
        lane_row = _catalog_lane(catalog, lane)
        lanes_in_use[lane] = str(lane_row.get("release_id"))
        selected = selected_releases.get(lane)
        _require(isinstance(selected, dict), "CORE_SELECTED_RELEASE_MISSING")
        _require(
            selected.get("release_id") == lane_row.get("release_id"),
            "CORE_RELEASE_SELECTION_MISMATCH",
        )
        try:
            artifacts.append(
                _verify_artifact_in_release(
                    lane=lane,
                    artifact_name=artifact_name,
                    catalog=catalog,
                    ods_root=ods_root,
                    release_cache=release_cache,
                )
            )
        except SourceEvidenceError as exc:
            artifact_failures.append(
                {
                    "member_id": member_id,
                    "lane": lane,
                    "artifact": artifact_name,
                    "reason": exc.reason,
                }
            )
    lineage_rows = []
    lane_paths = lineage_paths or {}
    for lane, release_id in sorted(lanes_in_use.items()):
        lineage_path = lane_paths.get(lane)
        if lineage_path is None:
            lineage_rows.append({"lane": lane, "release_id": release_id, "status": "UNKNOWN"})
            continue
        try:
            lineage_rows.append(
                verify_lineage(
                    lineage_path=Path(lineage_path),
                    lane=lane,
                    release_id=release_id,
                    ods_root=ods_root,
                    current_market_date=day,
                )
            )
        except SourceEvidenceError as exc:
            lineage_rows.append(
                {
                    "lane": lane,
                    "release_id": release_id,
                    "status": "FAILED",
                    "reason": exc.reason,
                }
            )
    lineage_complete = bool(lineage_rows) and all(
        row.get("status") == "VERIFIED" for row in lineage_rows
    )
    observed_at = verified_at or datetime.now(tz=SHANGHAI)
    members_ok = all(row["state"] == "VERIFIED" for row in context.members)
    status = (
        "VERIFIED"
        if not artifact_failures and lineage_complete and members_ok
        else "CHAIN_INCOMPLETE"
    )
    predecessor_index: dict[str, list[str]] = {}
    for row in lineage_rows:
        if row.get("status") == "VERIFIED":
            predecessor_index[row["lane"]] = [
                pred["release_id"] for pred in row.get("predecessors", [])
            ]
    return {
        "schema": VERIFY_SCHEMA,
        "status": status,
        "market_date": day,
        "purpose_id": purpose_id,
        "consumer_id": consumer_id,
        "m0_ref": m0_ref,
        "verified_at": observed_at.isoformat(),
        "core_receipt_sha256": context.receipt_sha256,
        "manifest_sha256": context.manifest_sha256,
        "catalog_sha256": catalog_sha,
        "members": list(context.members),
        "artifacts": [
            {
                "lane": item.lane,
                "name": item.name,
                "release_id": item.release_id,
                "source_revision": item.source_revision,
                "sha256": item.sha256,
                "size_bytes": item.size_bytes,
                "knowledge_cutoff": item.knowledge_cutoff,
                "predecessor_revisions": list(predecessor_index.get(item.lane, [])),
            }
            for item in artifacts
        ],
        "artifact_failures": artifact_failures,
        "lineage": lineage_rows,
        "qualification_boundary": (
            "byte verification is not source qualification; SOURCE_QUALIFICATION_UNBOUND "
            "applies until a formally trusted loader and authorized role binding are qualified"
        ),
    }


def verify_commit_credential(
    *,
    credential_path: Path,
    member_ids: tuple[str, ...] | list[str] = ("dwd_security_bar", "dwd_trading_calendar"),
) -> dict[str, Any]:
    """Verify one occurred Core commit credential against the committed real bytes.

    The DATES index entry for the market date must exist, its core path must resolve to
    an immutable core whose receipt and manifest byte hashes match the entry, and the
    CURRENT core pointer, when present, must be internally consistent with the index.
    The action clock is taken from the credential as recorded at commit time; the
    committed state is re-verified on real bytes now.
    """
    _require(credential_path.is_file(), "COMMIT_CREDENTIAL_ABSENT")
    raw = _read_json(credential_path)
    _require(set(raw) == COMMIT_CREDENTIAL_FIELDS, "COMMIT_CREDENTIAL_FIELDS_MISMATCH")
    _require(raw.get("schema") == COMMIT_CREDENTIAL_SCHEMA, "COMMIT_CREDENTIAL_SCHEMA_MISMATCH")
    event = raw.get("event")
    _require(event in {"PUBLISH", "REVISE", "WITHDRAW"}, "COMMIT_EVENT_INVALID")
    publisher = raw.get("publisher")
    channel = raw.get("channel")
    _require(isinstance(publisher, str) and publisher.strip(), "COMMIT_PUBLISHER_REQUIRED")
    _require(isinstance(channel, str) and channel.strip(), "COMMIT_CHANNEL_REQUIRED")
    job_root_raw = raw.get("job_root")
    _require(isinstance(job_root_raw, str) and job_root_raw, "COMMIT_JOB_ROOT_REQUIRED")
    job_root = Path(job_root_raw).resolve()
    day = raw.get("market_date")
    _require(isinstance(day, str) and day, "COMMIT_MARKET_DATE_REQUIRED")
    clock_start, clock_end = _clock_field(raw.get("clock"), "COMMIT_CLOCK_INVALID")
    index_path = job_root / "DATES.json"
    _require(index_path.is_file(), "COMMIT_DATES_INDEX_ABSENT")
    index = _read_json(index_path)
    dates = index.get("dates")
    _require(isinstance(dates, dict), "COMMIT_DATES_INDEX_INVALID")
    entry = dates.get(day)
    _require(isinstance(entry, dict), "COMMIT_ENTRY_MISSING")
    entry_core = entry.get("core")
    _require(isinstance(entry_core, str) and entry_core, "COMMIT_ENTRY_CORE_REQUIRED")
    core_root = Path(entry_core).resolve()
    context = validate_core_context(core_root=core_root, day=day, member_ids=member_ids)
    entry_manifest = str(entry.get("core_manifest_sha256"))
    _require(
        entry_manifest in {context.manifest_sha256, file_sha(core_root / "manifest.json")},
        "COMMIT_ENTRY_MANIFEST_MISMATCH",
    )
    verified_core = verify_daily_domain_increment(core_root)
    _require(str(verified_core.market_date) == day, "COMMIT_CORE_MARKET_DATE_MISMATCH")
    pointer_path = job_root / "CURRENT_DAILY_CORE_BASE24.json"
    pointer_sha256 = None
    if pointer_path.is_file():
        pointer = _read_json(pointer_path)
        selected = pointer.get("entry")
        if isinstance(selected, dict) and selected.get("market_date") == day:
            selected_manifest = str(selected.get("core_manifest_sha256"))
            _require(
                selected_manifest
                in {context.manifest_sha256, file_sha(core_root / "manifest.json")},
                "COMMIT_POINTER_MANIFEST_MISMATCH",
            )
        _require(
            pointer.get("index_sha256")
            in {file_sha(index_path), _sha256_prefixed_file(index_path)},
            "COMMIT_POINTER_INDEX_MISMATCH",
        )
        pointer_sha256 = _sha256_prefixed_file(pointer_path)
    return {
        "schema": COMMIT_CREDENTIAL_SCHEMA,
        "event": event,
        "publisher": publisher,
        "channel": channel,
        "job_root": str(job_root),
        "market_date": day,
        "clock": {"start": clock_start.isoformat(), "end": clock_end.isoformat()},
        "core_root": str(core_root),
        "context": context,
        "dates_sha256": _sha256_prefixed_file(index_path),
        "current_pointer_sha256": pointer_sha256,
        "credential_sha256": _sha256_prefixed_file(credential_path),
    }


def verify_read_credential(
    *,
    credential_path: Path,
    member_ids: tuple[str, ...] | list[str] = ("dwd_security_bar", "dwd_trading_calendar"),
) -> dict[str, Any]:
    """Verify one same-channel read credential by re-reading the real bytes now.

    Every observed byte identity is recomputed: the DATES index, the optional CURRENT
    pointer, the core receipt, the manifest and the full member closure. A read capture
    that does not match the present bytes cannot serve as visibility evidence.
    """
    _require(credential_path.is_file(), "READ_CREDENTIAL_ABSENT")
    raw = _read_json(credential_path)
    _require(set(raw) == READ_CREDENTIAL_FIELDS, "READ_CREDENTIAL_FIELDS_MISMATCH")
    _require(raw.get("schema") == READ_CREDENTIAL_SCHEMA, "READ_CREDENTIAL_SCHEMA_MISMATCH")
    reader = raw.get("reader")
    channel = raw.get("channel")
    _require(isinstance(reader, str) and reader.strip(), "READ_READER_REQUIRED")
    _require(isinstance(channel, str) and channel.strip(), "READ_CHANNEL_REQUIRED")
    job_root_raw = raw.get("job_root")
    _require(isinstance(job_root_raw, str) and job_root_raw, "READ_JOB_ROOT_REQUIRED")
    job_root = Path(job_root_raw).resolve()
    day = raw.get("market_date")
    _require(isinstance(day, str) and day, "READ_MARKET_DATE_REQUIRED")
    observed = raw.get("observed")
    _require(
        isinstance(observed, dict) and set(observed) == OBSERVED_FIELDS,
        "READ_OBSERVED_FIELDS_MISMATCH",
    )
    clock_start, clock_end = _clock_field(raw.get("clock"), "READ_CLOCK_INVALID")
    index_path = job_root / "DATES.json"
    _require(index_path.is_file(), "READ_DATES_INDEX_ABSENT")
    actual_dates = _sha256_prefixed_file(index_path)
    _require(observed.get("dates_sha256") == actual_dates, "READ_DATES_BYTES_CHANGED")
    index = _read_json(index_path)
    entry = index.get("dates", {}).get(day)
    _require(isinstance(entry, dict), "READ_ENTRY_MISSING")
    core_root = Path(str(entry.get("core"))).resolve()
    context = validate_core_context(core_root=core_root, day=day, member_ids=member_ids)
    _require(
        observed.get("core_receipt_sha256") == context.receipt_sha256,
        "READ_RECEIPT_BYTES_CHANGED",
    )
    _require(
        observed.get("manifest_sha256") == context.manifest_sha256,
        "READ_MANIFEST_BYTES_CHANGED",
    )
    pointer_path = job_root / "CURRENT_DAILY_CORE_BASE24.json"
    actual_pointer = _sha256_prefixed_file(pointer_path) if pointer_path.is_file() else None
    _require(
        observed.get("current_pointer_sha256") == actual_pointer,
        "READ_POINTER_BYTES_CHANGED",
    )
    observed_members = observed.get("members")
    _require(isinstance(observed_members, list), "READ_MEMBERS_INVALID")
    actual_members = {row["member_id"]: row for row in context.members}
    observed_map = {}
    for row in observed_members:
        _require(isinstance(row, dict), "READ_MEMBER_ROW_INVALID")
        member_id = row.get("member_id")
        _require(
            isinstance(member_id, str) and member_id in actual_members, "READ_MEMBER_UNKNOWN"
        )
        observed_map[member_id] = row
    _require(set(observed_map) == set(actual_members), "READ_MEMBER_CLOSURE_INCOMPLETE")
    for member_id, row in observed_map.items():
        actual = actual_members[member_id]
        _require(row.get("sha256") == actual["sha256"], "READ_MEMBER_BYTES_CHANGED")
        _require(row.get("size_bytes") == actual["size_bytes"], "READ_MEMBER_SIZE_CHANGED")
    return {
        "schema": READ_CREDENTIAL_SCHEMA,
        "reader": reader,
        "channel": channel,
        "job_root": str(job_root),
        "market_date": day,
        "clock": {"start": clock_start.isoformat(), "end": clock_end.isoformat()},
        "core_root": str(core_root),
        "context": context,
        "observed": dict(observed),
        "credential_sha256": _sha256_prefixed_file(credential_path),
    }


def _binding_from_context(
    *,
    context: CoreContext,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
) -> dict[str, Any]:
    return {
        "market_date": context.day,
        "purpose_id": purpose_id,
        "consumer_id": consumer_id,
        "m0_ref": m0_ref,
        "descriptor_sha256": context.receipt_sha256,
        "manifest_sha256": context.manifest_sha256,
        "member_ids": sorted(row["member_id"] for row in context.members),
    }


def _require_same_binding(left: dict[str, Any], right: dict[str, Any], reason: str) -> None:
    for key in sorted(COMMON_BINDING_FIELDS):
        _require(left.get(key) == right.get(key), reason)


def prepare_validation_complete(
    *,
    evidence_id: str,
    core_root: Path,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str],
    subject: str,
    validation_result: str,
    clock_start: datetime,
    clock_end: datetime,
) -> dict[str, Any]:
    """Prepare one validation_complete attestation bound to actual core-receipt bytes.

    The Core build receipt is used only for this validation semantics: day, core path,
    manifest and member closure are re-verified through the receipt contract before any
    payload is produced.
    """
    context = validate_core_context(core_root=core_root, day=day, member_ids=member_ids)
    binding = _binding_from_context(
        context=context,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
    )
    _require(validation_result == "PASS", "VALIDATION_RESULT_NOT_PASS")
    _require_clock(clock_start, clock_end)
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "validation_complete",
        "binding": binding,
        "action": {"type": "validation_complete", "subject": subject, "result": "PASS"},
        "core_receipt_sha256": context.receipt_sha256,
        "clock": {
            "start": clock_start.isoformat(),
            "end": clock_end.isoformat(),
            "evidence_ref": evidence_id,
            "semantic": "validation_complete",
        },
    }


def prepare_publication_commit(
    *,
    evidence_id: str,
    commit_credential_path: Path,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str] = ("dwd_security_bar", "dwd_trading_calendar"),
) -> dict[str, Any]:
    """Prepare one publication_commit attestation from the occurred commit credential.

    Event, publisher, channel and the action clock are taken from the verified commit
    credential, never from caller strings. The committed state is re-verified on real
    bytes; without a byte-consistent occurred commit this preparation fails closed.
    """
    commit = verify_commit_credential(
        credential_path=commit_credential_path, member_ids=member_ids
    )
    context = commit["context"]
    binding = _binding_from_context(
        context=context,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
    )
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "publication_commit",
        "binding": binding,
        "action": {
            "type": "publication_commit",
            "event": commit["event"],
            "publisher": commit["publisher"],
            "channel": commit["channel"],
            "committed_descriptor_sha256": context.receipt_sha256,
            "committed_manifest_sha256": context.manifest_sha256,
        },
        "clock": {
            "start": commit["clock"]["start"],
            "end": commit["clock"]["end"],
            "evidence_ref": evidence_id,
            "semantic": "publication_commit",
        },
    }


def prepare_consumer_channel_visible(
    *,
    evidence_id: str,
    commit_credential_path: Path,
    read_credential_path: Path,
    publication_attestation_path: Path,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str] = ("dwd_security_bar", "dwd_trading_calendar"),
) -> dict[str, Any]:
    """Prepare one visibility attestation from verified commit and read credentials.

    The same commit credential must verify, the same-channel read credential must
    re-verify against the present bytes, the publication attestation must bind the same
    version, and the read clock must not precede the commit clock end. Same day, same
    members, same version, channel and causality are all verified on real bytes.
    """
    commit = verify_commit_credential(
        credential_path=commit_credential_path, member_ids=member_ids
    )
    read = verify_read_credential(credential_path=read_credential_path, member_ids=member_ids)
    _require(read["channel"] == commit["channel"], "VISIBILITY_CHANNEL_MISMATCH")
    _require(read["market_date"] == commit["market_date"], "VISIBILITY_DATE_MISMATCH")
    _require(read["core_root"] == commit["core_root"], "VISIBILITY_CORE_MISMATCH")
    _require(
        read["observed"]["core_receipt_sha256"] == commit["context"].receipt_sha256
        and read["observed"]["manifest_sha256"] == commit["context"].manifest_sha256,
        "VISIBILITY_VERSION_MISMATCH",
    )
    publication = _read_json(publication_attestation_path)
    _require(publication.get("schema") == ATTESTATION_SCHEMA, "PUBLICATION_SCHEMA_MISMATCH")
    _require(
        publication.get("semantic") == "publication_commit", "PUBLICATION_SEMANTIC_MISMATCH"
    )
    publication_id = publication.get("evidence_id")
    _require(isinstance(publication_id, str) and publication_id, "PUBLICATION_ID_REQUIRED")
    pub_binding = publication.get("binding")
    context = commit["context"]
    binding = _binding_from_context(
        context=context,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
    )
    _require(
        isinstance(pub_binding, dict) and set(pub_binding) == COMMON_BINDING_FIELDS,
        "PUBLICATION_BINDING_FIELDS_MISMATCH",
    )
    _require_same_binding(binding, dict(pub_binding), "PUBLICATION_BINDING_MISMATCH")
    pub_clock = publication.get("clock")
    _require(
        isinstance(pub_clock, dict)
        and pub_clock.get("evidence_ref") == publication_id
        and pub_clock.get("start") == commit["clock"]["start"]
        and pub_clock.get("end") == commit["clock"]["end"],
        "VISIBILITY_PUBLICATION_CLOCK_MISMATCH",
    )
    _require(
        _instant(commit["clock"]["end"]) <= _instant(read["clock"]["start"]),
        "VISIBILITY_BEFORE_PUBLICATION",
    )
    pub_action = publication.get("action")
    _require(
        isinstance(pub_action, dict)
        and pub_action.get("committed_descriptor_sha256") == context.receipt_sha256
        and pub_action.get("committed_manifest_sha256") == context.manifest_sha256
        and pub_action.get("event") == commit["event"]
        and pub_action.get("channel") == commit["channel"],
        "VISIBILITY_PUBLICATION_VERSION_MISMATCH",
    )
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "consumer_channel_visible",
        "binding": binding,
        "action": {
            "type": "consumer_channel_visible",
            "event": commit["event"],
            "channel": commit["channel"],
            "consumer_id": consumer_id,
            "observed_descriptor_sha256": context.receipt_sha256,
            "observed_manifest_sha256": context.manifest_sha256,
            "publication_evidence_id": publication_id,
        },
        "clock": {
            "start": read["clock"]["start"],
            "end": read["clock"]["end"],
            "evidence_ref": evidence_id,
            "semantic": "consumer_channel_visible",
        },
    }


def prepare_upstream_chain_attestation(
    *,
    evidence_id: str,
    verification: dict[str, Any],
    clock_start: datetime,
    clock_end: datetime,
) -> dict[str, Any]:
    """Prepare one source_artifact_known attestation only from a byte-verified chain.

    COMPLETE requires every member byte-verified plus per-lane lineage verified through
    byte-bound handoff originals. A first version carries no predecessors only when the
    authoritative declaration is present in the verified lineage input.
    """
    _require(verification.get("schema") == VERIFY_SCHEMA, "VERIFICATION_SCHEMA_MISMATCH")
    _require(
        verification.get("status") == "VERIFIED" and not verification.get("artifact_failures"),
        "UPSTREAM_CHAIN_NOT_BYTE_VERIFIED",
    )
    lineage_rows = verification.get("lineage")
    _require(
        isinstance(lineage_rows, list)
        and lineage_rows
        and all(row.get("status") == "VERIFIED" for row in lineage_rows),
        "UPSTREAM_LINEAGE_NOT_VERIFIED",
    )
    artifacts = verification.get("artifacts")
    _require(isinstance(artifacts, list) and artifacts, "VERIFIED_ARTIFACTS_REQUIRED")
    rows = [
        {
            "lane": artifact["lane"],
            "name": artifact["name"],
            "release_id": artifact["release_id"],
            "source_revision": artifact["source_revision"],
            "predecessor_revisions": list(artifact.get("predecessor_revisions") or []),
        }
        for artifact in artifacts
    ]
    member_rows = verification.get("members")
    _require(
        isinstance(member_rows, list)
        and member_rows
        and all(row.get("state") == "VERIFIED" for row in member_rows),
        "UPSTREAM_MEMBERS_NOT_VERIFIED",
    )
    binding = {
        "market_date": verification["market_date"],
        "purpose_id": verification["purpose_id"],
        "consumer_id": verification["consumer_id"],
        "m0_ref": verification.get("m0_ref"),
        "descriptor_sha256": verification["core_receipt_sha256"],
        "manifest_sha256": verification["manifest_sha256"],
        "member_ids": sorted(row["member_id"] for row in member_rows),
    }
    _require_clock(clock_start, clock_end)
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "source_artifact_known",
        "binding": binding,
        "action": {"type": "upstream_release_chain", "chain_state": "COMPLETE", "artifacts": rows},
        "clock": {
            "start": clock_start.isoformat(),
            "end": clock_end.isoformat(),
            "evidence_ref": evidence_id,
            "semantic": "source_artifact_known",
        },
    }
