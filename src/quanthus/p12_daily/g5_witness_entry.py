"""G5 raw witness read entry (round g5-witness-entry-dev1-succ6-r1).

Dispatch: receipts/g5-witness-entry-dev1-succ6/DISPATCH-BRIEF.md sha256
ea9539f0; authorization P12-726-G4-G5-CAPTURE-LOCAL-START.json sha256
b51b6ad1 p12_scope.  Isolated, default-off, carries no account, action or
E5 power of any kind.

The witness performs the entitled same-channel raw read strictly after a
real Core commit and before the first-use sidecar publication: it re-reads
the same job channel's same-batch snapshot (DATES.json index, optional
CURRENT pointer, the selected run's core receipt / manifest / full
constrained member closure) through the real p10_source_evidence machinery,
boundary-re-reads the channel bytes at the end, and atomically seals the
quanthus.p10.726.channel-read-credential.v1 credential (exactly the seven
contract fields) plus an independent custody envelope into a custody root
that must not have any P10-writable ancestor.

Default-off: nothing runs unless a witness config is explicitly declared
(QUANTHUS_P12_G5_WITNESS_CONFIG or an explicit argument).  The witness
never writes anywhere except inside its declared custody root - no channel
mutation, no use events, and 5m index rewrites are structurally irrelevant
because the witness never writes to the channel at all.
"""

from __future__ import annotations

import getpass
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from quanthus.p10_source_evidence import (
    READ_CREDENTIAL_SCHEMA,
    SourceEvidenceError,
    validate_core_context,
)
from quanthus.pipelines.securities_warehouse.base22 import file_sha

CONFIG_ENV = "QUANTHUS_P12_G5_WITNESS_CONFIG"
CONFIG_SCHEMA = "quanthus.p12.726.g5-witness-config.v1"
ENVELOPE_SCHEMA = "quanthus.p12.726.g5-witness-envelope.v1"
DEFAULT_MEMBER_IDS = ("dwd_security_bar", "dwd_trading_calendar")


