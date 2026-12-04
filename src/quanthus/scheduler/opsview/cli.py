"""Command line entry for the read-only scheduler ops view.

Commands:

- build: assemble a projection from the registry plus capture bundles
- validate: check registry and captures without writing a projection
- serve: expose the projection through the read-only HTTP interface

None of these commands contact a node, modify timers/cron/CURRENT, start
tasks, or write outside the explicitly requested output path.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from quanthus.scheduler.opsview.assemble import assemble_projection
from quanthus.scheduler.opsview.capture import (
    CaptureValidationError,
    load_capture_bundle,
    parse_timestamp,
)
from quanthus.scheduler.opsview.registry import (
    RegistryValidationError,
    load_registry,
)
from quanthus.scheduler.opsview.server import make_server

UTC = dt.timezone.utc


def _load_envelopes(bundle_dirs: Sequence[Path]) -> list[dict[str, Any]]:
    envelopes: list[dict[str, Any]] = []
    for directory in bundle_dirs:
        envelopes.extend(load_capture_bundle(directory))
    return envelopes


def cmd_build(args: argparse.Namespace) -> int:
    registry = load_registry(Path(args.registry))
    envelopes = _load_envelopes([Path(item) for item in args.captures])
    now = None
    if args.now:
        now = parse_timestamp(args.now, "--now")
    projection = assemble_projection(
        registry,
        envelopes,
        now=now,
        projection_mode=args.mode,
        projection_label=args.label,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(projection, ensure_ascii=False, sort_keys=True, indent=2)
    output.write_text(payload + "\n", encoding="utf-8")
    print(
        "projection written: "
        + str(output)
        + " tasks="
        + str(len(projection["tasks"]))
        + " obligations="
        + str(len(projection["obligations"]))
        + " conflicts="
        + str(len(projection["conflicts"]))
        + " worst_freshness="
        + projection["freshness"]["worst"],
    )
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    registry = load_registry(Path(args.registry))
    envelopes = _load_envelopes([Path(item) for item in args.captures])
    fact_count = sum(len(envelope["facts"]) for envelope in envelopes)
    print(
        "validation ok: registry tasks="
        + str(len(registry["tasks"]))
        + " captures="
        + str(len(envelopes))
        + " facts="
        + str(fact_count),
    )
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    web_dir = Path(args.web_dir) if args.web_dir else None
    server = make_server(
        Path(args.projection),
        web_dir,
        args.host,
        args.port,
    )
    print(
        "read-only ops view listening on http://"
        + args.host
        + ":"
        + str(args.port)
        + " (GET only; stop with Ctrl-C)",
        file=sys.stderr,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quanthus-scheduler-opsview",
        description="Read-only global operations view for Quanthus scheduling.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="assemble a projection document")
    build.add_argument("--registry", required=True, help="path to the versioned task registry JSON")
    build.add_argument(
        "--captures",
        required=True,
        nargs="+",
        help="capture bundle directories containing *.capture.json files",
    )
    build.add_argument("--output", required=True, help="projection output path")
    build.add_argument(
        "--now",
        default=None,
        help="reference time override (ISO-8601) for reproducible builds",
    )
    build.add_argument(
        "--mode",
        default="capture",
        choices=["capture", "fixture"],
        help="how the inputs were produced; fixture output must be labelled as such",
    )
    build.add_argument("--label", default=None, help="free-form projection label")
    build.set_defaults(func=cmd_build)

    validate = sub.add_parser("validate", help="validate registry and captures")
    validate.add_argument("--registry", required=True)
    validate.add_argument("--captures", required=True, nargs="+")
    validate.set_defaults(func=cmd_validate)

    serve = sub.add_parser("serve", help="serve the read-only HTTP interface")
    serve.add_argument("--projection", required=True, help="projection JSON path")
    serve.add_argument(
        "--web-dir", default=None, help="static web directory (index.html, opsview.js)"
    )
    serve.add_argument("--host", default="127.0.0.1", help="bind host (loopback only for v1)")
    serve.add_argument("--port", type=int, default=8770, help="bind port")
    serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve" and args.host not in {"127.0.0.1", "localhost", "::1"}:
        print("v1 refuses non-loopback binds; this is a local operator tool", file=sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except (CaptureValidationError, RegistryValidationError) as exc:
        print("validation failed: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
