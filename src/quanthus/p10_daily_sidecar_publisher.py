"""Bounded P10 daily-core publisher adapter for the consumer sidecar metadata stream.

The adapter is deliberately narrow and default-off. It consumes an already verified
Base 2.4 Core receipt/manifest and caller-supplied real channel/source evidence,
then appends immutable sidecar events through the accepted library. It never reads
market payload rows, never changes CURRENT/source files, and never promotes a caller
string into source qualification.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.p10_daily_sidecar import (
    SCHEMA,
    ConsumerConfig,
    InputVerification,
    SidecarStore,
    assess,
    canonical,
    input_identity,
    inventory_digest,
    record_id,
)
from quanthus.p10_sidecar_readability import (
    ReadabilityConfig,
    finalize_metadata_readability,
)
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.daily_core_domain import verify_daily_domain_increment
from quanthus.pipelines.securities_warehouse.daily_core_ods_catalog import (
    verify_daily_ods_catalog,
)

ADAPTER_SCHEMA = "quanthus.p10.daily-core-sidecar-publisher-config.v1"
ADAPTER_VERSION = "p10-daily-core-sidecar-publisher-v2"
ATTESTATION_SCHEMA = "quanthus.p10.daily-core-sidecar-attestation.v1"
RESULT_SCHEMA = "quanthus.p10.daily-core-sidecar-publisher-result.v1"
DIAGNOSTIC_SCHEMA = "quanthus.p10.daily-core-sidecar-publisher-diagnostic.v1"
SHANGHAI = ZoneInfo("Asia/Shanghai")
HARD_MEMBERS = {
    "dwd_security_bar": (
        "payload/security_market_observation/dwd_security_bar/market_date={day}/part-00000.parquet"
    ),
    "dwd_trading_calendar": (
        "payload/tradability_state/dwd_trading_calendar/market_date={day}/part-00000.parquet"
    ),
}
MEMBER_SOURCE_ARTIFACTS = {
    "dwd_security_bar": ("market_daily_core", "daily_ohlcv_none_delta"),
    "dwd_trading_calendar": ("market_daily_core", "trading_calendar"),
}
REVISION = re.compile(r"[0-9a-f]{40}")
RECEIPT_NAME = "p10-sidecar-publication.json"
DIAGNOSTICS_NAME = "p10-sidecar-publication-diagnostics.jsonl"
SEMANTICS = {
    "source_artifact_known",
    "validation_complete",
    "publication_commit",
    "consumer_channel_visible",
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
ATTEMPT_VOLATILE_RECEIPT_KEYS = {"appended", "append_state", "receipt", "readability"}


class PublisherAdapterError(ValueError):
    """Stable adapter boundary failure; source/data repair remains outside this module."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise PublisherAdapterError(reason)


def _object(value: Any, reason: str) -> dict[str, Any]:
    _require(isinstance(value, Mapping), reason)
    return dict(value)


def _text(value: Any, reason: str) -> str:
    _require(isinstance(value, str) and bool(value.strip()), reason)
    return str(value)


def _sha_text(value: Any, reason: str = "SHA256_REQUIRED") -> str:
    text = _text(value, reason)
    if text.startswith("sha256:"):
        text = text[7:]
    _require(re.fullmatch(r"[0-9a-f]{64}", text) is not None, reason)
    return "sha256:" + text


def _size_bytes(value: Any) -> int:
    _require(type(value) is int and value >= 0, "INVALID_MEMBER_SIZE")
    assert type(value) is int
    return value


def _instant(value: Any, reason: str = "TIME_REQUIRED") -> datetime:
    text = _text(value, reason)
    try:
        result = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PublisherAdapterError("INVALID_TIME") from exc
    _require(result.tzinfo is not None and result.utcoffset() is not None, "TIMEZONE_REQUIRED")
    return result


def _clock(raw: Any, semantic: str) -> dict[str, str] | None:
    if raw is None:
        return None
    item = _object(raw, "INVALID_CLOCK")
    _require(set(item) == {"start", "end", "evidence_ref", "semantic"}, "INVALID_CLOCK")
    _require(item["semantic"] == semantic, "CLOCK_SEMANTIC_MISMATCH")
    start, end = _instant(item["start"]), _instant(item["end"])
    _require(start <= end, "CLOCK_INTERVAL_REVERSED")
    _text(item["evidence_ref"], "EVIDENCE_REF_REQUIRED")
    return dict(item)


def _safe_member_path(path: str) -> str:
    relative = PurePosixPath(path)
    _require(
        not relative.is_absolute()
        and ".." not in relative.parts
        and "\\" not in path
        and path == relative.as_posix()
        and path not in {"", "."},
        "UNSAFE_MEMBER_PATH",
    )
    return path


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise PublisherAdapterError("EVIDENCE_JSON_UNREADABLE") from exc
    return _object(value, "EVIDENCE_OBJECT_REQUIRED")


def _file_uri(path: Path) -> str:
    return "file://" + str(path.absolute())


def _sha256_prefixed_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


def _sha256_bytes(raw: bytes) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class EvidenceRef:
    """One existing, externally owned attestation. The bytes are read only to bind identity."""

    evidence_id: str
    semantic: str
    path: Path
    covered_member_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _text(self.evidence_id, "EVIDENCE_ID_REQUIRED")
        _require(self.semantic in SEMANTICS, "INVALID_EVIDENCE_SEMANTIC")
        _require(type(self.covered_member_ids) is tuple, "INVALID_EVIDENCE_COVERAGE")
        _require(
            bool(self.covered_member_ids)
            and all(isinstance(item, str) and item for item in self.covered_member_ids)
            and len(set(self.covered_member_ids)) == len(self.covered_member_ids),
            "INVALID_EVIDENCE_COVERAGE",
        )

    def proof(self, descriptor_sha256: str) -> dict[str, Any]:
        return {
            "id": self.evidence_id,
            "kind": "OBSERVED_ATTESTATION",
            "semantic": self.semantic,
            "uri": _file_uri(self.path),
            "sha256": _sha256_prefixed_file(self.path),
            "descriptor_sha256": descriptor_sha256,
            "covered_member_ids": sorted(self.covered_member_ids),
        }


@dataclass(frozen=True)
class VersionEvent:
    """Explicit publisher-owned correction instruction; Core updates never imply it."""

    event: str
    reason: str | None = None
    corrects_record_id: str | None = None

    def __post_init__(self) -> None:
        _require(self.event in {"PUBLISH", "REVISE", "WITHDRAW"}, "INVALID_VERSION_EVENT")
        if self.event == "PUBLISH":
            _require(
                self.reason is None and self.corrects_record_id is None,
                "PUBLISH_EXPLICIT_TARGET_UNEXPECTED",
            )
            return
        _text(self.reason, "VERSION_EVENT_REASON_REQUIRED")
        target = _text(self.corrects_record_id, "VERSION_EVENT_TARGET_REQUIRED")
        _require(
            target.startswith("sha256:")
            and re.fullmatch(r"sha256:[0-9a-f]{64}", target) is not None,
            "INVALID_VERSION_EVENT_TARGET",
        )

    @classmethod
    def from_dict(cls, raw: Any) -> VersionEvent:
        item = _object(raw, "INVALID_VERSION_EVENT")
        return cls(
            _text(item.get("event"), "VERSION_EVENT_REQUIRED"),
            item.get("reason"),
            item.get("corrects_record_id"),
        )


