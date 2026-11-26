"""Bounded P10 daily-core publisher adapter for the consumer sidecar metadata stream.

The adapter is deliberately narrow and default-off. It consumes an already verified
Base 2.4 Core receipt/manifest and caller-supplied real channel/source evidence,
then appends one immutable sidecar event through the accepted library. It never
reads market payload rows, never changes CURRENT/source files, and never promotes a
caller string into source qualification.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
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
    input_identity,
    inventory_digest,
    record_id,
)
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.daily_core_domain import verify_daily_domain_increment
from quanthus.pipelines.securities_warehouse.daily_core_ods_catalog import (
    verify_daily_ods_catalog,
)

ADAPTER_SCHEMA = "quanthus.p10.daily-core-sidecar-publisher-config.v1"
ADAPTER_VERSION = "p10-daily-core-sidecar-publisher-v1"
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


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return _read_json(path)


def _file_uri(path: Path) -> str:
    return "file://" + str(path.absolute())


def _sha256_prefixed_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


@dataclass(frozen=True)
class EvidenceRef:
    """One existing, externally owned attestation. The bytes are read only to bind identity."""

    evidence_id: str
    semantic: str
    path: Path
    covered_member_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _text(self.evidence_id, "EVIDENCE_ID_REQUIRED")
        _require(
            self.semantic
            in {
                "source_artifact_known",
                "validation_complete",
                "publication_commit",
                "consumer_channel_visible",
            },
            "INVALID_EVIDENCE_SEMANTIC",
        )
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

    def __post_init__(self) -> None:
        _require(self.schema == ADAPTER_SCHEMA, "INVALID_ADAPTER_SCHEMA")
        _require(type(self.enabled) is bool, "ADAPTER_ENABLED_MUST_BE_BOOLEAN")
        _require(isinstance(self.consumer_config, ConsumerConfig), "INVALID_CONSUMER_CONFIG")
        for field in (self.publisher, self.channel, self.purpose_id, self.delivery_id_prefix):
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


def _selected_release(manifest: Mapping[str, Any], lane: str) -> Mapping[str, Any]:
    selected = _object(manifest.get("selected_releases"), "CORE_SELECTED_RELEASES_REQUIRED")
    return _object(selected.get(lane), "CORE_SELECTED_RELEASE_MISSING")


def _artifact_from_release(
    release: Mapping[str, Any], lane: str, artifact_name: str
) -> Mapping[str, Any] | None:
    artifacts = release.get("artifacts")
    if not isinstance(artifacts, list):
        return None
    for raw in artifacts:
        item = _object(raw, "INVALID_SOURCE_ARTIFACT_ROW")
        if item.get("name") == artifact_name:
            return item
    return None


def _source_version(manifest: Mapping[str, Any], lane: str, artifact_name: str) -> str:
    selected = _selected_release(manifest, lane)
    release_id = _text(selected.get("release_id"), "SOURCE_RELEASE_ID_REQUIRED")
    return f"{lane}/{artifact_name}/{release_id}"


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


def _apply_clocks(
    members: list[dict[str, Any]],
    config: PublisherAdapterConfig,
    validation_clock: dict[str, str],
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    member_ids = {item["id"] for item in members}
    visible_evidence = _covering_evidence(config, "consumer_channel_visible", member_ids)
    visible_clock = None
    if visible_evidence is not None:
        raw = _read_json(visible_evidence.path)
        visible_clock = _clock(raw.get("clock"), "consumer_channel_visible")
        if visible_clock is not None:
            visible_clock["evidence_ref"] = visible_evidence.evidence_id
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


def _validation_clock(config: PublisherAdapterConfig) -> tuple[str, str, str]:
    raw = _read_json(config.validation_receipt)
    evidence_id = _text(raw.get("evidence_id"), "VERIFICATION_ID_REQUIRED")
    clock_raw = _object(raw.get("clock"), "VERIFICATION_CLOCK_REQUIRED")
    start = _text(clock_raw.get("start"), "VERIFICATION_TIME_REQUIRED")
    end = _text(clock_raw.get("end"), "VERIFICATION_TIME_REQUIRED")
    _require(_instant(start) <= _instant(end), "VERIFICATION_TIME_REVERSED")
    _require(
        raw.get("core_receipt_sha256") is None
        or _sha_text(raw.get("core_receipt_sha256")) == raw.get("core_receipt_sha256"),
        "INVALID_CORE_RECEIPT_REFERENCE",
    )
    return evidence_id, start, end


def _validation_receipt(
    config: PublisherAdapterConfig,
    record: Mapping[str, Any],
    members: list[dict[str, Any]],
    evidence_id: str,
    start: str,
    end: str,
) -> InputVerification:
    covered = {m["id"] for m in members}
    validation_evidence = _covering_evidence(config, "validation_complete", covered)
    _require(
        validation_evidence is not None and validation_evidence.path == config.validation_receipt,
        "VALIDATION_RECEIPT_NOT_IN_EVIDENCE_CLOSURE",
    )
    assert validation_evidence is not None
    _require(
        validation_evidence.evidence_id == evidence_id,
        "VALIDATION_EVIDENCE_ID_MISMATCH",
    )
    return InputVerification(
        input_identity(record, config.consumer_config),
        evidence_id,
        _file_uri(config.validation_receipt),
        _sha256_prefixed_file(config.validation_receipt),
        start,
        end,
    )


def _publication_clock(
    config: PublisherAdapterConfig, member_ids: set[str]
) -> dict[str, str] | None:
    evidence = _covering_evidence(config, "publication_commit", member_ids)
    if evidence is None:
        return None
    raw = _read_json(evidence.path)
    clock = _clock(raw.get("clock"), "publication_commit")
    if clock is not None:
        clock["evidence_ref"] = evidence.evidence_id
    return clock


def build_publish_record(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
) -> tuple[dict[str, Any], InputVerification]:
    """Build one PUBLISH record from an already verified immutable Core package."""
    _require(adapter.enabled, "PUBLISHER_ADAPTER_DISABLED")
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
    descriptor_sha256 = source_ref["sha256"]
    member_ids = {item["id"] for item in members}
    publication_clock = _publication_clock(adapter, member_ids)
    catalog_proof: dict[str, Any] = {
        "id": "core-catalog",
        "kind": "OBSERVED_ATTESTATION",
        "semantic": "source_artifact_known",
        "uri": _file_uri(catalog_root / "catalog.json"),
        "sha256": _sha256_prefixed_file(catalog_root / "catalog.json"),
        "descriptor_sha256": descriptor_sha256,
        "covered_member_ids": sorted(member_ids),
    }

    record: dict[str, Any] = {
        "schema": SCHEMA,
        "record_id": "",
        "evidence_grade": adapter.evidence_grade,
        "event": "PUBLISH",
        "binding": {
            "delivery_id": (
                adapter.delivery_id_prefix + ":" + day + ":" + verified.manifest_sha256[7:19]
            ),
            "purpose_id": adapter.purpose_id,
            "market_date": day,
            "decision_cutoff": adapter.decision_cutoff,
            "consumer_id": adapter.consumer_config.consumer_id,
            "m0_ref": adapter.m0_ref or adapter.consumer_config.m0_ref,
            "observation_end": adapter.observation_end,
        },
        "scope": {"intervals": ["1d"], "references": "required_only"},
        "source": {"descriptor": source_ref, "manifest": manifest_ref},
        "members": members,
        "publication": {
            "publisher": adapter.publisher,
            "channel": adapter.channel,
            "published_at": publication_clock,
            "visible_at": None,
            "covered_inventory_sha256": inventory_digest(members),
        },
        "evidence": [],
        "revision": {
            "state": "COMPLETE",
            "source_chain_state": "COMPLETE",
            "previous_record_id": None,
            "reason": None,
            "replaces_descriptor_sha256": None,
        },
        "consumer_receipt": None,
    }
    validation_id, validation_start, validation_end = _validation_clock(adapter)
    validation_clock = {
        "start": validation_start,
        "end": validation_end,
        "evidence_ref": validation_id,
        "semantic": "validation_complete",
    }
    source_clock, visible_clock = _apply_clocks(members, adapter, validation_clock)
    record["publication"]["visible_at"] = visible_clock
    proofs: list[dict[str, Any]] = [catalog_proof]
    for proof_source in sorted(adapter.evidence, key=lambda item: item.evidence_id):
        if proof_source.semantic == "source_artifact_known":
            raise PublisherAdapterError("FREE_SOURCE_CLOCK_EVIDENCE_NOT_ACCEPTED")
        record["evidence"].append(proof_source.proof(descriptor_sha256))
    record["evidence"] = proofs + record["evidence"]
    record["publication"]["covered_inventory_sha256"] = inventory_digest(members)
    verification = _validation_receipt(
        adapter, record, members, validation_id, validation_start, validation_end
    )
    _require(
        input_identity(record, adapter.consumer_config) == verification.input_identity,
        "INPUT_IDENTITY_MISMATCH",
    )
    record["record_id"] = record_id(record)
    return record, verification


def append_publication_record(
    *,
    cycle_config: Mapping[str, Any],
    entry: Mapping[str, Any],
    adapter: PublisherAdapterConfig,
) -> dict[str, Any]:
    """Append or idempotently reuse the exact PUBLISH event in the dedicated metadata root."""
    record, verification = build_publish_record(
        cycle_config=cycle_config, entry=entry, adapter=adapter
    )
    protected = tuple(adapter.protected_roots) + (Path(entry["core"]),)
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=protected)
    appended = store.append(record, verification)
    assessment = __import__("quanthus.p10_daily_sidecar", fromlist=["assess"]).assess(
        record, adapter.consumer_config, verification
    )
    source_clocks = [item["source_available_at"] for item in record["members"]]
    visibility_clocks = [item["available_at"] for item in record["members"]]
    return {
        "schema": "quanthus.p10.daily-core-sidecar-publisher-result.v1",
        "adapter_version": ADAPTER_VERSION,
        "appended": appended,
        "core_manifest_sha256": record["source"]["manifest"]["sha256"],
        "delivery_id": record["binding"]["delivery_id"],
        "record_id": record["record_id"],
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
        "assessment": {
            "disposition": assessment.disposition,
            "blockers": list(assessment.blockers),
            "member_blockers": [
                {"member_id": member, "blockers": list(reasons)}
                for member, reasons in assessment.member_blockers
            ],
            "boundary_notes": list(assessment.boundary_notes),
        },
    }


def publish_sidecar_if_configured(
    cycle_config: Mapping[str, Any], entry: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Default-off seam used inside the existing publication lock.

    Configuration absence is a no-op. An explicit but invalid configuration or event
    failure raises only for this adapter use; it never mutates market data or the Core.
    """
    if (
        not entry.get("core")
        or not entry.get("core_manifest_sha256")
        or entry.get("status") != "CORE_READY_5M_PENDING"
    ):
        return None
    adapter = load_optional_adapter_config(cycle_config)
    if adapter is None or not adapter.enabled:
        return None
    return append_publication_record(cycle_config=cycle_config, entry=entry, adapter=adapter)
