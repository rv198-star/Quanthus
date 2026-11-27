"""Default-off G4 commit-credential capture inside the Core publication lock.

G4 for issue 726: after the real DATES index update and the real Core CURRENT pointer
commit complete inside the existing publication.lock, the actual publisher seals one
quanthus.p10.726.core-commit-credential.v1 document into a dedicated isolated root.
The credential binds the actual publisher identity, the measured commit-action clock
interval, the operation type, and the commit-time descriptor/manifest/index/pointer
digests are bound through the structured capture result and re-verified on real bytes
by the existing verify_commit_credential chain.

Contract rules enforced here:

- The seam is opt-in and default-off. Without an explicit enabled config there is zero
  capture I/O and no default write root anywhere.
- The credential is only minted after the same-version DATES and Core CURRENT commits
  actually completed in this publish call and the CURRENT core pointer selects this
  same committed version. Ordinary Core behavior, legacy pointers and the existing
  publication contract are unchanged.
- Idempotence is by commit identity: market date + descriptor + event + publisher +
  channel + job root. A rerun of the same commit reuses the original bytes and the
  original action clock untouched; 5m-only or status-only index rewrites never mint a
  new purpose event. A same-day genuinely different core requires an explicit
  version_event authority in the capture config, otherwise the gap is named.
- Conflicting content at the same identity path is never overwritten; the original
  bytes are preserved and the failure stays scoped to the new use.
- Capture failure never breaks the ordinary Core publication: it produces a structured
  scoped diagnostic appended best-effort next to the run receipt. The publisher lock
  is never held waiting for any reader and the capture never depends on G5.
- Build receipts, file mtimes, or after-the-fact observation never substitute for the
  actual capture clock measured around the committed publish action inside the lock.

Minimal P12 handoff shape: the sealed credential file plus the existing verification
chain verify_commit_credential -> prepare_publication_commit. P12's G5 read, path A,
H1 and consumer clocks are out of scope for this module.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from quanthus.pipelines.securities_warehouse.base22 import file_sha

CAPTURE_CONFIG_SCHEMA = "quanthus.p10.726.g4-capture-config.v1"
CAPTURE_RESULT_SCHEMA = "quanthus.p10.726.g4-capture-result.v1"
COMMIT_CREDENTIAL_SCHEMA = "quanthus.p10.726.core-commit-credential.v1"
SHANGHAI = ZoneInfo("Asia/Shanghai")
SHA_HEX64 = re.compile(r"[0-9a-f]{64}")
DIAGNOSTICS_NAME = "p10-g4-commit-capture-diagnostics.jsonl"

CONFIG_FIELDS = {
    "schema",
    "credential_root",
    "publisher",
    "channel",
    "event",
    "version_event",
}

EVENTS = {"PUBLISH", "REVISE", "WITHDRAW"}


class CaptureError(ValueError):
    """Stable capture boundary failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise CaptureError(reason)


def _sha256_prefixed_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise CaptureError("COMMITTED_STATE_UNREADABLE") from exc
    _require(isinstance(value, dict), "COMMITTED_STATE_INVALID")
    return value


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


def capture_now() -> datetime:
    """The capture clock source used by the publisher inside the commit action."""
    return datetime.now(tz=SHANGHAI)