@dataclass(frozen=True)
class PublisherAdapterConfig:
    """Explicit opt-in adapter configuration; absence of this object means disabled."""

    schema: str
    enabled: bool
    consumer_config: ConsumerConfig
    metadata_root: Path
    protected_roots: tuple[Path, ...]
    publisher: str
    channel: str
    purpose_id: str
    decision_cutoff: str
    observation_end: str
    evidence: tuple[EvidenceRef, ...]
    validation_receipt: Path
    catalog_path: Path
    evidence_grade: str = "HISTORICAL_METADATA_ONLY"
    m0_ref: str | None = None
    delivery_id_prefix: str = "p10-daily-core"
    validation_subject: str = "daily_base24_cycle.assemble"
    version_event: VersionEvent | None = None
    readability: ReadabilityConfig | None = None

    def __post_init__(self) -> None:
        _require(self.schema == ADAPTER_SCHEMA, "INVALID_ADAPTER_SCHEMA")
        _require(type(self.enabled) is bool, "ADAPTER_ENABLED_MUST_BE_BOOLEAN")
        _require(isinstance(self.consumer_config, ConsumerConfig), "INVALID_CONSUMER_CONFIG")
        for field in (
            self.publisher,
            self.channel,
            self.purpose_id,
            self.delivery_id_prefix,
            self.validation_subject,
        ):
            _text(field, "ADAPTER_IDENTITY_REQUIRED")
        _require(self.purpose_id == self.consumer_config.purpose_id, "PURPOSE_CONFIG_MISMATCH")
        cutoff = _instant(self.decision_cutoff, "DECISION_CUTOFF_REQUIRED")
        observation = _instant(self.observation_end, "OBSERVATION_END_REQUIRED")
        _require(observation <= cutoff, "OBSERVATION_AFTER_CUTOFF")
        local_observation = observation.astimezone(SHANGHAI)
        _require(
            local_observation.hour == 15
            and local_observation.minute == 0
            and local_observation.second == 0
            and local_observation.microsecond == 0,
            "OBSERVATION_END_NOT_OFFICIAL_CLOSE",
        )
        _require(type(self.evidence) is tuple and bool(self.evidence), "EVIDENCE_REQUIRED")
        ids = [item.evidence_id for item in self.evidence]
        _require(len(ids) == len(set(ids)), "DUPLICATE_EVIDENCE")
        _require(
            self.evidence_grade in {"HISTORICAL_METADATA_ONLY", "SOURCE_OBSERVED"},
            "INVALID_EVIDENCE_GRADE",
        )
        if self.m0_ref is not None:
            _require(_sha_text(self.m0_ref) == self.m0_ref, "INVALID_M0_REFERENCE")
        if self.version_event is not None:
            _require(isinstance(self.version_event, VersionEvent), "INVALID_VERSION_EVENT")
        if self.readability is not None:
            _require(isinstance(self.readability, ReadabilityConfig), "INVALID_READABILITY_CONFIG")

    @classmethod
    def from_file(cls, path: Path) -> PublisherAdapterConfig:
        raw = _read_json(path)
        base = path.parent

        def embedded_or_path(value: Any, key: str) -> Any:
            if isinstance(value, Mapping):
                return dict(value)
            if isinstance(value, str):
                candidate = Path(value)
                if not candidate.is_absolute():
                    candidate = base / candidate
                return _read_json(candidate)
            raise PublisherAdapterError(key.upper() + "_REQUIRED")

        consumer_raw = embedded_or_path(raw.get("consumer_config"), "consumer_config")
        evidence_rows = raw.get("evidence")
        _require(isinstance(evidence_rows, list) and bool(evidence_rows), "EVIDENCE_REQUIRED")
        assert isinstance(evidence_rows, list)
        evidence = []
        for row in evidence_rows:
            item = _object(row, "INVALID_EVIDENCE_CONFIG")
            evidence_path = Path(_text(item.get("path"), "EVIDENCE_PATH_REQUIRED"))
            if not evidence_path.is_absolute():
                evidence_path = base / evidence_path
            evidence.append(
                EvidenceRef(
                    _text(item.get("id"), "EVIDENCE_ID_REQUIRED"),
                    _text(item.get("semantic"), "EVIDENCE_SEMANTIC_REQUIRED"),
                    evidence_path,
                    tuple(item.get("covered_member_ids", ())),
                )
            )
        validation_receipt = Path(
            _text(raw.get("validation_receipt"), "VALIDATION_RECEIPT_REQUIRED")
        )
        if not validation_receipt.is_absolute():
            validation_receipt = base / validation_receipt
        metadata_root = Path(_text(raw.get("metadata_root"), "METADATA_ROOT_REQUIRED"))
        if not metadata_root.is_absolute():
            metadata_root = base / metadata_root
        catalog_path = Path(_text(raw.get("catalog"), "CORE_CATALOG_REQUIRED"))
        if not catalog_path.is_absolute():
            catalog_path = base / catalog_path
        protected = tuple(
            Path(item) if Path(item).is_absolute() else base / item
            for item in raw.get("protected_roots", [])
        )
        catalog_path = catalog_path.resolve()
        protected = tuple(item.resolve() for item in (*protected, catalog_path))
        version_event = raw.get("version_event")
        return cls(
            schema=_text(raw.get("schema"), "ADAPTER_SCHEMA_REQUIRED"),
            enabled=raw.get("enabled") is True,
            consumer_config=ConsumerConfig.from_dict(consumer_raw),
            metadata_root=metadata_root,
            protected_roots=protected,
            publisher=_text(raw.get("publisher"), "PUBLISHER_REQUIRED"),
            channel=_text(raw.get("channel"), "CHANNEL_REQUIRED"),
            purpose_id=_text(raw.get("purpose_id"), "PURPOSE_REQUIRED"),
            decision_cutoff=_text(raw.get("decision_cutoff"), "DECISION_CUTOFF_REQUIRED"),
            observation_end=_text(raw.get("observation_end"), "OBSERVATION_END_REQUIRED"),
            evidence=tuple(evidence),
            validation_receipt=validation_receipt,
            catalog_path=catalog_path,
            evidence_grade=raw.get("evidence_grade", "HISTORICAL_METADATA_ONLY"),
            m0_ref=raw.get("m0_ref"),
            delivery_id_prefix=raw.get("delivery_id_prefix", "p10-daily-core"),
            validation_subject=raw.get("validation_subject", "daily_base24_cycle.assemble"),
            version_event=(
                VersionEvent.from_dict(version_event) if version_event is not None else None
            ),
            readability=(
                ReadabilityConfig.from_dict(raw.get("readability"))
                if raw.get("readability") is not None
                else None
            ),
        )


def load_optional_adapter_config(cycle_config: Mapping[str, Any]) -> PublisherAdapterConfig | None:
    """Read the explicit cycle key. Missing/null means the publisher seam is off."""
    raw = cycle_config.get("p10_daily_sidecar_publisher")
    if raw is None:
        return None
    item = _object(raw, "INVALID_PUBLISHER_SEAM_CONFIG")
    _require(item.get("enabled") is True, "PUBLISHER_SEAM_NOT_EXPLICITLY_ENABLED")
    path = Path(_text(item.get("config"), "PUBLISHER_SEAM_CONFIG_REQUIRED"))
    return PublisherAdapterConfig.from_file(path)


def _catalog_lane(catalog: Mapping[str, Any], lane: str) -> Mapping[str, Any]:
    lanes = catalog.get("lanes")
    _require(isinstance(lanes, list), "CORE_CATALOG_LANES_REQUIRED")
    assert isinstance(lanes, list)
    matches = [item for item in lanes if isinstance(item, Mapping) and item.get("lane") == lane]
    _require(len(matches) == 1, "CORE_CATALOG_LANE_MISSING")
    return matches[0]


def _catalog_artifact(
    catalog: Mapping[str, Any], lane: str, artifact_name: str
) -> Mapping[str, Any]:
    lane_row = _catalog_lane(catalog, lane)
    artifacts = lane_row.get("artifacts")
    _require(isinstance(artifacts, list), "CORE_CATALOG_ARTIFACTS_REQUIRED")
    assert isinstance(artifacts, list)
    matches = [
        item
        for item in artifacts
        if isinstance(item, Mapping) and item.get("name") == artifact_name
    ]
    _require(len(matches) == 1, "CORE_SOURCE_ARTIFACT_MISSING")
    return matches[0]


