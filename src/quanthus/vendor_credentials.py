"""Load selected provider credentials at the deployment boundary."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from collections import Counter
from pathlib import Path

VENDOR_KEYS = Path("/srv/quanthus/config/secrets/vendor-keys.json")
_PROVIDER = re.compile(r"[a-z][a-z0-9_]*")
_ENV = re.compile(r"[A-Z_][A-Z0-9_]*")


def _read_providers(path: Path) -> dict:
    uid = os.geteuid()
    parent = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        directory = os.fstat(parent)
        if directory.st_uid != uid or stat.S_IMODE(directory.st_mode) != 0o700:
            raise ValueError("VENDOR_KEYS_DIRECTORY_MODE_OR_OWNER")
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("VENDOR_KEYS_MODE_OR_OWNER")
            document = json.load(stream)
    finally:
        os.close(parent)
    if (not isinstance(document, dict) or document.get("schema") != "quanthus-secrets/v1"
            or not isinstance(document.get("providers"), dict)):
        raise ValueError("VENDOR_KEYS_SCHEMA")
    return document["providers"]


def selected_environment(
    path: Path, requested: tuple[str, ...],
) -> tuple[dict[str, str], set[str], dict[str, str]]:
    if len(set(requested)) != len(requested) or any(not _PROVIDER.fullmatch(p) for p in requested):
        raise ValueError("INVALID_PROVIDER_SELECTION")
    providers = _read_providers(path)
    all_names = Counter(
        entry["env_var"] for entry in providers.values()
        if isinstance(entry, dict) and isinstance(entry.get("env_var"), str)
        and _ENV.fullmatch(entry["env_var"])
    )
    environment, status = {}, {}
    for provider in requested:
        entry = providers.get(provider)
        if provider not in providers:
            status[provider] = "UNREGISTERED"
            continue
        if not isinstance(entry, dict):
            raise ValueError("INVALID_PROVIDER_ENTRY")
        name, key = entry.get("env_var"), entry.get("key")
        criticality = entry.get("criticality")
        if criticality is None:
            # Existing node materializations predate the criticality field.
            # Treat those providers as optional until their secret record is
            # refreshed, while keeping new entries schema-strict.
            criticality = "optional"
        if (not isinstance(name, str) or all_names[name] != 1
                or criticality not in ("required", "optional")):
            raise ValueError("INVALID_PROVIDER_ENV_OR_CRITICALITY")
        if key is None or key == "":
            status[provider] = "MISSING_REQUIRED" if criticality == "required" else "MISSING_OPTIONAL"
        elif not isinstance(key, str) or any(c in key for c in "\r\n\0") or key != key.strip():
            raise ValueError("INVALID_PROVIDER_KEY_FORMAT")
        else:
            status[provider] = "AVAILABLE"
            environment[name] = key
    return environment, set(all_names), status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True, action="append", help="provider ID; repeat as needed")
    parser.add_argument("--docker-env-stdin", action="store_true",
                        help="pipe env assignments to docker run --env-file /dev/stdin")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a child command is required")
    try:
        injected, vendor_names, status = selected_environment(VENDOR_KEYS, tuple(args.provider))
    except (OSError, ValueError):
        # Exception messages from JSON and I/O are not a credential log surface.
        print("vendor_credentials=LOAD_ERROR", file=sys.stderr)
        return 2
    print("vendor_credentials=" + json.dumps(status, sort_keys=True), file=sys.stderr, flush=True)
    if not {"UNREGISTERED", "MISSING_REQUIRED"}.isdisjoint(status.values()):
        return 2
    child_env = {k: v for k, v in os.environ.items() if k not in vendor_names}
    if args.docker_env_stdin:
        if not any(pair == ("--env-file", "/dev/stdin") for pair in zip(command, command[1:])):
            parser.error("--docker-env-stdin requires --env-file /dev/stdin")
        data = "".join(f"{name}={value}\n" for name, value in injected.items()).encode()
        return subprocess.run(command, input=data, env=child_env, check=False).returncode
    os.execvpe(command[0], command, child_env | injected)


if __name__ == "__main__":
    raise SystemExit(main())