def load_capture_config(cycle_config: dict[str, Any]) -> dict[str, Any] | None:
    """Read the explicit opt-in capture config; missing or disabled means no capture."""
    raw = cycle_config.get("p10_g4_commit_capture")
    if raw is None:
        return None
    _require(isinstance(raw, dict), "INVALID_CAPTURE_SEAM_CONFIG")
    if raw.get("enabled") is not True:
        return None
    base = cycle_config.get("root")
    if isinstance(raw.get("config"), str):
        config_path = Path(raw["config"])
        if not config_path.is_absolute() and isinstance(base, str):
            config_path = Path(base) / config_path
        try:
            config = json.loads(config_path.read_bytes())
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureError("CAPTURE_CONFIG_UNREADABLE") from exc
        _require(isinstance(config, dict), "CAPTURE_CONFIG_INVALID")
    else:
        embedded = raw.get("config")
        _require(isinstance(embedded, dict), "CAPTURE_CONFIG_REQUIRED")
        config = dict(embedded)
    _require(set(config) == CONFIG_FIELDS, "CAPTURE_CONFIG_FIELDS_MISMATCH")
    _require(config.get("schema") == CAPTURE_CONFIG_SCHEMA, "CAPTURE_CONFIG_SCHEMA_MISMATCH")
    _require(
        isinstance(config.get("credential_root"), str) and config["credential_root"],
        "CREDENTIAL_ROOT_REQUIRED",
    )
    for key in ("publisher", "channel"):
        _require(isinstance(config.get(key), str) and config[key], "CAPTURE_IDENTITY_REQUIRED")
    event = config.get("event")
    _require(event in EVENTS, "CAPTURE_EVENT_INVALID")
    version_event = config.get("version_event")
    if event != "PUBLISH":
        _require(isinstance(version_event, dict), "VERSION_EVENT_AUTHORITY_REQUIRED")
        assert isinstance(version_event, dict)
        _require(
            isinstance(version_event.get("reason"), str) and version_event["reason"],
            "VERSION_EVENT_REASON_REQUIRED",
        )
        _require(
            isinstance(version_event.get("corrects_record_id"), str)
            and version_event["corrects_record_id"].startswith("sha256:"),
            "VERSION_EVENT_TARGET_REQUIRED",
        )
    elif version_event is not None:
        raise CaptureError("PUBLISH_EXPLICIT_TARGET_UNEXPECTED")
    return config


def _credential_filename(market_date: str, descriptor_sha256: str) -> str:
    digest = descriptor_sha256.removeprefix("sha256:")
    return f"core-commit-credential-{market_date}-{digest[:16]}.json"


def _committed_facts(job_root: Path, market_date: str) -> dict[str, Any]:
    """Read the committed same-version facts inside the lock: entry, pointer, bytes."""
    index_path = job_root / "DATES.json"
    _require(index_path.is_file(), "COMMIT_DATES_INDEX_ABSENT")
    index = _read_json(index_path)
    dates = index.get("dates")
    _require(isinstance(dates, dict), "COMMIT_DATES_INDEX_INVALID")
    entry = dates.get(market_date)
    _require(isinstance(entry, dict), "COMMIT_ENTRY_MISSING")
    core_value = entry.get("core")
    _require(isinstance(core_value, str) and core_value, "COMMIT_ENTRY_CORE_REQUIRED")
    core_root = Path(core_value).resolve()
    receipt_path = core_root.parent / "core-receipt.json"
    _require(receipt_path.is_file(), "CORE_RECEIPT_REQUIRED")
    manifest_path = core_root / "manifest.json"
    _require(manifest_path.is_file(), "CORE_MANIFEST_REQUIRED")
    receipt_sha = _sha256_prefixed_file(receipt_path)
    manifest_sha = _sha256_prefixed_file(manifest_path)
    receipt = _read_json(receipt_path)
    _require(receipt.get("market_date") == market_date, "COMMIT_RECEIPT_DATE_MISMATCH")
    _require(Path(str(receipt.get("core"))).resolve() == core_root, "COMMIT_RECEIPT_PATH_MISMATCH")
    receipt_manifest = str(receipt.get("core_manifest_sha256"))
    _require(
        receipt_manifest in {manifest_sha, file_sha(manifest_path)},
        "COMMIT_RECEIPT_MANIFEST_MISMATCH",
    )
    entry_manifest = str(entry.get("core_manifest_sha256"))
    _require(
        entry_manifest in {manifest_sha, file_sha(manifest_path)},
        "COMMIT_ENTRY_MANIFEST_MISMATCH",
    )
    pointer_path = job_root / "CURRENT_DAILY_CORE_BASE24.json"
    pointer_sha = None
    pointer_selected_same = None
    if pointer_path.is_file():
        pointer = _read_json(pointer_path)
        selected = pointer.get("entry")
        if isinstance(selected, dict) and selected.get("market_date") == market_date:
            selected_manifest = str(selected.get("core_manifest_sha256"))
            pointer_selected_same = selected_manifest in {
                manifest_sha,
                file_sha(manifest_path),
            }
        else:
            pointer_selected_same = False
        pointer_sha = _sha256_prefixed_file(pointer_path)
    return {
        "core_root": str(core_root),
        "descriptor_sha256": receipt_sha,
        "manifest_sha256": manifest_sha,
        "index_sha256": _sha256_prefixed_file(index_path),
        "current_pointer_sha256": pointer_sha,
        "pointer_selected_same_version": pointer_selected_same,
    }