def _source_fact(catalog: Mapping[str, Any], lane: str, artifact_name: str) -> tuple[str, datetime]:
    artifact = _catalog_artifact(catalog, lane, artifact_name)
    revision = _text(artifact.get("source_revision"), "SOURCE_REVISION_REQUIRED")
    release_id = _text(_catalog_lane(catalog, lane).get("release_id"), "SOURCE_RELEASE_ID_REQUIRED")
    cutoff = _instant(artifact.get("knowledge_cutoff"), "SOURCE_KNOWLEDGE_CUTOFF_REQUIRED")
    return f"{lane}/{artifact_name}/{release_id}/{revision}", cutoff


def _core_member_rows(
    core_root: Path, day: str, config: ConsumerConfig, catalog: Mapping[str, Any]
) -> list[dict[str, Any]]:
    manifest = _read_json(core_root / "manifest.json")
    files = manifest.get("files")
    _require(isinstance(files, list), "CORE_FILE_INVENTORY_REQUIRED")
    assert isinstance(files, list)
    by_path: dict[str, Mapping[str, Any]] = {}
    for row in files:
        _require(isinstance(row, Mapping), "INVALID_CORE_FILE_ROW")
        path = _safe_member_path(_text(row.get("path"), "CORE_FILE_PATH_REQUIRED"))
        _require(path not in by_path, "DUPLICATE_CORE_FILE_PATH")
        by_path[path] = row
    rows = []
    for member_id, required in sorted(config.requirements):
        template = HARD_MEMBERS.get(member_id)
        if template is None:
            if required:
                raise PublisherAdapterError("UNSUPPORTED_HARD_MEMBER")
            continue
        path = template.format(day=day)
        row = by_path.get(path)
        if row is None:
            if required:
                raise PublisherAdapterError("REQUIRED_CORE_MEMBER_MISSING")
            continue
        lane, artifact_name = MEMBER_SOURCE_ARTIFACTS[member_id]
        source_version, source_cutoff = _source_fact(catalog, lane, artifact_name)
        rows.append(
            {
                "id": member_id,
                "path": path,
                "sha256": _sha_text(row.get("sha256"), "CORE_MEMBER_SHA_INVALID"),
                "size_bytes": _size_bytes(row.get("size_bytes")),
                "required": required,
                "source_version": source_version,
                "state": "PRESENT",
                "unavailable_reason": None,
                "source_available_at": {
                    "start": source_cutoff.isoformat(),
                    "end": source_cutoff.isoformat(),
                    "evidence_ref": "core-catalog",
                    "semantic": "source_artifact_known",
                },
                "validated_at": None,
                "available_at": None,
            }
        )
    _require(bool(rows), "NO_SCOPED_CORE_MEMBERS")
    return rows


def _evidence_map(config: PublisherAdapterConfig, semantic: str) -> list[EvidenceRef]:
    return [item for item in config.evidence if item.semantic == semantic]


def _covering_evidence(
    config: PublisherAdapterConfig, semantic: str, member_ids: set[str]
) -> EvidenceRef | None:
    candidates = [
        item
        for item in _evidence_map(config, semantic)
        if member_ids <= set(item.covered_member_ids)
    ]
    if len(candidates) > 1:
        raise PublisherAdapterError("AMBIGUOUS_EVIDENCE_COVERAGE")
    return candidates[0] if candidates else None


def _core_context(*, entry: Mapping[str, Any], adapter: PublisherAdapterConfig) -> dict[str, Any]:
    day = _text(entry.get("market_date"), "MARKET_DATE_REQUIRED")
    observation_date = _instant(adapter.observation_end).astimezone(SHANGHAI).date().isoformat()
    _require(observation_date == day, "OBSERVATION_DATE_MISMATCH")
    cutoff_date = _instant(adapter.decision_cutoff).astimezone(SHANGHAI).date().isoformat()
    _require(cutoff_date == day, "DECISION_CUTOFF_DATE_MISMATCH")
    m0_ref = adapter.m0_ref or adapter.consumer_config.m0_ref
    _require(m0_ref is not None, "M0_REFERENCE_REQUIRED")
    _require(
        adapter.consumer_config.m0_ref is None or adapter.consumer_config.m0_ref == m0_ref,
        "M0_REFERENCE_MISMATCH",
    )
    core_root = Path(_text(entry.get("core"), "CORE_PATH_REQUIRED"))
    verified = verify_daily_domain_increment(core_root)
    _require(str(verified.market_date) == day, "CORE_MARKET_DATE_MISMATCH")
    _require(
        verified.manifest_sha256 == entry.get("core_manifest_sha256"), "CORE_MANIFEST_MISMATCH"
    )
    receipt_path = core_root.parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
    receipt = _read_json(receipt_path)
    comparable = {
        key: value for key, value in receipt.items() if key not in {"status", "completed_at"}
    }
    entry_comparable = {key: value for key, value in dict(entry).items() if key in comparable}
    for key, value in entry_comparable.items():
        _require(comparable.get(key) == value, "CORE_RECEIPT_ENTRY_MISMATCH")
    catalog_root = adapter.catalog_path
    if catalog_root.is_file() and catalog_root.name == "catalog.json":
        catalog_root = catalog_root.parent
    verified_catalog = verify_daily_ods_catalog(catalog_root)
    _require(str(verified_catalog.market_date) == day, "CORE_CATALOG_DATE_MISMATCH")
    catalog = _read_json(catalog_root / "catalog.json")
    manifest = _read_json(core_root / "manifest.json")
    _require(
        manifest.get("catalog_sha256") == _sha256_prefixed_file(catalog_root / "catalog.json"),
        "CORE_CATALOG_MANIFEST_MISMATCH",
    )
    selected_releases = _object(
        manifest.get("selected_releases"), "CORE_SELECTED_RELEASES_REQUIRED"
    )
    for lane in ("market_daily_core", "calendar_daily_events"):
        lane_row = _catalog_lane(catalog, lane)
        selected = _object(selected_releases.get(lane), "CORE_SELECTED_RELEASE_MISSING")
        _require(
            selected.get("release_id") == lane_row.get("release_id")
            and _sha_text(selected.get("manifest_sha256"))
            == lane_row.get("release_manifest_sha256"),
            "CORE_RELEASE_SELECTION_MISMATCH",
        )
    members = _core_member_rows(core_root, day, adapter.consumer_config, catalog)
    if not any(member["id"] == "dwd_security_bar" for member in members):
        raise PublisherAdapterError("SECURITY_BAR_REQUIRED")
    if not any(member["id"] == "dwd_trading_calendar" for member in members):
        raise PublisherAdapterError("TRADING_CALENDAR_REQUIRED")
    source_ref = {
        "uri": _file_uri(receipt_path),
        "sha256": _sha256_prefixed_file(receipt_path),
    }
    manifest_ref = {
        "uri": _file_uri(core_root / "manifest.json"),
        "sha256": _sha256_prefixed_file(core_root / "manifest.json"),
    }
    member_ids = {item["id"] for item in members}
    return {
        "day": day,
        "core_root": core_root,
        "verified": verified,
        "receipt_path": receipt_path,
        "catalog_root": catalog_root,
        "catalog": catalog,
        "members": members,
        "member_ids": member_ids,
        "source_ref": source_ref,
        "manifest_ref": manifest_ref,
        "descriptor_sha256": source_ref["sha256"],
        "manifest_sha256": manifest_ref["sha256"],
        "m0_ref": m0_ref,
    }


def _binding_context(adapter: PublisherAdapterConfig, context: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "market_date": context["day"],
        "purpose_id": adapter.purpose_id,
        "consumer_id": adapter.consumer_config.consumer_id,
        "m0_ref": context["m0_ref"],
        "descriptor_sha256": context["descriptor_sha256"],
        "manifest_sha256": context["manifest_sha256"],
        "member_ids": sorted(context["member_ids"]),
    }


