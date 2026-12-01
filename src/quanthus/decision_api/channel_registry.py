"""Evidence registry for the six logical Decision API channels.

The executable provider chain intentionally stays small: each entry is a
vendor endpoint binding understood by ``providers.py``.  Operational and
audit facts do not belong in that hot path, so the versioned channel
registry keeps them beside the chain instead.  A channel is identified by
(gateway_id, dialect, wire_model), never by the model string echoed in a
response: two routes can echo the same response model while using different
wire names and billing routes.  The registry records evidence and
qualification state only; the consuming line still chooses which executable
chain document to run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quanthus.decision_api.types import DecisionSchemaError

CHANNEL_REGISTRY_SCHEMA_VERSION = "quanthus.decision-channel-registry.v1"

CHANNEL_STATUSES = frozenset({"qualified", "degraded", "unqualified"})
CHANNEL_DIALECTS = frozenset({"openai-ga", "openrouter-alpha"})

_REQUIRED_STRING_FIELDS = frozenset(
    {
        "route_id",
        "logical_model",
        "gateway_id",
        "dialect",
        "wire_model",
        "billing_route",
        "expected_response_model",
        "status",
        "evidence_ref",
    }
)
_ALLOWED_FIELDS = _REQUIRED_STRING_FIELDS | frozenset(
    {
        "is_floating_alias",
        "base_url",
        "endpoint_path",
        "api_key_env",
        "timeout_seconds",
        "max_attempts",
        "enabled_in_chain",
        "shared_failure_domain",
        "blocker_code",
        "cost_tier",
        "notes",
    }
)


@dataclass(frozen=True)
class DecisionChannelRecord:
    """One evidence-bearing logical provider channel."""

    route_id: str
    logical_model: str
    gateway_id: str
    dialect: str
    wire_model: str
    billing_route: str
    expected_response_model: str
    status: str
    evidence_ref: str
    is_floating_alias: bool
    base_url: str
    endpoint_path: str
    api_key_env: str
    timeout_seconds: float
    max_attempts: int
    enabled_in_chain: bool
    shared_failure_domain: str | None = None
    blocker_code: str | None = None
    cost_tier: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class DecisionChannelRegistry:
    """Versioned channel evidence document."""

    channels: tuple[DecisionChannelRecord, ...]

    def by_route_id(self) -> dict[str, DecisionChannelRecord]:
        return {channel.route_id: channel for channel in self.channels}


def load_channel_registry(path: str | Path) -> DecisionChannelRegistry:
    """Load and strictly validate one channel registry document."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise DecisionSchemaError(f"DECISION_CHANNEL_REGISTRY_UNREADABLE: {error}") from error
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as error:
        raise DecisionSchemaError("DECISION_CHANNEL_REGISTRY_NOT_JSON") from error
    return parse_channel_registry(document)


def parse_channel_registry(document: Any) -> DecisionChannelRegistry:
    """Validate one decoded channel registry document."""
    if not isinstance(document, dict):
        raise DecisionSchemaError("DECISION_CHANNEL_REGISTRY_SHAPE")
    if document.get("schema_version") != CHANNEL_REGISTRY_SCHEMA_VERSION:
        raise DecisionSchemaError("DECISION_CHANNEL_REGISTRY_SCHEMA_VERSION")
    entries = document.get("channels")
    if not isinstance(entries, list) or not entries:
        raise DecisionSchemaError("DECISION_CHANNEL_REGISTRY_EMPTY")
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()
    channels: list[DecisionChannelRecord] = []
    for index, entry in enumerate(entries):
        channel = _parse_channel(entry, index)
        if channel.route_id in seen_ids:
            raise DecisionSchemaError(f"DECISION_CHANNEL_DUPLICATE[{index}]:{channel.route_id}")
        key = (channel.gateway_id, channel.dialect, channel.wire_model)
        if key in seen_keys:
            raise DecisionSchemaError(f"DECISION_CHANNEL_IDENTITY_DUPLICATE[{index}]")
        seen_ids.add(channel.route_id)
        seen_keys.add(key)
        channels.append(channel)
    return DecisionChannelRegistry(channels=tuple(channels))


def _string_field(entry: dict[str, Any], field: str, where: str) -> str:
    value = entry.get(field)
    if not isinstance(value, str) or not value.strip():
        raise DecisionSchemaError(f"DECISION_CHANNEL_FIELD{where}:{field}")
    return value.strip()


