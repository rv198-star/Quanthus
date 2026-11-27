"""G5 custody copy carrier and independent digest registration.

Round g5-copy-carrier-dev1-succ6-r1; dispatch brief sha256 72423dba,
copy-channel contract in cosign addendum sha256 5fa541ee (three-step
fixing order: P12 independent registration first, P10 verification reads
the registered anchor, three clocks stay separate).

The carrier transports the sealed witness originals (channel-read-credential
+ custody-envelope) byte-for-byte into the parameterized copy root and
registers an independent digest document BEFORE any P10 verification pass:

  1. read the original bytes from the witness custody artifact paths,
  2. write byte-identical copies atomically (0640 group-readable files,
     0750 directories - the consumer_evidence write paradigm) under the
     declared copy root,
  3. re-read each copy and recompute sha256 as the byte-identity
     self-proof - any mismatch or write failure refuses with a named
     reason and never touches the originals,
  4. seal the quanthus.p12.726.g5-copy-registration.v1 registration
     (byte-deterministic canonical JSON) carrying the canonical source
     path verbatim from the custody envelope (never re-resolved), both
     full sha256 values, run/trading day/code commit-tree/channel, the
     witness start/end clocks, the actual copy completion clock and the
     copy success-or-named-failure outcome.

Default-off: nothing runs unless a copy config is explicitly declared
(QUANTHUS_P12_G5_COPY_CONFIG or an explicit argument).  The carrier never
mutates the witness module, consumer_evidence or daily_job behavior.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CONFIG_ENV = "QUANTHUS_P12_G5_COPY_CONFIG"
CONFIG_SCHEMA = "quanthus.p12.726.g5-copy-config.v1"
REGISTRATION_SCHEMA = "quanthus.p12.726.g5-copy-registration.v1"

COPY_FILE_MODE = 0o640
COPY_DIR_MODE = 0o750


class CopyCarrierError(ValueError):
    """Copy-carrier boundary failure; originals are never repaired or touched."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _fail(reason: str) -> None:
    raise CopyCarrierError(reason)


def read_copy_config(path: Path | None = None) -> dict[str, Any] | None:
    """Read the declared copy config; None when nothing is declared."""
    raw = str(path) if path is not None else os.environ.get(CONFIG_ENV, "").strip()
    if not raw:
        return None
    target = Path(raw)
    try:
        doc = json.loads(target.read_bytes())
    except (OSError, ValueError) as exc:
        _fail(f"COPY_CONFIG_UNREADABLE: {exc}")
    if not isinstance(doc, dict) or doc.get("schema_version") != CONFIG_SCHEMA:
        _fail("COPY_CONFIG_SCHEMA_MISMATCH")
    return doc


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _atomic_write_mode(path: Path, payload: bytes, mode: int) -> None:
    """consumer_evidence write paradigm: tmp + fsync + rename, 0640 file /
    0750 directory modes; an operator-provisioned directory keeps its own."""
    if not path.parent.is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, COPY_DIR_MODE)
        except OSError:
            pass
    tmp = path.with_name(path.name + f".{os.getpid():d}.tmp")
    try:
        with tmp.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _canonical(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        + b"\n"
    )


