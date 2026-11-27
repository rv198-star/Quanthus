"""Bounded G1 local source-loader adapter for issue 726, default-off and explicit-only.

This thin adapter wires the already adopted local verification entry
(p10_source_evidence at 20424857) behind an explicit authorization input. It never
grants SOURCE_OBSERVED qualification: caller configuration, user names or UIDs, URIs,
self-declared approval, complete-looking bytes, or a passing synthetic fixture never
constitute formal source qualification. Without an actual independent authorization
input or usable publisher handoff originals, the adapter emits the named gap and
retains SOURCE_QUALIFICATION_UNBOUND.

Contract rules enforced here:

- Default-off is decided before any input I/O. A missing or disabled config means zero
  reads beyond the config document itself. There is no default real source root.
- The authorization input is a byte-bound document (g1-read-authorization.v1) whose
  authority_ref SHA256 must match the referenced approved bytes, and whose approved
  purpose/market date/consumer/M0 must equal the run identity exactly. Input paths
  outside the approved roots are rejected before opening.
- Both catalog lanes are verified independently: market_daily_core and
  calendar_daily_events each compare release identity, artifact versions and digests
  through the accepted ODS contract. Success of the market lane never counts as
  success of the events lane, even though both hard members live in market_daily_core.
- Output is a local evidence-preparation result only: it separates absent credentials,
  unbound read authority or paths, UNKNOWN/CHAIN_INCOMPLETE lineage, and byte-verified
  material pending the original qualification review. It never produces admission,
  publication, or visibility evidence. G3/G4/G5 production writing is not implemented.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.p10_source_evidence import (
    SourceEvidenceError,
    validate_core_context,
    verify_lineage,
    verify_source_chain,
)
from quanthus.pipelines.contracts import OdsReleaseError, verify_ods_release
from quanthus.pipelines.securities_warehouse.base22 import file_sha

LOADER_CONFIG_SCHEMA = "quanthus.p10.726.g1-loader-config.v1"
AUTH_SCHEMA = "quanthus.p10.726.g1-read-authorization.v1"
RESULT_SCHEMA = "quanthus.p10.726.g1-loader-result.v1"
SHANGHAI = ZoneInfo("Asia/Shanghai")

REQUIRED_LANES = ("market_daily_core", "calendar_daily_events")
HARD_MEMBER_LANE = "market_daily_core"

CONFIG_FIELDS = {
    "schema",
    "enabled",
    "purpose_id",
    "consumer_id",
    "m0_ref",
    "market_date",
    "authorization",
    "inputs",
}
INPUT_FIELDS = {"core_root", "catalog_root", "ods_root", "lineage_paths"}
AUTH_FIELDS = {
    "schema",
    "authority_ref",
    "approved_purpose",
    "approved_market_date",
    "approved_consumer_id",
    "approved_m0_ref",
    "read_principal",
    "allowed_roots",
}


class G1LoaderError(ValueError):
    """Stable adapter boundary failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise G1LoaderError(reason)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise G1LoaderError("JSON_INPUT_UNREADABLE") from exc
    _require(isinstance(value, dict), "JSON_OBJECT_REQUIRED")
    return value


def _sha256_prefixed_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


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
    finally:
        if temporary is not None:
            with suppress(FileNotFoundError):
                temporary.unlink()


class AdapterHalt(Exception):
    """Internal control flow carrying a stable result state."""

    def __init__(self, state: str, detail: dict[str, Any] | None = None) -> None:
        self.state = state
        self.detail = detail or {}
        super().__init__(state)


def _halt(condition: bool, state: str, detail: dict[str, Any] | None = None) -> None:
    if condition:
        raise AdapterHalt(state, detail)


def load_loader_config(path: Path) -> dict[str, Any] | None:
    """Read the explicit adapter config. Missing/disabled means zero further I/O."""
    if not path.is_file():
        return None
    raw = _read_json(path)
    if raw.get("schema") != LOADER_CONFIG_SCHEMA or raw.get("enabled") is not True:
        return None
    return raw