class WitnessError(ValueError):
    """Witness boundary failure; the read never partially completes."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _fail(reason: str) -> None:
    raise WitnessError(reason)


def read_witness_config(path: Path | None = None) -> dict[str, Any] | None:
    """Read the declared witness config; None when nothing is declared.

    Declaration is explicit only: an argument path or the
    QUANTHUS_P12_G5_WITNESS_CONFIG environment variable.  A declared but
    unreadable/malformed file is a witness error, never a silent fallback.
    """
    raw = str(path) if path is not None else os.environ.get(CONFIG_ENV, "").strip()
    if not raw:
        return None
    target = Path(raw)
    try:
        doc = json.loads(target.read_bytes())
    except (OSError, ValueError) as exc:
        _fail(f"WITNESS_CONFIG_UNREADABLE: {exc}")
    if not isinstance(doc, dict) or doc.get("schema_version") != CONFIG_SCHEMA:
        _fail("WITNESS_CONFIG_SCHEMA_MISMATCH")
    return doc


def _refuse_under(root: Path, ancestor_value: Any) -> None:
    ancestor = Path(str(ancestor_value)).resolve()
    if root == ancestor or ancestor in root.parents:
        _fail(f"WITNESS_CUSTODY_UNDER_P10_WRITABLE: {root} under {ancestor}")


def validate_custody_root(
    custody: Path,
    forbidden_ancestors: Any,
    *,
    intrinsic_ancestors: tuple = (),
) -> Path:
    """The custody root must not sit inside or equal any P10-writable ancestor.

    G5W-F1 (independent review rework round): the declared ancestor list is
    a REQUIRED non-empty list of strings - an omitted, empty or malformed
    declaration refuses with the named reason instead of silently dropping
    the isolation check.  The intrinsic ancestors (the job root and the
    resolved core chain) are unconditional: they are P10-writable by
    construction regardless of what the deployment declares.
    """
    if (
        not isinstance(forbidden_ancestors, (list, tuple))
        or not forbidden_ancestors
        or any(not isinstance(item, str) or not item.strip() for item in forbidden_ancestors)
    ):
        _fail("WITNESS_CUSTODY_DECLARATION_REQUIRED")
    root = custody.resolve()
    for entry in list(forbidden_ancestors) + list(intrinsic_ancestors):
        _refuse_under(root, entry)
    return root


def _sha256_file(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


def _read_channel_bytes(job_root: Path) -> dict[str, Any]:
    """One consistent read of the channel index and optional pointer."""
    index_path = job_root / "DATES.json"
    if not index_path.is_file():
        _fail("WITNESS_DATES_INDEX_ABSENT")
    out = {
        "dates_sha256": _sha256_file(index_path),
        "dates_bytes": index_path.read_bytes(),
    }
    pointer_path = job_root / "CURRENT_DAILY_CORE_BASE24.json"
    if pointer_path.is_file():
        out["current_pointer_sha256"] = _sha256_file(pointer_path)
        out["pointer_bytes"] = pointer_path.read_bytes()
    else:
        out["current_pointer_sha256"] = None
        out["pointer_bytes"] = None
    return out


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".pending-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _atomic_write_preserve(path: Path, payload: bytes, *, dedupe: bool = True) -> tuple[Path, bool]:
    """G5W-F3 collision-proof artifact write.

    With dedupe (credentials and envelopes), identical bytes already in
    place replay as a no-op - the idempotency contract.  Without dedupe
    (failure artifacts), every attempt is preserved additively even when
    byte-identical: repeated failures are distinct evidence events and the
    rework contract requires all of them preserved.  Differing or repeated
    content never overwrites - the payload lands at an additive -n numbered
    sibling.  Returns (path_written_or_existing, wrote).
    """
    if dedupe:
        if path.is_file() and path.read_bytes() == payload:
            return path, False
    candidate = path
    serial = 1
    while candidate.exists():
        if dedupe and candidate.is_file() and candidate.read_bytes() == payload:
            return candidate, False
        serial += 1
        candidate = path.with_name(f"{path.stem}-{serial}{path.suffix}")
    _atomic_write(candidate, payload)
    return candidate, True


def _canonical(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        + b"\n"
    )


def perform_witness_read(
    config: dict[str, Any],
    *,
    now=None,
) -> dict[str, Any]:
    """Perform one G5 witness read.  Returns the sealed artifact paths and
    the credential dict; raises WitnessError / SourceEvidenceError on any
    boundary failure, preserving the failed attempt as a failure artifact
    inside the custody root when the custody root itself is valid.

    config keys:
      job_root, market_date, reader, channel, custody_root,
      p10_writable_ancestors (list), member_ids (optional),
      sidecar_probe_path (optional file whose existence means the first-use
      sidecar was already published - the read is then too late),
      release_manifest_path + project_root (optional envelope version pin).
    """
    clock = now or (lambda: datetime.now(timezone.utc).astimezone())
    job_root = Path(str(config.get("job_root") or "")).resolve()
    if not job_root.is_dir():
        _fail("WITNESS_JOB_ROOT_ABSENT")
    day = str(config.get("market_date") or "")
    if not day:
        _fail("WITNESS_MARKET_DATE_REQUIRED")
    reader = str(config.get("reader") or "")
    channel = str(config.get("channel") or "")
    if not reader or not channel:
        _fail("WITNESS_IDENTITY_REQUIRED")
    custody_raw = config.get("custody_root")
    if not custody_raw:
        _fail("WITNESS_CUSTODY_REQUIRED")
    # G5W-F1 two-phase custody validation: the declared ancestor list is
    # validated first (missing/empty/malformed refuses before ANY read), and
    # the job root is an unconditional intrinsic P10-writable ancestor.  The
    # resolved core chain joins the intrinsic set once the entry resolves -
    # a custody declared inside the core chain is refused the moment the
    # chain is known, before any artifact write.
    custody = validate_custody_root(
        Path(str(custody_raw)),
        config.get("p10_writable_ancestors"),
        intrinsic_ancestors=(str(job_root),),
    )
    member_ids = tuple(config.get("member_ids") or DEFAULT_MEMBER_IDS)

    probe = config.get("sidecar_probe_path")
    if probe and Path(str(probe)).exists():
        _fail("WITNESS_AFTER_SIDECAR: first-use sidecar already published for this batch")

    started = clock()
    failure: dict[str, Any] | None = None
    failure_source: Exception | None = None
    try:
        # 1. commit anchor: the market-date entry must be present in the
        #    channel index before any byte read - a missing entry means the
        #    real commit has not happened (or named another day).
        first = _read_channel_bytes(job_root)
        # G5W-F2: a malformed channel index is a typed witness failure with
        # a preserved failure artifact - raw JSON/Unicode exceptions never
        # leak out of the witness boundary.
        try:
            index = json.loads(first["dates_bytes"])
        except (ValueError, UnicodeDecodeError) as exc:
            _fail(f"WITNESS_DATES_INDEX_MALFORMED: {type(exc).__name__}")
        if not isinstance(index, dict):
            _fail("WITNESS_DATES_INDEX_MALFORMED: not a json object")
        entry = (index.get("dates") or {}).get(day)
        if not isinstance(entry, dict):
            _fail("WITNESS_COMMIT_ENTRY_MISSING")
        core_value = entry.get("core")
        if not isinstance(core_value, str) or not core_value:
            _fail("WITNESS_COMMIT_ENTRY_CORE_REQUIRED")
        core_root = Path(core_value).resolve()
        # phase two of custody validation: the resolved core chain is
        # P10-writable by construction, independent of the declaration.
        for intrinsic in (str(core_root), str(core_root.parent)):
            _refuse_under(custody, intrinsic)

        # 2. same-batch snapshot read through the real contract machinery:
        #    receipt date/path, manifest bytes and the full member closure
        #    are all re-verified from live bytes here.
        try:
            context = validate_core_context(core_root=core_root, day=day, member_ids=member_ids)
        except SourceEvidenceError:
            raise
        except (ValueError, UnicodeDecodeError, OSError) as exc:
            _fail(f"WITNESS_READ_BOUNDARY_ERROR: {type(exc).__name__}")
        members = [
            {
                "member_id": row["member_id"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
            }
            for row in context.members
        ]

        # 3. boundary re-read: the channel bytes at the end must be the same
        #    snapshot as at the start; drift fails closed and the failed
        #    attempt is preserved - a later re-read carries new real clocks.
        last = _read_channel_bytes(job_root)
        if last["dates_sha256"] != first["dates_sha256"]:
            _fail("WITNESS_SNAPSHOT_DRIFT: DATES.json changed during the read")
        if last["current_pointer_sha256"] != first["current_pointer_sha256"]:
            _fail("WITNESS_SNAPSHOT_DRIFT: CURRENT pointer changed during the read")

        ended = clock()
        credential = {
            "schema": READ_CREDENTIAL_SCHEMA,
            "reader": reader,
            "channel": channel,
            "job_root": str(job_root),
            "market_date": day,
            "observed": {
                "dates_sha256": first["dates_sha256"],
                "current_pointer_sha256": first["current_pointer_sha256"],
                "core_receipt_sha256": context.receipt_sha256,
                "manifest_sha256": context.manifest_sha256,
                "members": members,
            },
            "clock": {"start": started.isoformat(), "end": ended.isoformat()},
        }
    except (WitnessError, SourceEvidenceError) as exc:
        ended = clock()
        if isinstance(exc, SourceEvidenceError):
            failure_source = exc
        reason = exc.reason if isinstance(exc, SourceEvidenceError) else str(exc)
        failure = {
            "schema": "quanthus.p12.726.g5-witness-failure.v1",
            "reader": reader,
            "channel": channel,
            "job_root": str(job_root),
            "market_date": day,
            "failure_reason": reason,
            "clock": {"start": started.isoformat(), "end": ended.isoformat()},
        }

    # 4. atomic seal in one write unit under the custody root.  G5W-F3: all
    # three artifact kinds write through collision-proof preservation -
    # identical bytes replay as a no-op, differing content lands additively
    # and never overwrites a prior artifact.
    #
    # G5W-R1 (rework round 2): a custody-validation failure NEVER enters the
    # in-custody failure-artifact channel.  The custody root was just refused
    # as P10-writable, so writing the failure artifact there would violate
    # the isolation the refusal exists to protect - the failure raises
    # directly with zero writes, uniformly across both validation phases.
    run_dir = custody / day / f"read-{started.strftime('%Y%m%dT%H%M%S%f')}"
    if failure is not None:
        if failure["failure_reason"].startswith("WITNESS_CUSTODY_"):
            if failure_source is not None:
                raise failure_source
            raise WitnessError(
                failure["failure_reason"]
                + " (custody refusal: zero writes anywhere, no artifact channel)"
            )
        failure_path, _w = _atomic_write_preserve(
            run_dir / "witness-failure.json", _canonical(failure), dedupe=False
        )
        if failure_source is not None:
            raise failure_source
        raise WitnessError(failure["failure_reason"] + f" (preserved at {failure_path})")

    cred_bytes = _canonical(credential)
    cred_sha = "sha256:" + __import__("hashlib").sha256(cred_bytes).hexdigest()
    version = {}
    manifest_rel = config.get("release_manifest_path")
    if manifest_rel:
        try:
            doc = json.loads((Path(str(config.get("project_root") or ".")) / str(manifest_rel)).read_bytes())
            entry_code = (doc.get("code_entry") or {})
            version = {
                "release_manifest_path": str(manifest_rel),
                "code_commit": entry_code.get("code_commit"),
                "code_tree": entry_code.get("code_tree"),
            }
        except (OSError, ValueError):
            version = {"release_manifest_path": str(manifest_rel), "unreadable": True}
    # Idempotency preserved: a byte-identical re-seal is a no-op replay;
    # distinct content never overwrites - it lands at an additive sibling.
    # The credential is sealed first so the envelope pins its ACTUAL path.
    cred_path, _cw = _atomic_write_preserve(
        run_dir / "channel-read-credential.json", cred_bytes
    )
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "credential_sha256": cred_sha,
        "run": {
            "pid": os.getpid(),
            "uid": os.getuid() if hasattr(os, "getuid") else None,
            "gid": os.getgid() if hasattr(os, "getgid") else None,
            "user": getpass.getuser(),
        },
        "version": version,
        "custody_root": str(custody),
        "credential_path": str(cred_path),
        "clock": {"start": started.isoformat(), "end": ended.isoformat()},
    }
    env_bytes = _canonical(envelope)
    env_path, _ew = _atomic_write_preserve(run_dir / "custody-envelope.json", env_bytes)
    return {
        "credential": credential,
        "credential_path": str(cred_path),
        "envelope_path": str(env_path),
        "credential_sha256": cred_sha,
        "custody_root": str(custody),
        "run_dir": str(run_dir),
    }


def witness_read_if_declared(*, now=None, config_path: Path | None = None):
    """Default-off entry point: None when nothing is declared."""
    config = read_witness_config(config_path)
    if config is None:
        return None
    return perform_witness_read(config, now=now)


__all__ = [
    "CONFIG_ENV",
    "CONFIG_SCHEMA",
    "ENVELOPE_SCHEMA",
    "WitnessError",
    "perform_witness_read",
    "read_witness_config",
    "validate_custody_root",
    "witness_read_if_declared",
]