def _capture(
    *,
    config: dict[str, Any],
    cycle_config: dict[str, Any],
    entry: dict[str, Any],
    commit_started: datetime | None,
    clock_now: Any,
) -> dict[str, Any]:
    market_date = entry.get("market_date")
    job_root = Path(str(cycle_config["root"])).resolve()
    now = clock_now or capture_now
    # The commit-action clock end is measured at capture entry: the publisher calls
    # this seam immediately after both commit writes completed inside the same lock,
    # so this instant bounds the actual commit interval before any capture I/O.
    ended = now()
    outcome: dict[str, Any] = {
        "schema": CAPTURE_RESULT_SCHEMA,
        "market_date": market_date,
        "publisher": config["publisher"],
        "channel": config["channel"],
    }
    facts = _committed_facts(job_root, str(market_date))
    descriptor = facts["descriptor_sha256"]
    digest = descriptor.removeprefix("sha256:")
    _require(SHA_HEX64.fullmatch(digest) is not None, "COMMIT_DESCRIPTOR_INVALID")
    credential_root = Path(config["credential_root"]).resolve()
    _require(
        credential_root != job_root and job_root not in credential_root.parents,
        "CREDENTIAL_ROOT_OVERLAPS_PUBLICATION",
    )
    target = credential_root / _credential_filename(str(market_date), descriptor)
    candidate_identity = {
        "schema": COMMIT_CREDENTIAL_SCHEMA,
        "event": config["event"],
        "publisher": config["publisher"],
        "channel": config["channel"],
        "job_root": str(job_root),
        "market_date": market_date,
    }
    if target.is_file():
        existing = _read_json(target)
        same_identity = all(
            existing.get(key) == candidate_identity[key] for key in candidate_identity
        )
        if not same_identity:
            outcome.update(
                {
                    "state": "IDENTITY_CONFLICT_PRESERVED",
                    "reason": "G4_CREDENTIAL_IDENTITY_CONFLICT",
                    "credential_path": str(target),
                    "preserved_sha256": _sha256_prefixed_file(target),
                    "facts": facts,
                    "minted": False,
                }
            )
            return outcome
        outcome.update(
            {
                "state": "REUSED_EXISTING_CREDENTIAL",
                "reason": "same commit identity; original bytes and clock retained",
                "credential_path": str(target),
                "credential_sha256": _sha256_prefixed_file(target),
                "clock": existing.get("clock"),
                "facts": facts,
                "minted": False,
            }
        )
        return outcome
    if facts["pointer_selected_same_version"] is not True:
        outcome.update(
            {
                "state": "COMMIT_POINTER_NOT_SAME_VERSION",
                "reason": (
                    "the committed CURRENT core pointer does not select this same "
                    "version; the occurred same-version commit cannot be established"
                ),
                "facts": facts,
                "minted": False,
            }
        )
        return outcome
    same_day = (
        sorted(credential_root.glob(f"core-commit-credential-{market_date}-*.json"))
        if credential_root.is_dir()
        else []
    )
    if same_day and config["event"] == "PUBLISH":
        outcome.update(
            {
                "state": "VERSION_EVENT_AUTHORITY_REQUIRED",
                "reason": (
                    "same market date already carries a different committed core; "
                    "an explicit version_event authority is required for REVISE/WITHDRAW"
                ),
                "existing": [str(path) for path in same_day],
                "facts": facts,
                "minted": False,
            }
        )
        return outcome
    _require(commit_started is not None, "COMMIT_CLOCK_UNMEASURED")
    candidate = {
        **candidate_identity,
        "clock": {"start": commit_started.isoformat(), "end": ended.isoformat()},
    }
    _write_atomic(target, _canonical_bytes(candidate))
    outcome.update(
        {
            "state": "CREDENTIAL_SEALED",
            "credential_path": str(target),
            "credential_sha256": _sha256_prefixed_file(target),
            "clock": candidate["clock"],
            "facts": facts,
            "minted": True,
        }
    )
    return outcome