def _resolve_within(path_value: Any, *, allowed_roots: tuple[Path, ...], reason: str) -> Path:
    _require(isinstance(path_value, str) and path_value, reason)
    candidate = Path(path_value)
    if not candidate.is_absolute():
        raise G1LoaderError(reason)
    resolved = candidate.resolve()
    for root in allowed_roots:
        if resolved == root or root in resolved.parents:
            return resolved
    raise G1LoaderError(reason)


def verify_authorization(
    *,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Verify the byte-bound authorization input before any source input is opened.

    The approval must bind an independent authority document by SHA256, and the
    approved purpose/market date/consumer/M0 must equal the configured run identity
    exactly. Nothing in the caller config itself counts as approval.
    """
    auth_value = config.get("authorization")
    if isinstance(auth_value, str):
        auth_path = Path(auth_value)
        _halt(not auth_path.is_file(), "AUTH_INPUT_MISSING", {"path": auth_value})
        auth = _read_json(auth_path)
    elif isinstance(auth_value, dict):
        auth = dict(auth_value)
    else:
        raise AdapterHalt("AUTH_INPUT_MISSING", {})
    _halt(
        not isinstance(auth, dict) or set(auth) != AUTH_FIELDS or auth.get("schema") != AUTH_SCHEMA,
        "AUTH_SCHEMA_MISMATCH",
    )
    authority_ref = auth.get("authority_ref")
    _halt(not isinstance(authority_ref, dict), "AUTHORITY_REF_REQUIRED")
    assert isinstance(authority_ref, dict)
    uri = authority_ref.get("uri")
    expected_sha = authority_ref.get("sha256")
    _halt(
        not isinstance(uri, str) or not uri.startswith("file://"),
        "AUTHORITY_REF_URI_INVALID",
    )
    _halt(
        not isinstance(expected_sha, str) or not expected_sha.startswith("sha256:"),
        "AUTHORITY_REF_SHA_INVALID",
    )
    ref_path = Path(str(uri)[7:])
    _halt(not ref_path.is_file(), "AUTHORITY_REF_BYTES_ABSENT", {"uri": uri})
    actual_sha = _sha256_prefixed_file(ref_path)
    _halt(actual_sha != expected_sha, "AUTHORITY_REF_BYTES_MISMATCH", {"uri": uri})
    mismatches = {}
    if auth.get("approved_purpose") != config.get("purpose_id"):
        mismatches["purpose_id"] = auth.get("approved_purpose")
    if auth.get("approved_market_date") != config.get("market_date"):
        mismatches["market_date"] = auth.get("approved_market_date")
    if auth.get("approved_consumer_id") != config.get("consumer_id"):
        mismatches["consumer_id"] = auth.get("approved_consumer_id")
    if auth.get("approved_m0_ref") != config.get("m0_ref"):
        mismatches["m0_ref"] = auth.get("approved_m0_ref")
    _halt(bool(mismatches), "AUTH_RUN_IDENTITY_MISMATCH", {"mismatches": mismatches})
    principal = auth.get("read_principal")
    _halt(not isinstance(principal, dict) or not principal.get("login"), "AUTH_PRINCIPAL_REQUIRED")
    roots_value = auth.get("allowed_roots")
    _halt(not isinstance(roots_value, list) or not roots_value, "AUTH_ALLOWED_ROOTS_REQUIRED")
    assert isinstance(roots_value, list)
    allowed_roots = tuple(Path(str(item)).resolve() for item in roots_value)
    return {
        "document": auth,
        "authority_ref_sha256": actual_sha,
        "allowed_roots": allowed_roots,
        "read_principal": dict(principal),
    }


def _catalog_lane(catalog: dict[str, Any], lane: str) -> dict[str, Any]:
    lanes = catalog.get("lanes")
    _require(isinstance(lanes, list), "CORE_CATALOG_LANES_REQUIRED")
    matches = [row for row in lanes if isinstance(row, dict) and row.get("lane") == lane]
    _require(len(matches) == 1, "CORE_CATALOG_LANE_MISSING")
    return matches[0]


def verify_lane_selection(
    *,
    catalog: dict[str, Any],
    lane: str,
    ods_root: Path,
) -> dict[str, Any]:
    """Verify one lane's catalog selection independently on real release bytes.

    Release identity, manifest digest, and every catalog-listed artifact row (sha,
    source revision, knowledge cutoff) must match the byte-verified ODS release. This
    is deliberately per-lane: one lane's success never covers another lane.
    """
    lane_row = _catalog_lane(catalog, lane)
    release_path = lane_row.get("release_path")
    _require(isinstance(release_path, str) and release_path, "CATALOG_RELEASE_PATH_REQUIRED")
    relative = PurePosixPath(release_path)
    _require(
        not relative.is_absolute() and ".." not in relative.parts and relative.as_posix() != ".",
        "UNSAFE_CATALOG_RELEASE_PATH",
    )
    release_dir = ods_root.resolve() / relative.as_posix()
    _require(release_dir.is_dir(), "ODS_RELEASE_ROOT_ABSENT")
    try:
        verification = verify_ods_release(release_dir)
    except OdsReleaseError as exc:
        raise G1LoaderError("ODS_RELEASE_BYTE_VERIFICATION_FAILED") from exc
    release = verification.release
    _require(release.release_id == lane_row.get("release_id"), "RELEASE_ID_MISMATCH")
    catalog_manifest_sha = str(lane_row.get("release_manifest_sha256"))
    _require(
        verification.manifest_sha256 == catalog_manifest_sha
        or "sha256:" + verification.manifest_sha256.removeprefix("sha256:") == catalog_manifest_sha,
        "RELEASE_MANIFEST_SHA_MISMATCH",
    )
    catalog_artifacts = lane_row.get("artifacts")
    _require(isinstance(catalog_artifacts, list) and catalog_artifacts, "LANE_ARTIFACTS_REQUIRED")
    assert isinstance(catalog_artifacts, list)
    release_by_name = {item.name: item for item in release.artifacts}
    rows = []
    for row in catalog_artifacts:
        _require(isinstance(row, dict), "LANE_ARTIFACT_ROW_INVALID")
        name = row.get("name")
        artifact = release_by_name.get(name)
        _require(artifact is not None, "LANE_ARTIFACT_MISSING_IN_RELEASE")
        assert artifact is not None
        catalog_sha = str(row.get("sha256"))
        _require(
            catalog_sha == artifact.sha256
            or "sha256:" + catalog_sha.removeprefix("sha256:") == artifact.sha256,
            "LANE_ARTIFACT_SHA_MISMATCH",
        )
        _require(
            artifact.source_revision == row.get("source_revision"),
            "LANE_ARTIFACT_REVISION_MISMATCH",
        )
        catalog_cutoff = str(row.get("knowledge_cutoff"))
        _require(
            artifact.knowledge_cutoff.isoformat()
            == datetime.fromisoformat(catalog_cutoff.replace("Z", "+00:00")).isoformat(),
            "LANE_ARTIFACT_CUTOFF_MISMATCH",
        )
        rows.append(
            {
                "name": name,
                "sha256": artifact.sha256,
                "size_bytes": artifact.size_bytes,
                "source_revision": artifact.source_revision,
                "knowledge_cutoff": artifact.knowledge_cutoff.isoformat(),
            }
        )
    return {
        "lane": lane,
        "status": "VERIFIED",
        "release_id": release.release_id,
        "release_manifest_sha256": verification.manifest_sha256,
        "artifact_count": len(rows),
        "artifacts": rows,
    }


def run_loader(
    *,
    config_path: Path,
    output_path: Path | None = None,
    verified_at: datetime | None = None,
) -> dict[str, Any]:
    """Run the explicit G1 loader adapter once, or report the stable gate state.

    Default-off means zero input I/O: no core, catalog, ODS, lineage, or authority
    bytes are opened when the config is absent or disabled.
    """
    config = load_loader_config(config_path)
    if config is None:
        result = {
            "schema": RESULT_SCHEMA,
            "state": "ADAPTER_DISABLED",
            "qualification": "SOURCE_QUALIFICATION_UNBOUND",
            "detail": "absent or disabled config; zero input I/O performed",
        }
        if output_path is not None:
            _emit_result(output_path, result)
        return result
    observed_at = verified_at or datetime.now(tz=SHANGHAI)
    detail: dict[str, Any] = {"config_sha256": _sha256_prefixed_file(config_path)}
    state = "AUTH_INPUT_MISSING"
    lanes: dict[str, Any] = {}
    chain: dict[str, Any] | None = None
    try:
        _halt(set(config) != CONFIG_FIELDS, "CONFIG_FIELDS_MISMATCH")
        for key in ("purpose_id", "consumer_id", "m0_ref", "market_date"):
            _halt(
                not isinstance(config.get(key), str) or not config.get(key),
                "CONFIG_IDENTITY_REQUIRED",
            )
        authorization = verify_authorization(config=config)
        detail["authority_ref_sha256"] = authorization["authority_ref_sha256"]
        detail["read_principal"] = authorization["read_principal"]
        inputs = config.get("inputs")
        _halt(not isinstance(inputs, dict) or set(inputs) != INPUT_FIELDS, "INPUT_FIELDS_MISMATCH")
        assert isinstance(inputs, dict)
        allowed = authorization["allowed_roots"]
        try:
            core_root = _resolve_within(
                inputs.get("core_root"),
                allowed_roots=allowed,
                reason="INPUT_PATH_OUTSIDE_AUTHORITY",
            )
            catalog_root = _resolve_within(
                inputs.get("catalog_root"),
                allowed_roots=allowed,
                reason="INPUT_PATH_OUTSIDE_AUTHORITY",
            )
            ods_root = _resolve_within(
                inputs.get("ods_root"), allowed_roots=allowed, reason="INPUT_PATH_OUTSIDE_AUTHORITY"
            )
        except G1LoaderError as exc:
            raise AdapterHalt("READ_AUTHORITY_UNBOUND", {"reason": exc.reason}) from exc
        lineage_input = inputs.get("lineage_paths")
        lineage_paths: dict[str, Path] = {}
        if isinstance(lineage_input, dict):
            for lane, value in lineage_input.items():
                try:
                    lineage_paths[lane] = _resolve_within(
                        value, allowed_roots=allowed, reason="LINEAGE_PATH_OUTSIDE_AUTHORITY"
                    )
                except G1LoaderError as exc:
                    raise AdapterHalt(
                        "READ_AUTHORITY_UNBOUND",
                        {"lane": lane, "reason": exc.reason},
                    ) from exc
        day = str(config["market_date"])
        try:
            context = validate_core_context(core_root=core_root, day=day)
        except SourceEvidenceError as exc:
            raise AdapterHalt("INPUT_IDENTITY_MISMATCH", {"reason": exc.reason}) from exc
        detail["core_receipt_sha256"] = context.receipt_sha256
        detail["manifest_sha256"] = context.manifest_sha256
        catalog_file = catalog_root / "catalog.json"
        _halt(not catalog_file.is_file(), "INPUT_IDENTITY_MISMATCH", {"reason": "CATALOG_ABSENT"})
        try:
            catalog = json.loads(catalog_file.read_bytes())
        except (OSError, json.JSONDecodeError) as exc:
            raise AdapterHalt("INPUT_IDENTITY_MISMATCH", {"reason": "CATALOG_UNREADABLE"}) from exc
        member_lineage_paths = {
            lane: path for lane, path in lineage_paths.items() if lane == HARD_MEMBER_LANE
        }
        try:
            chain = verify_source_chain(
                core_root=core_root,
                catalog_root=catalog_root,
                ods_root=ods_root,
                day=day,
                purpose_id=str(config["purpose_id"]),
                consumer_id=str(config["consumer_id"]),
                m0_ref=str(config["m0_ref"]),
                lineage_paths=member_lineage_paths or None,
                verified_at=observed_at,
            )
        except SourceEvidenceError as exc:
            raise AdapterHalt("INPUT_IDENTITY_MISMATCH", {"reason": exc.reason}) from exc
        lanes[HARD_MEMBER_LANE] = {
            "status": "VERIFIED" if chain["status"] == "VERIFIED" else "CHAIN_INCOMPLETE",
            "artifact_failures": chain["artifact_failures"],
            "lineage": chain["lineage"],
        }
        events_lane = REQUIRED_LANES[1]
        try:
            lanes[events_lane] = verify_lane_selection(
                catalog=catalog, lane=events_lane, ods_root=ods_root
            )
        except G1LoaderError as exc:
            lanes[events_lane] = {"lane": events_lane, "status": "FAILED", "reason": exc.reason}
        lineage_path = lineage_paths.get(events_lane)
        if lineage_path is None:
            lanes[events_lane]["lineage"] = [{"lane": events_lane, "status": "UNKNOWN"}]
        elif lanes[events_lane].get("status") == "VERIFIED":
            try:
                lanes[events_lane]["lineage"] = [
                    verify_lineage(
                        lineage_path=lineage_path,
                        lane=events_lane,
                        release_id=str(lanes[events_lane]["release_id"]),
                        ods_root=ods_root,
                        current_market_date=day,
                    )
                ]
            except SourceEvidenceError as exc:
                lanes[events_lane]["lineage"] = [
                    {"lane": events_lane, "status": "FAILED", "reason": exc.reason}
                ]
        detail["lanes"] = lanes
        all_verified = (
            chain is not None
            and chain["status"] == "VERIFIED"
            and lanes.get(events_lane, {}).get("status") == "VERIFIED"
            and all(
                row.get("status") == "VERIFIED"
                for row in lanes.get(events_lane, {}).get("lineage", [])
            )
        )
        state = (
            "MATERIAL_BYTES_VERIFIED_PENDING_QUALIFICATION_REVIEW"
            if all_verified
            else "CHAIN_INCOMPLETE"
        )
    except AdapterHalt as halt:
        state = halt.state
        detail.update(halt.detail)
    result = {
        "schema": RESULT_SCHEMA,
        "state": state,
        "qualification": "SOURCE_QUALIFICATION_UNBOUND",
        "market_date": config.get("market_date"),
        "purpose_id": config.get("purpose_id"),
        "consumer_id": config.get("consumer_id"),
        "verified_at": observed_at.isoformat(),
        "detail": detail,
        "boundary": (
            "byte verification output is local evidence preparation only; it is not "
            "admission, publication, visibility, or SOURCE_OBSERVED qualification"
        ),
    }
    if chain is not None:
        result["chain"] = {
            "status": chain["status"],
            "market_date": chain["market_date"],
            "member_count": len(chain["members"]),
            "artifact_count": len(chain["artifacts"]),
            "artifact_failures": chain["artifact_failures"],
            "lineage": chain["lineage"],
        }
    if output_path is not None:
        result["output"] = _emit_result(output_path, result)
    return result


def _emit_result(output_path: Path, result: dict[str, Any]) -> dict[str, Any]:
    """Write the result idempotently; conflicting same-name output fails closed."""
    raw = _canonical_bytes(result)
    if output_path.exists():
        try:
            existing = output_path.read_bytes()
        except OSError as exc:
            raise G1LoaderError("OUTPUT_EXISTING_UNREADABLE") from exc
        if existing == raw:
            return {
                "path": str(output_path),
                "sha256": _sha256_prefixed_file(output_path),
                "action": "RETAINED_EXISTING_IDENTICAL",
            }
        raise G1LoaderError("OUTPUT_CONTENT_CONFLICT")
    _write_atomic(output_path, raw)
    return {
        "path": str(output_path),
        "sha256": _sha256_prefixed_file(output_path),
        "action": "WRITE_NEW",
    }