def _attestation(
    ref: EvidenceRef,
    adapter: PublisherAdapterConfig,
    context: Mapping[str, Any],
    *,
    publication_evidence_id: str | None = None,
    expected_event: str = "PUBLISH",
) -> tuple[dict[str, Any], dict[str, str] | None]:
    """Read one byte-bound attestation and verify intrinsic target, actor and channel fields."""
    raw = _read_json(ref.path)
    _require(raw.get("schema") == ATTESTATION_SCHEMA, "ATTESTATION_SCHEMA_MISMATCH")
    _require(raw.get("evidence_id") == ref.evidence_id, "ATTESTATION_ID_MISMATCH")
    _require(raw.get("semantic") == ref.semantic, "ATTESTATION_SEMANTIC_MISMATCH")
    binding = _object(raw.get("binding"), "ATTESTATION_BINDING_REQUIRED")
    _require(set(binding) == COMMON_BINDING_FIELDS, "ATTESTATION_BINDING_FIELDS_MISMATCH")
    expected = _binding_context(adapter, context)
    for key, value in expected.items():
        actual = binding.get(key)
        if key == "member_ids":
            _require(
                isinstance(actual, list) and sorted(actual) == value,
                "ATTESTATION_MEMBER_CLOSURE_MISMATCH",
            )
        else:
            _require(actual == value, "ATTESTATION_BINDING_MISMATCH")
    _require(
        sorted(ref.covered_member_ids) == expected["member_ids"],
        "ATTESTATION_COVERAGE_NOT_MEMBER_CLOSURE",
    )
    action = _object(raw.get("action"), "ATTESTATION_ACTION_REQUIRED")
    _require(
        action.get("type") == ref.semantic or action.get("type") == "upstream_release_chain",
        "ATTESTATION_ACTION_MISMATCH",
    )
    if ref.semantic == "validation_complete":
        _require(action.get("type") == "validation_complete", "ATTESTATION_ACTION_MISMATCH")
        _require(action.get("subject") == adapter.validation_subject, "VALIDATION_SUBJECT_MISMATCH")
        _require(action.get("result") == "PASS", "VALIDATION_RESULT_NOT_PASS")
        _require(
            _sha_text(raw.get("core_receipt_sha256"), "VALIDATION_CORE_RECEIPT_BINDING_REQUIRED")
            == context["descriptor_sha256"],
            "VALIDATION_CORE_RECEIPT_BINDING_MISMATCH",
        )
    elif ref.semantic == "publication_commit":
        _require(action.get("type") == "publication_commit", "ATTESTATION_ACTION_MISMATCH")
        _require(action.get("event") == expected_event, "PUBLICATION_EVENT_MISMATCH")
        _require(action.get("publisher") == adapter.publisher, "PUBLICATION_ACTOR_MISMATCH")
        _require(action.get("channel") == adapter.channel, "PUBLICATION_CHANNEL_MISMATCH")
        _require(
            _sha_text(
                action.get("committed_descriptor_sha256"), "PUBLICATION_DESCRIPTOR_BINDING_REQUIRED"
            )
            == context["descriptor_sha256"],
            "PUBLICATION_DESCRIPTOR_BINDING_MISMATCH",
        )
        _require(
            _sha_text(
                action.get("committed_manifest_sha256"), "PUBLICATION_MANIFEST_BINDING_REQUIRED"
            )
            == context["manifest_sha256"],
            "PUBLICATION_MANIFEST_BINDING_MISMATCH",
        )
    elif ref.semantic == "consumer_channel_visible":
        _require(action.get("type") == "consumer_channel_visible", "ATTESTATION_ACTION_MISMATCH")
        _require(action.get("event") == expected_event, "VISIBILITY_EVENT_MISMATCH")
        _require(action.get("channel") == adapter.channel, "VISIBILITY_CHANNEL_MISMATCH")
        _require(
            action.get("consumer_id") == adapter.consumer_config.consumer_id,
            "VISIBILITY_CONSUMER_MISMATCH",
        )
        _require(
            _sha_text(
                action.get("observed_descriptor_sha256"), "VISIBILITY_DESCRIPTOR_BINDING_REQUIRED"
            )
            == context["descriptor_sha256"],
            "VISIBILITY_DESCRIPTOR_BINDING_MISMATCH",
        )
        _require(
            _sha_text(
                action.get("observed_manifest_sha256"), "VISIBILITY_MANIFEST_BINDING_REQUIRED"
            )
            == context["manifest_sha256"],
            "VISIBILITY_MANIFEST_BINDING_MISMATCH",
        )
        if publication_evidence_id is not None:
            _require(
                action.get("publication_evidence_id") == publication_evidence_id,
                "VISIBILITY_PUBLICATION_LINK_MISMATCH",
            )
    elif ref.semantic == "source_artifact_known":
        _require(
            action.get("type") == "upstream_release_chain",
            "FREE_SOURCE_CLOCK_EVIDENCE_NOT_ACCEPTED",
        )
    clock = _clock(raw.get("clock"), ref.semantic)
    if clock is not None:
        _require(clock["evidence_ref"] == ref.evidence_id, "CLOCK_EVIDENCE_REF_MISMATCH")
    return raw, clock


def _validation_attestation(
    config: PublisherAdapterConfig, context: Mapping[str, Any]
) -> tuple[EvidenceRef, dict[str, Any], str, str]:
    covered = set(context["member_ids"])
    validation_evidence = _covering_evidence(config, "validation_complete", covered)
    _require(
        validation_evidence is not None and validation_evidence.path == config.validation_receipt,
        "VALIDATION_RECEIPT_NOT_IN_EVIDENCE_CLOSURE",
    )
    assert validation_evidence is not None
    raw, clock = _attestation(validation_evidence, config, context)
    _require(clock is not None, "VERIFICATION_CLOCK_REQUIRED")
    assert clock is not None
    _text(raw.get("evidence_id"), "VERIFICATION_ID_REQUIRED")
    return validation_evidence, raw, clock["start"], clock["end"]


def _publication_clock(
    config: PublisherAdapterConfig,
    context: Mapping[str, Any],
    member_ids: set[str],
    *,
    expected_event: str = "PUBLISH",
) -> tuple[EvidenceRef | None, dict[str, str] | None]:
    evidence = _covering_evidence(config, "publication_commit", member_ids)
    if evidence is None:
        return None, None
    _, clock = _attestation(evidence, config, context, expected_event=expected_event)
    return evidence, clock


def _visibility_clock(
    config: PublisherAdapterConfig,
    context: Mapping[str, Any],
    member_ids: set[str],
    publication_evidence: EvidenceRef | None,
    *,
    expected_event: str = "PUBLISH",
) -> tuple[EvidenceRef | None, dict[str, str] | None]:
    evidence = _covering_evidence(config, "consumer_channel_visible", member_ids)
    if evidence is None:
        return None, None
    publication_id = publication_evidence.evidence_id if publication_evidence is not None else None
    _, clock = _attestation(
        evidence,
        config,
        context,
        publication_evidence_id=publication_id,
        expected_event=expected_event,
    )
    return evidence, clock


def _apply_clocks(
    members: list[dict[str, Any]],
    config: PublisherAdapterConfig,
    context: Mapping[str, Any],
    validation_clock: dict[str, str],
    publication_evidence: EvidenceRef | None,
    *,
    expected_event: str = "PUBLISH",
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    member_ids = {item["id"] for item in members}
    visible_evidence, visible_clock = _visibility_clock(
        config, context, member_ids, publication_evidence, expected_event=expected_event
    )
    covered_visible: tuple[str, ...] = ()
    if visible_clock is not None and visible_evidence is not None:
        covered_visible = visible_evidence.covered_member_ids
    for item in members:
        item["validated_at"] = dict(validation_clock)
        if visible_clock is not None and item["id"] in covered_visible:
            item["available_at"] = dict(visible_clock)
    source_times = [item.get("source_available_at") for item in members]
    source_clock = None
    if source_times and all(item is not None for item in source_times):
        start = max(_instant(item["start"]) for item in source_times if item is not None)
        end = max(_instant(item["end"]) for item in source_times if item is not None)
        source_clock = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "evidence_ref": "core-catalog",
            "semantic": "source_artifact_known",
        }
    return source_clock, visible_clock