def _optional_string_field(entry: dict[str, Any], field: str, where: str) -> str | None:
    value = entry.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise DecisionSchemaError(f"DECISION_CHANNEL_FIELD{where}:{field}")
    return value.strip()


def _parse_channel(entry: Any, index: int) -> DecisionChannelRecord:
    where = f"[{index}]"
    if not isinstance(entry, dict):
        raise DecisionSchemaError(f"DECISION_CHANNEL_SHAPE{where}")
    unknown = set(entry) - _ALLOWED_FIELDS
    if unknown:
        raise DecisionSchemaError(f"DECISION_CHANNEL_KEYS{where}:{sorted(unknown)[0]}")
    missing = _REQUIRED_STRING_FIELDS - set(entry)
    if missing:
        raise DecisionSchemaError(f"DECISION_CHANNEL_MISSING{where}:{sorted(missing)[0]}")
    dialect = _string_field(entry, "dialect", where)
    if dialect not in CHANNEL_DIALECTS:
        raise DecisionSchemaError(f"DECISION_CHANNEL_DIALECT{where}:{dialect}")
    status = _string_field(entry, "status", where)
    if status not in CHANNEL_STATUSES:
        raise DecisionSchemaError(f"DECISION_CHANNEL_STATUS{where}:{status}")
    base_url = _string_field(entry, "base_url", where)
    if not base_url.startswith("https://"):
        raise DecisionSchemaError(f"DECISION_CHANNEL_URL{where}")
    endpoint_path = _string_field(entry, "endpoint_path", where)
    if not endpoint_path.startswith("/"):
        raise DecisionSchemaError(f"DECISION_CHANNEL_PATH{where}")
    timeout_raw = entry.get("timeout_seconds")
    if (
        not isinstance(timeout_raw, (int, float))
        or isinstance(timeout_raw, bool)
        or not 0.5 <= float(timeout_raw) <= 300.0
    ):
        raise DecisionSchemaError(f"DECISION_CHANNEL_TIMEOUT{where}")
    max_attempts_raw = entry.get("max_attempts")
    if (
        not isinstance(max_attempts_raw, int)
        or isinstance(max_attempts_raw, bool)
        or not 1 <= max_attempts_raw <= 64
    ):
        raise DecisionSchemaError(f"DECISION_CHANNEL_MAX_ATTEMPTS{where}")
    enabled_in_chain = entry.get("enabled_in_chain")
    if not isinstance(enabled_in_chain, bool):
        raise DecisionSchemaError(f"DECISION_CHANNEL_ENABLED{where}")
    floating = entry.get("is_floating_alias")
    if not isinstance(floating, bool):
        raise DecisionSchemaError(f"DECISION_CHANNEL_FLOATING{where}")
    blocker = _optional_string_field(entry, "blocker_code", where)
    if status == "unqualified" and blocker is None:
        raise DecisionSchemaError(f"DECISION_CHANNEL_BLOCKER_REQUIRED{where}")
    return DecisionChannelRecord(
        route_id=_string_field(entry, "route_id", where),
        logical_model=_string_field(entry, "logical_model", where),
        gateway_id=_string_field(entry, "gateway_id", where),
        dialect=dialect,
        wire_model=_string_field(entry, "wire_model", where),
        billing_route=_string_field(entry, "billing_route", where),
        expected_response_model=_string_field(entry, "expected_response_model", where),
        status=status,
        evidence_ref=_string_field(entry, "evidence_ref", where),
        is_floating_alias=floating,
        base_url=base_url,
        endpoint_path=endpoint_path,
        api_key_env=_string_field(entry, "api_key_env", where),
        timeout_seconds=float(timeout_raw),
        max_attempts=max_attempts_raw,
        enabled_in_chain=enabled_in_chain,
        shared_failure_domain=_optional_string_field(entry, "shared_failure_domain", where),
        blocker_code=blocker,
        cost_tier=_optional_string_field(entry, "cost_tier", where),
        notes=_optional_string_field(entry, "notes", where),
    )


__all__ = [
    "CHANNEL_REGISTRY_SCHEMA_VERSION",
    "CHANNEL_STATUSES",
    "DecisionChannelRecord",
    "DecisionChannelRegistry",
    "load_channel_registry",
    "parse_channel_registry",
]
