"""Opt-in group readability finalization for the P10 sidecar metadata root.

G5 publisher readability wiring for issue 726. The accepted SidecarStore contract is
unchanged: exactly one immutable write path, atomic inode installation, idempotent
retries and conflict refusal all stay inside the library. This module is a thin,
explicit opt-in finalizer that runs after the store commit and normalizes only the
contract-required JSON artifacts so an entitled read group can enumerate and read
them through the P12 path-A surface.

Rules enforced here:

- The scope is limited to the dedicated metadata root and its records directory as
  validated by the store contract (.lock, CONSUMER.json, records, .pending-* only).
  Private entries such as .lock and any .pending-* residue are never made readable.
- Group ownership and modes come from the explicit caller configuration, never from
  embedded deployment paths or group identities. Code carries no absolute deployment
  path and no actual production group.
- The finalizer is idempotent: running it twice yields the same state. It refuses to
  operate outside a dedicated sidecar root and never touches protected or Core roots.
- Permission changes happen after the atomic commit, so a failed finalization never
  truncates or mutates committed evidence bytes; the failure is reported per artifact.
"""

from __future__ import annotations

import grp
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

READABILITY_SCHEMA = "quanthus.p10.726.g5-readability-config.v1"
RESULT_SCHEMA = "quanthus.p10.726.g5-readability-result.v1"
RECORD_NAME = re.compile(r"[0-9]{8}-[0-9a-f]{64}\.json")

APPROVED_DIR_MODE = 0o2750
APPROVED_CREDENTIAL_MODE = 0o640

CONFIG_FIELDS = {"schema", "read_group", "dir_mode", "credential_mode"}