def _upstream_chain_state(
    config: PublisherAdapterConfig,
    context: Mapping[str, Any],
    member_ids: set[str],
) -> str:
    """Upstream supplier chain is unknown unless byte-bound full-chain evidence matches.

    The complete chain must match the catalog release and source revision exactly.
    """
    evidence = _covering_evidence(config, "source_artifact_known", member_ids)
    if evidence is None:
        return "UNKNOWN"
    raw, _ = _attestation(evidence, config, context)
    action = _object(raw.get("action"), "ATTESTATION_ACTION_REQUIRED")
    rows = action.get("artifacts")
    _require(isinstance(rows, list), "UPSTREAM_CHAIN_ARTIFACTS_REQUIRED")
    assert isinstance(rows, list)
    expected = set()
    for member in context["members"]:
        lane, artifact_name = MEMBER_SOURCE_ARTIFACTS[member["id"]]
        artifact = _catalog_artifact(context["catalog"], lane, artifact_name)
        lane_row = _catalog_lane(context["catalog"], lane)
        expected.add(
            (
                lane,
                artifact_name,
                _text(lane_row.get("release_id"), "SOURCE_RELEASE_ID_REQUIRED"),
                _text(artifact.get("source_revision"), "SOURCE_REVISION_REQUIRED"),
            )
        )
    actual = set()
    for row in rows:
        item = _object(row, "INVALID_UPSTREAM_CHAIN_ROW")
        key = (
            _text(item.get("lane"), "UPSTREAM_CHAIN_LANE_REQUIRED"),
            _text(item.get("name"), "UPSTREAM_CHAIN_ARTIFACT_REQUIRED"),
            _text(item.get("release_id"), "UPSTREAM_CHAIN_RELEASE_REQUIRED"),
            _text(item.get("source_revision"), "UPSTREAM_CHAIN_REVISION_REQUIRED"),
        )
        _require(key not in actual, "DUPLICATE_UPSTREAM_CHAIN_ARTIFACT")
        actual.add(key)
        predecessors = item.get("predecessor_revisions")
        _require(
            isinstance(predecessors, list)
            and all(isinstance(value, str) and value for value in predecessors),
            "UPSTREAM_CHAIN_PREDECESSORS_REQUIRED",
        )
    _require(actual == expected, "UPSTREAM_CHAIN_ARTIFACT_MISMATCH")
    _require(action.get("chain_state") == "COMPLETE", "UPSTREAM_CHAIN_NOT_COMPLETE")
    return "COMPLETE"


def _validation_receipt(
    config: PublisherAdapterConfig,
    record: Mapping[str, Any],
    evidence_id: str,
    start: str,
    end: str,
) -> InputVerification:
    return InputVerification(
        input_identity(record, config.consumer_config),
        evidence_id,
        _file_uri(config.validation_receipt),
        _sha256_prefixed_file(config.validation_receipt),
        start,
        end,
    )


def _delivery_id(adapter: PublisherAdapterConfig, day: str, manifest_sha256: str) -> str:
    return adapter.delivery_id_prefix + ":" + day + ":" + manifest_sha256[7:19]


def _event_type(adapter: PublisherAdapterConfig) -> str:
    return adapter.version_event.event if adapter.version_event is not None else "PUBLISH"


def _revision_fields(
    adapter: PublisherAdapterConfig,
    event: str,
    chain_state: str,
    previous: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if event == "PUBLISH":
        return {
            "state": "COMPLETE",
            "source_chain_state": chain_state,
            "previous_record_id": None,
            "reason": None,
            "replaces_descriptor_sha256": None,
        }
    _require(previous is not None, "PREDECESSOR_REQUIRED")
    assert previous is not None
    assert adapter.version_event is not None
    return {
        "state": "COMPLETE",
        "source_chain_state": chain_state,
        "previous_record_id": previous["record_id"],
        "reason": adapter.version_event.reason,
        "replaces_descriptor_sha256": previous["source"]["descriptor"]["sha256"],
    }


def _build_current_version_record(
    *,
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
    event: str,
    previous: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], InputVerification, dict[str, Any]]:
    """Build one PUBLISH or REVISE record from an already verified immutable Core package."""
    _require(adapter.enabled, "PUBLISHER_ADAPTER_DISABLED")
    context = _core_context(entry=entry, adapter=adapter)
    day = context["day"]
    members = context["members"]
    member_ids = set(context["member_ids"])
    publication_evidence, publication_clock = _publication_clock(
        adapter, context, member_ids, expected_event=event
    )
    catalog_proof: dict[str, Any] = {
        "id": "core-catalog",
        "kind": "OBSERVED_ATTESTATION",
        "semantic": "source_artifact_known",
        "uri": _file_uri(context["catalog_root"] / "catalog.json"),
        "sha256": _sha256_prefixed_file(context["catalog_root"] / "catalog.json"),
        "descriptor_sha256": context["descriptor_sha256"],
        "covered_member_ids": sorted(member_ids),
    }
    chain_state = _upstream_chain_state(adapter, context, member_ids)
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "record_id": "",
        "evidence_grade": adapter.evidence_grade,
        "event": event,
        "binding": {
            "delivery_id": _delivery_id(adapter, day, context["manifest_sha256"]),
            "purpose_id": adapter.purpose_id,
            "market_date": day,
            "decision_cutoff": adapter.decision_cutoff,
            "consumer_id": adapter.consumer_config.consumer_id,
            "m0_ref": context["m0_ref"],
            "observation_end": adapter.observation_end,
        },
        "scope": {"intervals": ["1d"], "references": "required_only"},
        "source": {"descriptor": context["source_ref"], "manifest": context["manifest_ref"]},
        "members": members,
        "publication": {
            "publisher": adapter.publisher,
            "channel": adapter.channel,
            "published_at": publication_clock,
            "visible_at": None,
            "covered_inventory_sha256": inventory_digest(members),
        },
        "evidence": [],
        "revision": _revision_fields(adapter, event, chain_state, previous),
        "consumer_receipt": None,
    }
    if event == "REVISE" and previous is not None:
        old_delivery = previous["binding"]["delivery_id"]
        _require(record["binding"]["delivery_id"] != old_delivery, "REVISION_REQUIRES_NEW_IDENTITY")
        old_sources = {item["id"]: item["source_version"] for item in previous["members"]}
        new_sources = {item["id"]: item["source_version"] for item in members}
        _require(old_sources == new_sources, "REVISION_SOURCE_IDENTITY_CHANGED")
    validation_ref, _, validation_start, validation_end = _validation_attestation(adapter, context)
    validation_clock = {
        "start": validation_start,
        "end": validation_end,
        "evidence_ref": validation_ref.evidence_id,
        "semantic": "validation_complete",
    }
    _, visible_clock = _apply_clocks(
        members,
        adapter,
        context,
        validation_clock,
        publication_evidence,
        expected_event=event,
    )
    record["publication"]["visible_at"] = visible_clock
    proofs: list[dict[str, Any]] = [catalog_proof]
    for proof_source in sorted(adapter.evidence, key=lambda item: item.evidence_id):
        if proof_source.semantic == "source_artifact_known":
            # The only accepted external source proof is the explicitly validated
            # upstream-chain attestation.
            _attestation(proof_source, adapter, context)
        record["evidence"].append(proof_source.proof(context["descriptor_sha256"]))
    record["evidence"] = proofs + record["evidence"]
    record["publication"]["covered_inventory_sha256"] = inventory_digest(members)
    verification = _validation_receipt(
        adapter, record, validation_ref.evidence_id, validation_start, validation_end
    )
    _require(
        input_identity(record, adapter.consumer_config) == verification.input_identity,
        "INPUT_IDENTITY_MISMATCH",
    )
    record["record_id"] = record_id(record)
    return record, verification, context


