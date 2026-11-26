"""Local P10 source-chain verification and evidence-writing preparation for issue 726.

This module is the bounded local verification entry that entitled source loaders can
reuse. It reuses the accepted ODS release contract, the daily-core catalog verifier,
the Core increment verifier, member byte checks and purpose binding to verify one
same-day source chain on real bytes. It also prepares byte-bound
"p10-daily-core-sidecar-attestation.v1" payloads for the validation, publication
and visibility semantics already consumed by the default-off publisher adapter.

Authority boundaries preserved here:

- Configuration names, URIs or timestamps never grant source qualification. A prepared
  attestation only records the verification facts its writer observed. The library gate
  SOURCE_QUALIFICATION_UNBOUND still applies until a formally trusted source loader and
  authorized role binding are qualified and audited.
- Missing upstream linkage evidence stays UNKNOWN; this module never fabricates chain
  completeness and never mutates Core, ODS or pointer files.
- Writing is restricted to the caller-selected output directory inside a temporary or
  evidence root. Core roots, catalog roots and ODS release roots are read-only inputs.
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

VERIFY_SCHEMA = "quanthus.p10.726.source-chain-verification.v1"
ATTESTATION_SCHEMA = "quanthus.p10.daily-core-sidecar-attestation.v1"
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


def _instant(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _require(result.tzinfo is not None, "TIMEZONE_REQUIRED")
    return result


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
    predecessor_revisions: tuple[str, ...] = ()


def _verify_artifact_in_release(
    *,
    lane: str,
    artifact_name: str,
    catalog: dict[str, Any],
    ods_root: Path,
    release_cache: dict[str, tuple[Any, str]],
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
        cached = (verification.release, verification.manifest_sha256)
        release_cache[cache_key] = cached
    release, manifest_sha256 = cached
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
    verified_at: datetime | None = None,
) -> dict[str, Any]:
    """Verify the same-day same-purpose source chain on real bytes, or fail closed.

    Inputs are immutable roots. The report binds the exact core receipt bytes, manifest,
    catalog, releases, artifact SHA256 values, source revisions, native knowledge clocks,
    purpose binding and member closure. Missing or mismatched upstream evidence is a
    stable failure reason; the caller decides UNKNOWN disposition, never a fabricated
    COMPLETE chain.
    """
    _require(sorted(member_ids) == sorted(MEMBER_SOURCE_ARTIFACTS), "MEMBER_CLOSURE_UNSUPPORTED")
    core_root = core_root.resolve()
    catalog_root = catalog_root.resolve()
    receipt_path = core_root.parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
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
    release_cache: dict[str, tuple[Any, str]] = {}
    for member_id in sorted(member_ids):
        lane, artifact_name = MEMBER_SOURCE_ARTIFACTS[member_id]
        lane_row = _catalog_lane(catalog, lane)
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
    member_rows = []
    manifest_files = manifest.get("files")
    _require(isinstance(manifest_files, list), "CORE_FILE_INVENTORY_REQUIRED")
    by_path = {row.get("path"): row for row in manifest_files if isinstance(row, dict)}
    for member_id in sorted(member_ids):
        relative = HARD_MEMBERS[member_id].format(day=day)
        row = by_path.get(relative)
        if row is None:
            member_rows.append({"member_id": member_id, "state": "MISSING", "path": relative})
            continue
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
    core_receipt_sha = _sha256_prefixed_file(receipt_path)
    manifest_sha = _sha256_prefixed_file(core_root / "manifest.json")
    observed_at = verified_at or datetime.now(tz=SHANGHAI)
    status = "VERIFIED" if not artifact_failures else "CHAIN_INCOMPLETE"
    return {
        "schema": VERIFY_SCHEMA,
        "status": status,
        "market_date": day,
        "purpose_id": purpose_id,
        "consumer_id": consumer_id,
        "m0_ref": m0_ref,
        "verified_at": observed_at.isoformat(),
        "core_receipt_sha256": core_receipt_sha,
        "manifest_sha256": manifest_sha,
        "catalog_sha256": catalog_sha,
        "members": member_rows,
        "artifacts": [
            {
                "lane": item.lane,
                "name": item.name,
                "release_id": item.release_id,
                "source_revision": item.source_revision,
                "sha256": item.sha256,
                "size_bytes": item.size_bytes,
                "knowledge_cutoff": item.knowledge_cutoff,
                "predecessor_revisions": list(item.predecessor_revisions),
            }
            for item in artifacts
        ],
        "artifact_failures": artifact_failures,
        "qualification_boundary": (
            "byte verification is not source qualification; SOURCE_QUALIFICATION_UNBOUND "
            "applies until a formally trusted loader and authorized role binding are qualified"
        ),
    }


def _binding(
    *,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    descriptor_sha256: str,
    manifest_sha256: str,
    member_ids: tuple[str, ...] | list[str],
) -> dict[str, Any]:
    return {
        "market_date": day,
        "purpose_id": purpose_id,
        "consumer_id": consumer_id,
        "m0_ref": m0_ref,
        "descriptor_sha256": descriptor_sha256,
        "manifest_sha256": manifest_sha256,
        "member_ids": sorted(member_ids),
    }


def _verify_binding_facts(*, binding: dict[str, Any], core_root: Path) -> None:
    """Re-verify binding identity against real core bytes before writing evidence."""
    receipt_path = core_root.resolve().parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
    _require(
        binding["descriptor_sha256"] == _sha256_prefixed_file(receipt_path),
        "BINDING_DESCRIPTOR_NOT_CORE_RECEIPT_BYTES",
    )
    _require(
        binding["manifest_sha256"] == _sha256_prefixed_file(core_root.resolve() / "manifest.json"),
        "BINDING_MANIFEST_NOT_CORE_MANIFEST_BYTES",
    )


def write_attestation(path: Path, payload: dict[str, Any]) -> dict[str, str]:
    """Atomically write one prepared attestation and return its byte identity."""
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
    _write_atomic(path, _canonical_bytes(payload))
    return {"path": str(path), "uri": _file_uri(path), "sha256": _sha256_prefixed_file(path)}


def _require_clock(clock_start: datetime, clock_end: datetime) -> None:
    _require(clock_start.tzinfo is not None and clock_end.tzinfo is not None, "TIMEZONE_REQUIRED")
    _require(clock_start <= clock_end, "CLOCK_INTERVAL_REVERSED")


def _binding_for_core(
    *,
    core_root: Path,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str],
) -> dict[str, Any]:
    receipt_path = core_root.resolve().parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
    binding = _binding(
        day=day,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
        descriptor_sha256=_sha256_prefixed_file(receipt_path),
        manifest_sha256=_sha256_prefixed_file(core_root.resolve() / "manifest.json"),
        member_ids=member_ids,
    )
    _verify_binding_facts(binding=binding, core_root=core_root)
    return binding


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
    """Prepare one validation_complete attestation bound to actual core-receipt bytes."""
    binding = _binding_for_core(
        core_root=core_root,
        day=day,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
        member_ids=member_ids,
    )
    _require(validation_result == "PASS", "VALIDATION_RESULT_NOT_PASS")
    _require_clock(clock_start, clock_end)
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "validation_complete",
        "binding": binding,
        "action": {"type": "validation_complete", "subject": subject, "result": "PASS"},
        "core_receipt_sha256": binding["descriptor_sha256"],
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
    core_root: Path,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str],
    publisher: str,
    channel: str,
    event: str = "PUBLISH",
    clock_start: datetime,
    clock_end: datetime,
) -> dict[str, Any]:
    """Prepare one publication_commit attestation bound to occurred Core commit bytes."""
    binding = _binding_for_core(
        core_root=core_root,
        day=day,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
        member_ids=member_ids,
    )
    _require(event in {"PUBLISH", "REVISE", "WITHDRAW"}, "INVALID_VERSION_EVENT")
    _require_clock(clock_start, clock_end)
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "publication_commit",
        "binding": binding,
        "action": {
            "type": "publication_commit",
            "event": event,
            "publisher": publisher,
            "channel": channel,
            "committed_descriptor_sha256": binding["descriptor_sha256"],
            "committed_manifest_sha256": binding["manifest_sha256"],
        },
        "clock": {
            "start": clock_start.isoformat(),
            "end": clock_end.isoformat(),
            "evidence_ref": evidence_id,
            "semantic": "publication_commit",
        },
    }


def prepare_consumer_channel_visible(
    *,
    evidence_id: str,
    core_root: Path,
    day: str,
    purpose_id: str,
    consumer_id: str,
    m0_ref: str | None,
    member_ids: tuple[str, ...] | list[str],
    channel: str,
    publication_evidence_id: str,
    publication_attestation_path: Path | None = None,
    event: str = "PUBLISH",
    clock_start: datetime,
    clock_end: datetime,
) -> dict[str, Any]:
    """Prepare one visibility attestation linked to its publication evidence identity."""
    binding = _binding_for_core(
        core_root=core_root,
        day=day,
        purpose_id=purpose_id,
        consumer_id=consumer_id,
        m0_ref=m0_ref,
        member_ids=member_ids,
    )
    _require(event in {"PUBLISH", "REVISE", "WITHDRAW"}, "INVALID_VERSION_EVENT")
    _require(
        isinstance(publication_evidence_id, str) and bool(publication_evidence_id),
        "PUBLICATION_ID_REQUIRED",
    )
    _require_clock(clock_start, clock_end)
    if publication_attestation_path is not None:
        publication = _read_json(publication_attestation_path)
        _require(
            publication.get("evidence_id") == publication_evidence_id,
            "PUBLICATION_LINK_MISMATCH",
        )
        _require(
            publication.get("semantic") == "publication_commit",
            "PUBLICATION_SEMANTIC_MISMATCH",
        )
        pub_binding = publication.get("binding")
        _require(
            isinstance(pub_binding, dict)
            and pub_binding.get("descriptor_sha256") == binding["descriptor_sha256"]
            and pub_binding.get("manifest_sha256") == binding["manifest_sha256"]
            and pub_binding.get("market_date") == day,
            "PUBLICATION_BINDING_MISMATCH",
        )
        pub_clock = publication.get("clock")
        _require(
            isinstance(pub_clock, dict) and _instant(str(pub_clock.get("end"))) <= clock_start,
            "VISIBILITY_BEFORE_PUBLICATION",
        )
    return {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": evidence_id,
        "semantic": "consumer_channel_visible",
        "binding": binding,
        "action": {
            "type": "consumer_channel_visible",
            "event": event,
            "channel": channel,
            "consumer_id": consumer_id,
            "observed_descriptor_sha256": binding["descriptor_sha256"],
            "observed_manifest_sha256": binding["manifest_sha256"],
            "publication_evidence_id": publication_evidence_id,
        },
        "clock": {
            "start": clock_start.isoformat(),
            "end": clock_end.isoformat(),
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
    """Prepare one source_artifact_known attestation only from a byte-verified chain."""
    _require(verification.get("schema") == VERIFY_SCHEMA, "VERIFICATION_SCHEMA_MISMATCH")
    _require(
        verification.get("status") == "VERIFIED" and not verification.get("artifact_failures"),
        "UPSTREAM_CHAIN_NOT_BYTE_VERIFIED",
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
    _require(isinstance(member_rows, list) and member_rows, "VERIFIED_MEMBERS_REQUIRED")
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