def perform_copy_transfer(
    config: dict[str, Any],
    *,
    now=None,
) -> dict[str, Any]:
    """Transport one witness artifact set and seal the registration.

    config keys:
      credential_path, envelope_path - the sealed witness originals
      copy_root                    - the parameterized destination root
      run_id (optional)            - copy sub-directory name; defaults to
                                     the witness start clock of the run
    Returns the registration dict and all paths; raises CopyCarrierError
    with a named reason on any failure.  The originals are read-only
    inputs throughout - they are never repaired, mutated or moved.
    """
    clock = now or (lambda: datetime.now(timezone.utc).astimezone())
    cred_path = Path(str(config.get("credential_path") or ""))
    env_path = Path(str(config.get("envelope_path") or ""))
    if not cred_path.is_file():
        _fail("COPY_CREDENTIAL_ORIGINAL_ABSENT")
    if not env_path.is_file():
        _fail("COPY_ENVELOPE_ORIGINAL_ABSENT")
    copy_root_value = config.get("copy_root")
    if not copy_root_value:
        _fail("COPY_ROOT_REQUIRED")

    started = clock()
    cred_bytes = cred_path.read_bytes()
    env_bytes = env_path.read_bytes()
    cred_sha = _sha256_bytes(cred_bytes)
    env_sha = _sha256_bytes(env_bytes)

    try:
        envelope = json.loads(env_bytes)
    except ValueError:
        _fail("COPY_ENVELOPE_UNREADABLE")
    # G5C-F3: malformed credential bytes are a typed carrier failure, never
    # a raw JSONDecodeError leaking out of the input boundary.
    try:
        credential = json.loads(cred_bytes)
    except ValueError as exc:
        _fail(f"COPY_CREDENTIAL_MALFORMED: {type(exc).__name__}")
    if not isinstance(credential, dict):
        _fail("COPY_CREDENTIAL_MALFORMED: not a json object")
    # G5C-F2: the independent registration anchors a verification pass, so
    # the credential must carry complete non-empty identity fields - null or
    # missing market_date/channel/reader refuse before anything is sealed.
    for field in ("market_date", "channel", "reader"):
        value = credential.get(field)
        if not isinstance(value, str) or not value.strip():
            _fail(f"COPY_CREDENTIAL_FIELD_INCOMPLETE: {field}")
    canonical_source = envelope.get("credential_path")
    if not isinstance(canonical_source, str) or not canonical_source:
        _fail("COPY_ENVELOPE_CANONICAL_PATH_MISSING")
    # G5C-F1: the artifact set must be coherent - the envelope's canonical
    # credential path resolves to the SAME original object being copied, and
    # the envelope's pinned credential sha equals the actual credential
    # bytes.  A cross-run mixup refuses before any copy or registration.
    try:
        canonical_resolved = Path(canonical_source).resolve()
    except (OSError, ValueError):
        _fail("COPY_INCOHERENT_ARTIFACT_SET: canonical path unresolvable")
    if canonical_resolved != cred_path.resolve():
        _fail(
            "COPY_INCOHERENT_ARTIFACT_SET: envelope canonical path resolves to"
            f" {canonical_resolved}, not the copied credential {cred_path.resolve()}"
        )
    envelope_cred_sha = envelope.get("credential_sha256")
    if isinstance(envelope_cred_sha, str) and envelope_cred_sha and envelope_cred_sha != cred_sha:
        _fail(
            "COPY_INCOHERENT_ARTIFACT_SET: envelope credential_sha256 pins"
            " different bytes than the copied credential"
        )
    witness_clock = envelope.get("clock") or {}
    version = envelope.get("version") or {}
    run_id = str(config.get("run_id") or "").strip()
    if not run_id:
        stamp = str(witness_clock.get("start") or started.isoformat())
        run_id = "read-" + "".join(ch for ch in stamp if ch.isdigit())

    # byte-identical copies: write then re-read and recompute - the
    # self-proof is recomputation, never trust in the write succeeding.
    dest_dir = Path(str(copy_root_value)) / run_id
    outcomes: dict[str, Any] = {"copies": {}, "mismatches": []}
    copy_failed: str | None = None
    try:
        for name, payload, sha in (
            ("channel-read-credential.json", cred_bytes, cred_sha),
            ("custody-envelope.json", env_bytes, env_sha),
        ):
            dest = dest_dir / name
            if dest.is_file() and dest.read_bytes() == payload:
                outcomes["copies"][name] = {
                    "path": str(dest), "sha256": sha, "replayed_noop": True,
                }
                continue
            if dest.exists():
                # collision-proof additive naming, same paradigm as the
                # witness artifacts: distinct content never overwrites
                serial = 2
                candidate = dest.with_name(f"{dest.stem}-{serial}{dest.suffix}")
                while candidate.exists():
                    if candidate.is_file() and candidate.read_bytes() == payload:
                        break
                    serial += 1
                    candidate = dest.with_name(f"{dest.stem}-{serial}{dest.suffix}")
                if candidate.is_file() and candidate.read_bytes() == payload:
                    outcomes["copies"][name] = {
                        "path": str(candidate), "sha256": sha, "replayed_noop": True,
                    }
                    continue
                dest = candidate
            try:
                _atomic_write_mode(dest, payload, COPY_FILE_MODE)
            except OSError as exc:
                _fail(f"COPY_WRITE_FAILED: {name}: {exc}")
            reread = dest.read_bytes()
            if _sha256_bytes(reread) != sha or reread != payload:
                outcomes["mismatches"].append(name)
                copy_failed = f"COPY_BYTES_MISMATCH: {name}"
                break
            outcomes["copies"][name] = {"path": str(dest), "sha256": sha, "replayed_noop": False}
    except CopyCarrierError as exc:
        copy_failed = exc.reason

    completed = clock()
    registration = {
        "schema": REGISTRATION_SCHEMA,
        "source_custody_canonical_path": canonical_source,
        "credential_sha256": cred_sha,
        "envelope_sha256": env_sha,
        "run_id": run_id,
        "market_date": credential.get("market_date"),
        "channel": credential.get("channel"),
        "reader": credential.get("reader"),
        "code_commit": version.get("code_commit"),
        "code_tree": version.get("code_tree"),
        "witness_clock": {
            "start": witness_clock.get("start"),
            "end": witness_clock.get("end"),
        },
        "copy_clock": {"start": started.isoformat(), "end": completed.isoformat()},
        "copy_outcome": copy_failed or "success",
        "copies": outcomes["copies"],
    }
    # The sealed registration carries stable facts only: the volatile
    # per-attempt bookkeeping flag (whether this attempt wrote or replayed
    # a copy) is reported in the function result but never embedded in the
    # byte-deterministic registration document.
    reg_document = {
        key: value for key, value in registration.items() if key != "copies"
    }
    reg_document["copies"] = {
        name: {"path": info["path"], "sha256": info["sha256"]}
        for name, info in outcomes["copies"].items()
    }
    reg_bytes = _canonical(reg_document)
    reg_path = dest_dir / "g5-copy-registration.json"
    try:
        if reg_path.is_file() and reg_path.read_bytes() == reg_bytes:
            pass
        else:
            if reg_path.exists():
                serial = 2
                candidate = reg_path.with_name(f"{reg_path.stem}-{serial}{reg_path.suffix}")
                while candidate.exists():
                    serial += 1
                    candidate = reg_path.with_name(f"{reg_path.stem}-{serial}{reg_path.suffix}")
                reg_path = candidate
            _atomic_write_mode(reg_path, reg_bytes, COPY_FILE_MODE)
    except OSError as exc:
        copy_failed = copy_failed or f"COPY_REGISTRATION_WRITE_FAILED: {exc}"

    if copy_failed is not None:
        _fail(copy_failed)
    return {
        "registration": reg_document,
        "registration_path": str(reg_path),
        "registration_sha256": _sha256_bytes(reg_bytes),
        "copies": outcomes["copies"],
        "copy_root": str(copy_root_value),
        "run_id": run_id,
    }


def copy_transfer_if_declared(*, now=None, config_path: Path | None = None):
    """Default-off entry point: None when nothing is declared."""
    config = read_copy_config(config_path)
    if config is None:
        return None
    return perform_copy_transfer(config, now=now)


__all__ = [
    "CONFIG_ENV",
    "CONFIG_SCHEMA",
    "REGISTRATION_SCHEMA",
    "CopyCarrierError",
    "copy_transfer_if_declared",
    "perform_copy_transfer",
    "read_copy_config",
]