def _build_withdraw_record(
    *,
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
    previous: Mapping[str, Any],
) -> tuple[dict[str, Any], InputVerification, dict[str, Any]]:
    """Build an explicit whole-version WITHDRAW event against the retained original version."""
    context = _core_context(entry=entry, adapter=adapter)
    _require(
        context["descriptor_sha256"] == previous["source"]["descriptor"]["sha256"]
        and context["manifest_sha256"] == previous["source"]["manifest"]["sha256"],
        "WITHDRAWAL_TARGET_MISMATCH",
    )
    member_ids = set(context["member_ids"])
    publication_evidence, publication_clock = _publication_clock(
        adapter, context, member_ids, expected_event="WITHDRAW"
    )
    validation_ref, _, validation_start, validation_end = _validation_attestation(adapter, context)
    original_clocks = {
        canonical(dict(item["validated_at"])).decode("utf-8")
        for item in previous["members"]
        if item.get("validated_at") is not None
    }
    _require(len(original_clocks) == 1, "WITHDRAWAL_ORIGINAL_VALIDATION_CLOCK_AMBIGUOUS")
    original_clock = json.loads(next(iter(original_clocks)))
    _require(
        original_clock["evidence_ref"] == validation_ref.evidence_id
        and original_clock["start"] == validation_start
        and original_clock["end"] == validation_end
        and _sha256_prefixed_file(validation_ref.path) == previous_verification_sha(previous),
        "WITHDRAWAL_VALIDATION_RECEIPT_CHANGED",
    )
    chain_state = previous["revision"]["source_chain_state"]
    record = json.loads(json.dumps(previous))
    record["record_id"] = ""
    record["event"] = "WITHDRAW"
    record["publication"] = dict(previous["publication"])
    record["publication"]["published_at"] = publication_clock
    _, visible_clock = _visibility_clock(
        adapter,
        context,
        member_ids,
        publication_evidence,
        expected_event="WITHDRAW",
    )
    record["publication"]["visible_at"] = visible_clock
    retained = list(previous["evidence"])
    retained_ids = {item["id"] for item in retained}
    additions = []
    for proof_source in sorted(adapter.evidence, key=lambda item: item.evidence_id):
        if proof_source.semantic in {"publication_commit", "consumer_channel_visible"}:
            _require(
                proof_source.evidence_id not in retained_ids,
                "WITHDRAWAL_EVIDENCE_MUST_BE_NEW",
            )
            additions.append(proof_source.proof(context["descriptor_sha256"]))
    _require(bool(additions), "WITHDRAWAL_PUBLICATION_VISIBILITY_EVIDENCE_REQUIRED")
    record["evidence"] = retained + additions
    record["revision"] = _revision_fields(adapter, "WITHDRAW", chain_state, previous)
    verification = _validation_receipt(
        adapter,
        record,
        validation_ref.evidence_id,
        validation_start,
        validation_end,
    )
    _require(
        input_identity(record, adapter.consumer_config) == verification.input_identity,
        "INPUT_IDENTITY_MISMATCH",
    )
    record["record_id"] = record_id(record)
    return record, verification, context


def previous_verification_sha(previous: Mapping[str, Any]) -> str:
    proof = next(
        (item for item in previous["evidence"] if item["semantic"] == "validation_complete"),
        None,
    )
    _require(proof is not None, "WITHDRAWAL_VALIDATION_PROOF_REQUIRED")
    assert proof is not None
    return str(proof["sha256"])


def build_publish_record(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
) -> tuple[dict[str, Any], InputVerification]:
    """Build one PUBLISH record from an already verified immutable Core package."""
    record, verification, _ = _build_current_version_record(
        entry=entry, adapter=adapter, event="PUBLISH", previous=None
    )
    return record, verification


def build_version_record(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
    previous: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], InputVerification]:
    event = _event_type(adapter)
    if event == "WITHDRAW":
        _require(previous is not None, "PREDECESSOR_REQUIRED")
        assert previous is not None
        record, verification, _ = _build_withdraw_record(
            entry=entry, adapter=adapter, previous=previous
        )
        return record, verification
    record, verification, _ = _build_current_version_record(
        entry=entry, adapter=adapter, event=event, previous=previous
    )
    return record, verification


def _same_record(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return canonical(dict(left)) == canonical(dict(right))


def _records_for_day(records: list[dict[str, Any]], day: str) -> list[dict[str, Any]]:
    return [item for item in records if item["binding"]["market_date"] == day]


def _prepare_version_event(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
) -> tuple[dict[str, Any], InputVerification, SidecarStore, bool, Mapping[str, Any] | None]:
    """Build a deterministic event, selecting explicit predecessors without inventing revisions."""
    protected = tuple(adapter.protected_roots) + (Path(entry["core"]),)
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=protected)
    records = store.read()
    event = _event_type(adapter)
    day = _text(entry.get("market_date"), "MARKET_DATE_REQUIRED")
    same_day = _records_for_day(records, day)
    head = same_day[-1] if same_day else None
    previous: Mapping[str, Any] | None = None
    if event in {"REVISE", "WITHDRAW"}:
        assert adapter.version_event is not None
        target_id = adapter.version_event.corrects_record_id
        matches = [item for item in same_day if item["record_id"] == target_id]
        _require(len(matches) == 1, "VERSION_EVENT_TARGET_NOT_CURRENT_CHAIN")
        previous = matches[0]
    record, verification = build_version_record(
        cycle_config=cycle_config, entry=entry, adapter=adapter, previous=previous
    )
    exact_existing = any(
        item["record_id"] == record["record_id"] and _same_record(item, record) for item in records
    )
    if event in {"REVISE", "WITHDRAW"} and not exact_existing:
        _require(
            previous is not None
            and head is not None
            and previous["record_id"] == head["record_id"],
            "VERSION_EVENT_TARGET_NOT_HEAD",
        )
    return record, verification, store, exact_existing, previous


def _outcome_identity(
    *,
    record: Mapping[str, Any],
    verification: InputVerification,
    adapter: PublisherAdapterConfig,
    appended: bool,
) -> dict[str, Any]:
    source_clocks = [item["source_available_at"] for item in record["members"]]
    visibility_clocks = [item["available_at"] for item in record["members"]]
    return {
        "schema": RESULT_SCHEMA,
        "adapter_version": ADAPTER_VERSION,
        "status": "EVENT_RECORDED",
        "event": record["event"],
        "appended": appended,
        "append_state": "APPENDED_NEW" if appended else "REUSED_EXISTING_EVENT",
        "core_manifest_sha256": record["source"]["manifest"]["sha256"],
        "core_receipt_sha256": record["source"]["descriptor"]["sha256"],
        "delivery_id": record["binding"]["delivery_id"],
        "record_id": record["record_id"],
        "previous_record_id": record["revision"]["previous_record_id"],
        "revision": dict(record["revision"]),
        "market_date": record["binding"]["market_date"],
        "metadata_root": str(adapter.metadata_root),
        "evidence_grade": record["evidence_grade"],
        "member_ids": [item["id"] for item in record["members"]],
        "input_identity": verification.input_identity,
        "source_clock_interval": {
            "start": max(item["start"] for item in source_clocks if item is not None),
            "end": max(item["end"] for item in source_clocks if item is not None),
            "evidence_ref": "core-catalog",
            "semantic": "source_artifact_known",
        }
        if all(item is not None for item in source_clocks)
        else None,
        "visibility_clock_interval": {
            "start": max(item["start"] for item in visibility_clocks if item is not None),
            "end": max(item["end"] for item in visibility_clocks if item is not None),
            "evidence_ref": record["publication"]["visible_at"]["evidence_ref"],
            "semantic": "consumer_channel_visible",
        }
        if record["publication"]["visible_at"] is not None
        and all(item is not None for item in visibility_clocks)
        else None,
    }