class ReadabilityError(ValueError):
    """Stable readability boundary failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ReadabilityError(reason)


@dataclass(frozen=True)
class ReadabilityConfig:
    """Explicit opt-in readability policy; absence of this object means disabled."""

    schema: str
    read_group: str
    dir_mode: int = APPROVED_DIR_MODE
    credential_mode: int = APPROVED_CREDENTIAL_MODE

    def __post_init__(self) -> None:
        _require(self.schema == READABILITY_SCHEMA, "INVALID_READABILITY_SCHEMA")
        _require(
            isinstance(self.read_group, str)
            and self.read_group.strip()
            and "/" not in self.read_group
            and ".." not in self.read_group,
            "READ_GROUP_INVALID",
        )
        for mode in (self.dir_mode, self.credential_mode):
            _require(type(mode) is int and 0 <= mode <= 0o7777, "INVALID_MODE_TYPE")
        _require(
            self.dir_mode & 0o050 == 0o050,
            "DIRECTORY_MUST_RETAIN_READER_TRAVERSAL",
        )
        _require(
            not self.dir_mode & 0o020,
            "DIRECTORY_MUST_BE_GROUP_READ_ONLY",
        )
        _require(
            not self.dir_mode & 0o007,
            "DIRECTORY_MUST_NOT_GRANT_WORLD",
        )
        _require(
            self.dir_mode == APPROVED_DIR_MODE,
            "DIRECTORY_MODE_NOT_APPROVED",
        )
        _require(
            self.credential_mode & 0o040,
            "CREDENTIAL_MUST_BE_GROUP_READABLE",
        )
        _require(
            self.credential_mode & 0o400,
            "CREDENTIAL_MUST_RETAIN_OWNER_READ",
        )
        _require(
            not (self.credential_mode & 0o137),
            "CREDENTIAL_MUST_NOT_GRANT_WRITE_OR_WORLD",
        )
        _require(
            self.credential_mode == APPROVED_CREDENTIAL_MODE,
            "CREDENTIAL_MODE_NOT_APPROVED",
        )

    @classmethod
    def from_dict(cls, raw: Any) -> ReadabilityConfig:
        _require(isinstance(raw, dict), "INVALID_READABILITY_CONFIG")
        _require(set(raw) == CONFIG_FIELDS, "READABILITY_FIELDS_MISMATCH")
        assert isinstance(raw, dict)
        return cls(
            schema=str(raw.get("schema")),
            read_group=str(raw.get("read_group")),
            dir_mode=raw.get("dir_mode"),
            credential_mode=raw.get("credential_mode"),
        )

    def resolve_gid(self) -> int:
        try:
            return grp.getgrnam(self.read_group).gr_gid
        except KeyError as exc:
            raise ReadabilityError("READ_GROUP_UNKNOWN") from exc


def _validate_dedicated_root(root: Path) -> None:
    _require(root.is_dir(), "METADATA_ROOT_ABSENT")
    _require(not root.is_symlink(), "STORE_SYMLINK")
    for entry in root.iterdir():
        _require(
            entry.name in {".lock", "CONSUMER.json", "records"}
            or entry.name.startswith(".pending-"),
            "STORE_NOT_DEDICATED",
        )
    records = root / "records"
    if records.exists():
        _require(records.is_dir() and not records.is_symlink(), "STORE_SYMLINK")


def finalize_metadata_readability(
    *,
    metadata_root: Path,
    config: ReadabilityConfig,
    protected_roots: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Normalize contract artifacts for the entitled read group, idempotently.

    Only CONSUMER.json, records/ and the immutable record envelopes inside it are
    normalized. The lock file, pending temporaries and anything outside the dedicated
    root are never touched. Returns a per-artifact disposition report.
    """
    root = metadata_root.absolute()
    resolved = root.resolve()
    for protected in protected_roots:
        target = protected.resolve()
        _require(
            not resolved.is_relative_to(target) and not target.is_relative_to(resolved),
            "STORE_SOURCE_OVERLAP",
        )
    _validate_dedicated_root(root)
    gid = config.resolve_gid()
    actions: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    def normalize_dir(path: Path) -> None:
        stat = path.stat()
        changed = []
        try:
            if stat.st_gid != gid:
                os.chown(path, -1, gid)
                changed.append("group")
            after_chown = path.stat()
            if (after_chown.st_mode & 0o7777) != config.dir_mode:
                os.chmod(path, config.dir_mode)
                changed.append("mode")
            verify_stat = path.stat()
            if verify_stat.st_gid != gid or (verify_stat.st_mode & 0o7777) != config.dir_mode:
                failures.append(
                    {
                        "path": str(path),
                        "error": "POST_CHANGE_VERIFICATION_FAILED",
                        "detail": "ownership or mode did not converge after change",
                    }
                )
                return
            actions.append(
                {
                    "path": str(path),
                    "kind": "directory",
                    "action": "NORMALIZED" if changed else "ALREADY_CONFORMING",
                    "changed": changed,
                }
            )
        except OSError as exc:
            failures.append({"path": str(path), "error": type(exc).__name__, "detail": str(exc)})

    def normalize_file(path: Path) -> None:
        stat = path.stat()
        changed = []
        try:
            if stat.st_gid != gid:
                os.chown(path, -1, gid)
                changed.append("group")
            after_chown = path.stat()
            if (after_chown.st_mode & 0o7777) != config.credential_mode:
                os.chmod(path, config.credential_mode)
                changed.append("mode")
            verify_stat = path.stat()
            if verify_stat.st_gid != gid or (
                verify_stat.st_mode & 0o7777
            ) != config.credential_mode:
                failures.append(
                    {
                        "path": str(path),
                        "error": "POST_CHANGE_VERIFICATION_FAILED",
                        "detail": "ownership or mode did not converge after change",
                    }
                )
                return
            actions.append(
                {
                    "path": str(path),
                    "kind": "credential",
                    "action": "NORMALIZED" if changed else "ALREADY_CONFORMING",
                    "changed": changed,
                }
            )
        except OSError as exc:
            failures.append({"path": str(path), "error": type(exc).__name__, "detail": str(exc)})

    normalize_dir(root)
    records_dir = root / "records"
    if records_dir.exists():
        normalize_dir(records_dir)
        for entry in sorted(records_dir.iterdir()):
            if entry.name.startswith(".pending-"):
                continue
            _require(not entry.is_symlink(), "STORE_SYMLINK")
            _require(
                entry.is_file() and RECORD_NAME.fullmatch(entry.name) is not None,
                "UNEXPECTED_EVENT_FILE",
            )
            normalize_file(entry)
    consumer = root / "CONSUMER.json"
    if consumer.is_file() and not consumer.is_symlink():
        normalize_file(consumer)
    state = "NORMALIZED" if actions and not failures else (
        "ALREADY_CONFORMING" if not failures else "PARTIAL_FAILURE"
    )
    if not failures and actions and all(item["action"] == "ALREADY_CONFORMING" for item in actions):
        state = "ALREADY_CONFORMING"
    return {
        "schema": RESULT_SCHEMA,
        "state": state,
        "metadata_root": str(root),
        "read_group": config.read_group,
        "dir_mode": oct(config.dir_mode),
        "credential_mode": oct(config.credential_mode),
        "actions": actions,
        "failures": failures,
    }


def inspect_readability(*, metadata_root: Path, read_group: str) -> dict[str, Any]:
    """Report the actual group/mode facts of the metadata root without mutating it."""
    root = metadata_root.absolute()
    entries: list[dict[str, Any]] = []
    try:
        group_entry = grp.getgrnam(read_group)
        gid = group_entry.gr_gid
    except KeyError as exc:
        raise ReadabilityError("READ_GROUP_UNKNOWN") from exc
    targets: list[Path] = [root, root / "records", root / "CONSUMER.json"]
    records_dir = root / "records"
    if records_dir.is_dir():
        targets.extend(
            sorted(
                entry
                for entry in records_dir.iterdir()
                if entry.is_file() and not entry.name.startswith(".pending-")
            )
        )
    for path in targets:
        if not path.exists():
            entries.append({"path": str(path), "exists": False})
            continue
        stat = path.stat()
        entries.append(
            {
                "path": str(path),
                "exists": True,
                "gid": stat.st_gid,
                "mode": oct(stat.st_mode & 0o7777),
                "group_matches": stat.st_gid == gid,
            }
        )
    return {"schema": RESULT_SCHEMA, "state": "INSPECTED", "entries": entries}