def capture_after_commit(
    *,
    cycle_config: dict[str, Any],
    entry: dict[str, Any],
    commit_started: datetime | None = None,
    clock_now: Any = None,
) -> dict[str, Any] | None:
    """Seal or reuse the G4 commit credential inside the existing publication lock.

    Called by publish() strictly after the real DATES index update and the real Core
    CURRENT pointer commit of the same version, with the clock start measured before
    those commit writes began. Returns a structured result or None when the seam is
    not configured. All capture failures stay scoped to the new use.
    """
    config = load_capture_config(cycle_config)
    if config is None:
        return None
    outcome: dict[str, Any] = {
        "schema": CAPTURE_RESULT_SCHEMA,
        "market_date": entry.get("market_date"),
    }
    try:
        return _capture(
            config=config,
            cycle_config=cycle_config,
            entry=entry,
            commit_started=commit_started,
            clock_now=clock_now,
        )
    except CaptureError as exc:
        outcome.update(
            {
                "publisher": config.get("publisher"),
                "channel": config.get("channel"),
                "state": "CAPTURE_SCOPED_FAILURE",
                "reason": exc.reason,
                "minted": False,
            }
        )
        return outcome
    except OSError as exc:
        outcome.update(
            {
                "publisher": config.get("publisher"),
                "channel": config.get("channel"),
                "state": "CAPTURE_SCOPED_FAILURE",
                "reason": "CAPTURE_IO_FAILURE",
                "detail": type(exc).__name__,
                "minted": False,
            }
        )
        return outcome


def _diagnostics_path(entry: dict[str, Any]) -> Path | None:
    core = entry.get("core")
    if not isinstance(core, str) or not core:
        return None
    return Path(core).parent / DIAGNOSTICS_NAME


def _append_diagnostic(path: Path, outcome: dict[str, Any]) -> None:
    line = json.dumps(outcome, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def capture_commit_credential_if_configured(
    cycle_config: dict[str, Any],
    entry: dict[str, Any],
    *,
    commit_started: datetime | None = None,
) -> dict[str, Any] | None:
    """Publication-lock seam entry; any adapter failure stays scoped to the new use."""
    try:
        outcome = capture_after_commit(
            cycle_config=cycle_config, entry=entry, commit_started=commit_started
        )
    except Exception as exc:  # scoped defense: never break ordinary Core publication
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        outcome = {
            "schema": CAPTURE_RESULT_SCHEMA,
            "market_date": entry.get("market_date"),
            "state": "CAPTURE_SCOPED_FAILURE",
            "reason": getattr(exc, "reason", type(exc).__name__),
            "minted": False,
        }
    if outcome is None:
        return None
    diagnostics = _diagnostics_path(entry)
    if diagnostics is not None and diagnostics.parent.is_dir():
        try:
            _append_diagnostic(diagnostics, outcome)
            outcome["diagnostics"] = str(diagnostics)
        except OSError as exc:
            outcome["diagnostics_error"] = type(exc).__name__
    return outcome