def _success_outcome(
    *,
    record: Mapping[str, Any],
    verification: InputVerification,
    adapter: PublisherAdapterConfig,
    appended: bool,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    assessment = assess(record, adapter.consumer_config, verification, previous=previous)
    result = _outcome_identity(
        record=record,
        verification=verification,
        adapter=adapter,
        appended=appended,
    )
    result["assessment"] = {
        "disposition": assessment.disposition,
        "blockers": list(assessment.blockers),
        "member_blockers": [
            {"member_id": member, "blockers": list(reasons)}
            for member, reasons in assessment.member_blockers
        ],
        "boundary_notes": list(assessment.boundary_notes),
    }
    return result


def append_publication_record(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
) -> dict[str, Any]:
    """Append or idempotently reuse the exact configured version event in the dedicated root."""
    record, verification, store, _, previous = _prepare_version_event(
        cycle_config=cycle_config, entry=entry, adapter=adapter
    )
    appended = store.append(record, verification)
    outcome = _success_outcome(
        record=record,
        verification=verification,
        adapter=adapter,
        appended=appended,
        previous=previous,
    )
    if adapter.readability is not None:
        outcome["readability"] = _finalize_readability_strict(adapter, entry)
    return outcome


def _receipt_path(entry: Mapping[str, Any]) -> Path:
    return Path(_text(entry.get("core"), "CORE_PATH_REQUIRED")).parent / RECEIPT_NAME


def _finalize_readability_strict(
    adapter: PublisherAdapterConfig, entry: Mapping[str, Any]
) -> dict[str, Any]:
    """Run readability finalization and fail closed on any partial or error attempt.

    A partially normalized metadata root is not G5-ready even when every committed byte
    is intact: the normal seam treats the attempt as failed, the bytes stay preserved,
    and the same authorized input may retry after the cause is repaired.
    """
    assert adapter.readability is not None
    report = finalize_metadata_readability(
        metadata_root=adapter.metadata_root,
        config=adapter.readability,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    if report["state"] == "PARTIAL_FAILURE" or report["failures"]:
        raise PublisherAdapterError("G5_READABILITY_NOT_READY")
    return report


def _diagnostics_path(entry: Mapping[str, Any]) -> Path:
    return Path(_text(entry.get("core"), "CORE_PATH_REQUIRED")).parent / DIAGNOSTICS_NAME


@contextmanager
def _receipt_lock(receipt_path: Path) -> Iterator[None]:
    lock_path = receipt_path.with_name("." + RECEIPT_NAME + ".lock")
    with lock_path.open("a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        + b"\n"
    )


def _atomic_install(path: Path, value: Mapping[str, Any]) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=".pending-" + path.name + "-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(_canonical_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        assert temporary is not None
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


def _append_diagnostic(path: Path, value: Mapping[str, Any]) -> None:
    line = _canonical_json_bytes(value)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        print(
            "P10_SIDECAR_DIAGNOSTIC_WRITE_FAILED " + str(exc),
            file=sys.stderr,
        )


def _read_receipt_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"kind": "absent", "object": None, "sha256": None, "size_bytes": 0}
    raw = path.read_bytes()
    state = {"sha256": _sha256_bytes(raw), "size_bytes": len(raw)}
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {**state, "kind": "torn", "object": None}
    if not isinstance(value, dict) or value.get("schema") != RESULT_SCHEMA:
        return {**state, "kind": "conflict", "object": value if isinstance(value, dict) else None}
    status = value.get("status")
    if status == "EVENT_RECORDED":
        return {**state, "kind": "success", "object": value}
    if status == "SIDECAR_USE_BLOCKED":
        return {**state, "kind": "failure", "object": value}
    return {**state, "kind": "conflict", "object": value}


def _stable_outcome(value: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: item for key, item in dict(value).items() if key not in ATTEMPT_VOLATILE_RECEIPT_KEYS
    }


def _outcome_compatible(existing: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    return _stable_outcome(existing) == _stable_outcome(new)


def _same_target_failure(existing: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    return (
        existing.get("core_manifest_sha256") == new.get("core_manifest_sha256")
        and existing.get("core_receipt_sha256") == new.get("core_receipt_sha256")
        and existing.get("market_date") == new.get("market_date")
    )


def _preserve_torn_copy(path: Path, state: Mapping[str, Any]) -> str:
    suffix = str(state["sha256"])[7:19]
    copy_path = path.with_name(path.name + ".torn-" + suffix + ".json")
    if not copy_path.exists():
        shutil.copyfile(path, copy_path)
        fd = os.open(copy_path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return str(copy_path)


def _install_success_receipt(
    *,
    receipt_path: Path,
    outcome: dict[str, Any],
    preexisting_exact_event: bool,
) -> dict[str, Any]:
    """Atomically install or retain a success receipt without overwriting conflicts."""
    state = _read_receipt_state(receipt_path)
    result = dict(outcome)
    receipt_meta: dict[str, Any] = {"state": "ABSENT", "action": "WRITE_NEW"}
    if state["kind"] == "success":
        existing = state["object"]
        assert existing is not None
        if not _outcome_compatible(existing, result):
            raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
        receipt_meta = {
            "state": "EXISTING_COMPATIBLE",
            "action": "RETAINED_EXISTING",
            "sha256": state["sha256"],
            "size_bytes": state["size_bytes"],
        }
        result["receipt"] = receipt_meta
        return result
    if state["kind"] == "conflict":
        raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
    if state["kind"] == "torn":
        if not preexisting_exact_event:
            raise PublisherAdapterError("P10_SIDECAR_RECEIPT_TORN_UNKNOWN")
        copy_path = _preserve_torn_copy(receipt_path, state)
        receipt_meta = {
            "state": "TORN_RECOVERED_SAME_TARGET",
            "action": "ATOMIC_REPLACE_AFTER_QUARANTINE",
            "torn_sha256": state["sha256"],
            "torn_size_bytes": state["size_bytes"],
            "torn_copy": copy_path,
        }
    elif state["kind"] == "failure":
        existing = state["object"]
        assert existing is not None
        if not _same_target_failure(existing, result):
            raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
        receipt_meta = {
            "state": "PRIOR_FAILED_ATTEMPT_REPLACED",
            "action": "ATOMIC_REPLACE_SAME_TARGET_FAILURE",
            "previous_sha256": state["sha256"],
            "previous_size_bytes": state["size_bytes"],
            "previous_failure": existing.get("failure"),
        }
    result["receipt"] = receipt_meta
    _atomic_install(receipt_path, result)
    return result


def _base_failure_outcome(
    *,
    entry: Mapping[str, Any],
    stage: str,
    exc: BaseException,
    adapter: PublisherAdapterConfig | None,
    append_state: str,
    partial_record: Mapping[str, Any] | None = None,
    partial_verification: InputVerification | None = None,
) -> dict[str, Any]:
    reason = getattr(exc, "reason", None) or str(exc) or type(exc).__name__
    core = entry.get("core")
    core_path = Path(core) if isinstance(core, str) and core else None
    manifest_sha = entry.get("core_manifest_sha256")
    receipt_sha = None
    if core_path is not None and (core_path.parent / "core-receipt.json").is_file():
        try:
            receipt_sha = _sha256_prefixed_file(core_path.parent / "core-receipt.json")
        except OSError:
            receipt_sha = None
    partial_success = None
    if partial_record is not None and partial_verification is not None and adapter is not None:
        # A failure diagnostic must remain writable even when the original failure is
        # itself a hard assessment violation such as reversed event causality. Identity
        # fields are deterministic metadata; they are not a substitute for the failed
        # consumer assessment and do not mark the event usable.
        partial_success = _outcome_identity(
            record=partial_record,
            verification=partial_verification,
            adapter=adapter,
            appended=False,
        )
    event_name = adapter.version_event.event if adapter and adapter.version_event else "PUBLISH"
    if partial_success is not None:
        event_name = str(partial_success["event"])
    return {
        "schema": RESULT_SCHEMA,
        "adapter_version": ADAPTER_VERSION,
        "status": "SIDECAR_USE_BLOCKED",
        "event": event_name,
        "stage": stage,
        "failure": {
            "reason": reason,
            "type": type(exc).__name__,
            "scope": "p10_daily_sidecar_new_use_only",
        },
        "append_state": append_state,
        "appended": False,
        "core_manifest_sha256": manifest_sha if isinstance(manifest_sha, str) else None,
        "core_receipt_sha256": receipt_sha,
        "delivery_id": partial_success["delivery_id"] if partial_success is not None else None,
        "record_id": partial_success["record_id"] if partial_success is not None else None,
        "previous_record_id": partial_success["previous_record_id"]
        if partial_success is not None
        else None,
        "market_date": entry.get("market_date"),
        "metadata_root": str(adapter.metadata_root) if adapter is not None else None,
        "evidence_grade": adapter.evidence_grade if adapter is not None else None,
        "member_ids": partial_success["member_ids"] if partial_success is not None else None,
        "input_identity": partial_success["input_identity"]
        if partial_success is not None
        else None,
        "source_clock_interval": partial_success["source_clock_interval"]
        if partial_success is not None
        else None,
        "visibility_clock_interval": partial_success["visibility_clock_interval"]
        if partial_success is not None
        else None,
        "original_clock_rule": (
            "missing original clocks remain UNKNOWN; retry success never backfills an earlier event"
        ),
        "assessment": {
            "disposition": "INPUT_OR_CLOCK_BLOCKED",
            "blockers": ["SIDECAR_PUBLISHER_USE_FAILED"],
            "member_blockers": [],
            "boundary_notes": [],
        },
    }


def _record_failure(
    *,
    entry: Mapping[str, Any],
    stage: str,
    exc: BaseException,
    adapter: PublisherAdapterConfig | None,
    append_state: str,
    partial_record: Mapping[str, Any] | None = None,
    partial_verification: InputVerification | None = None,
) -> dict[str, Any]:
    outcome = _base_failure_outcome(
        entry=entry,
        stage=stage,
        exc=exc,
        adapter=adapter,
        append_state=append_state,
        partial_record=partial_record,
        partial_verification=partial_verification,
    )
    diagnostic = {
        "schema": DIAGNOSTIC_SCHEMA,
        "adapter_version": ADAPTER_VERSION,
        "stage": stage,
        "append_state": append_state,
        "failure": outcome["failure"],
        "market_date": outcome["market_date"],
        "delivery_id": outcome["delivery_id"],
        "record_id": outcome["record_id"],
        "core_manifest_sha256": outcome["core_manifest_sha256"],
        "core_receipt_sha256": outcome["core_receipt_sha256"],
    }
    try:
        diagnostics = _diagnostics_path(entry)
        _append_diagnostic(diagnostics, diagnostic)
        outcome["diagnostics"] = {
            "uri": _file_uri(diagnostics),
            "sha256": _sha256_prefixed_file(diagnostics),
        }
    except Exception as diagnostic_exc:
        outcome["diagnostics"] = {"error": type(diagnostic_exc).__name__}
    try:
        receipt_path = _receipt_path(entry)
        with _receipt_lock(receipt_path):
            state = _read_receipt_state(receipt_path)
            if state["kind"] in {"absent", "failure"}:
                if state["kind"] == "failure":
                    existing = state["object"]
                    assert existing is not None
                    if _same_target_failure(existing, outcome):
                        outcome["receipt"] = {
                            "state": "PRIOR_FAILED_ATTEMPT_REPLACED",
                            "action": "ATOMIC_REPLACE_SAME_TARGET_FAILURE",
                            "previous_sha256": state["sha256"],
                            "previous_size_bytes": state["size_bytes"],
                            "previous_failure": existing.get("failure"),
                        }
                        _atomic_install(receipt_path, outcome)
                    else:
                        outcome["receipt"] = {
                            "state": "EXISTING_CONFLICT_RETAINED",
                            "action": "NO_WRITE",
                        }
                else:
                    outcome["receipt"] = {"state": "ABSENT", "action": "WRITE_NEW"}
                    _atomic_install(receipt_path, outcome)
            else:
                outcome["receipt"] = {
                    "state": state["kind"].upper() + "_RETAINED",
                    "action": "NO_WRITE",
                    "sha256": state["sha256"],
                    "size_bytes": state["size_bytes"],
                }
    except Exception as receipt_exc:
        outcome["receipt_error"] = {
            "type": type(receipt_exc).__name__,
            "reason": str(receipt_exc),
        }
    return outcome


def publish_sidecar_if_configured(
    cycle_config: Mapping[str, Any], entry: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Default-off optional seam used inside the existing publication lock.

    Core publication has already completed when this seam runs. Any adapter, evidence,
    event or supplemental-receipt failure is converted into a structured new-use
    diagnostic and never truncates or misreports the already completed Core path.
    """
    if not entry.get("core") or not entry.get("core_manifest_sha256"):
        return None
    adapter: PublisherAdapterConfig | None = None
    stage = "config"
    append_state = "NOT_APPENDED"
    partial_record: Mapping[str, Any] | None = None
    partial_verification: InputVerification | None = None
    try:
        adapter = load_optional_adapter_config(cycle_config)
        if adapter is None or not adapter.enabled:
            return None
        stage = "build"
        record, verification, store, exact_existing, previous = _prepare_version_event(
            cycle_config=cycle_config, entry=entry, adapter=adapter
        )
        partial_record = record
        partial_verification = verification
        receipt_path = _receipt_path(entry)
        with _receipt_lock(receipt_path):
            # Classify a conflict or indistinguishable torn receipt before mutating the event store.
            state = _read_receipt_state(receipt_path)
            provisional = _success_outcome(
                record=record,
                verification=verification,
                adapter=adapter,
                appended=False,
                previous=previous,
            )
            if state["kind"] == "conflict":
                raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
            if state["kind"] == "success":
                existing_success = state["object"]
                assert existing_success is not None
                if not _outcome_compatible(existing_success, provisional):
                    raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
            if state["kind"] == "failure":
                existing_failure = state["object"]
                assert existing_failure is not None
                if not _same_target_failure(existing_failure, provisional):
                    raise PublisherAdapterError("P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT")
            if state["kind"] == "torn" and not exact_existing:
                raise PublisherAdapterError("P10_SIDECAR_RECEIPT_TORN_UNKNOWN")
            stage = "append"
            appended = store.append(record, verification)
            append_state = "APPENDED_NEW" if appended else "REUSED_EXISTING_EVENT"
            outcome = _success_outcome(
                record=record,
                verification=verification,
                adapter=adapter,
                appended=appended,
                previous=previous,
            )
            stage = "readability"
            if adapter.readability is not None:
                outcome["readability"] = _finalize_readability_strict(adapter, entry)
            stage = "receipt"
            return _install_success_receipt(
                receipt_path=receipt_path,
                outcome=outcome,
                preexisting_exact_event=exact_existing,
            )
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:
        return _record_failure(
            entry=entry,
            stage=stage,
            exc=exc,
            adapter=adapter,
            append_state=append_state if stage != "append" else "APPEND_UNKNOWN",
            partial_record=partial_record,
            partial_verification=partial_verification,
        )
