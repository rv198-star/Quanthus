"""P11 container-side adapter for the Astock TDX daily package.

Runs inside the pinned Astock service image through the governed launcher.
Astock owns the TDX request, transport and binary parsing; this adapter only
serializes Astock's validated records and observational evidence into the
single JSON contract the P11 market-temperature producer consumes. It never
reparses vendor bytes, never repairs collection, and never claims a time
other than the package's actual acquisition instant.

Modes:
  acquire  download the official package once for the authorized date and
           write the package zip plus the consumer input document;
  parse    offline-only mode for candidate validation: read synthetic or
           previously acquired package bytes and emit the same document.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import astock.tdx as tdx
from astock.contracts import RawObservation, Status

RECORDS_SCHEMA = "quanthus.sentiment.astock-tdx-package-records.v1"
ADAPTER_REVISION = "p11-tdx-astock-adapter.v1"


def _atomic_write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _serialize_records(records: tuple) -> list[dict[str, Any]]:
    rows = []
    for row in records:
        rows.append(
            {
                "market": row.market,
                "code": row.code,
                "name": row.name,
                "prev_close": format(row.prev_close, "f"),
                "close": format(row.close_native, "f"),
                "volume": row.volume_native,
                "amount": format(row.amount_native, "f"),
                "price_state": row.price_state,
                "price_basis": row.price_basis,
                "volume_unit": row.volume_unit,
                "amount_unit": row.amount_unit,
            }
        )
    return rows


def build_document(result, market_date: str) -> dict[str, Any]:
    observation = result.observation
    return {
        "schema": RECORDS_SCHEMA,
        "adapter_revision": ADAPTER_REVISION,
        "provider": "tdx",
        "capability": "tdx.daily.package",
        "parser": "astock.tdx",
        "market_date": market_date,
        "received_at": observation.acquired_at.isoformat(),
        "endpoint": observation.request.url,
        "http_status": observation.http_status,
        "status": result.status.value,
        "reason": result.reason,
        "raw_sha256": observation.body_sha256,
        "raw_bytes": len(observation.body),
        "record_count": len(result.records),
        "priced_count": sum(row.price_state == "PRICED" for row in result.records),
        "records": _serialize_records(result.records),
    }


def acquire_document(market_date: str) -> tuple[dict[str, Any], bytes]:
    result = tdx.acquire(market_date)
    document = build_document(result, market_date)
    return document, result.observation.body


def parse_document(body: bytes, market_date: str) -> dict[str, Any]:
    observation = RawObservation(
        request=tdx.request(market_date),
        acquired_at=datetime.now(timezone.utc),
        body=body,
        http_status=200,
        complete=True,
        error=None,
        attempts=1,
        retry_history=(),
    )
    result = tdx.parse(observation, market_date)
    return build_document(result, market_date)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    acquire = modes.add_parser("acquire", help="download the official package once and emit consumer input")
    acquire.add_argument("--market-date", required=True)
    acquire.add_argument("--out", type=Path, required=True)
    parse_mode = modes.add_parser("parse", help="offline parse of existing package bytes")
    parse_mode.add_argument("--market-date", required=True)
    parse_mode.add_argument("--package", type=Path, required=True)
    parse_mode.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "acquire":
            document, body = acquire_document(args.market_date)
        else:
            body = args.package.read_bytes()
            document = parse_document(body, args.market_date)
    except Exception as exc:  # noqa: BLE001 - bounded CLI failure
        print(f"TDX_ADAPTER_FAILED: {exc}", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    if args.command == "acquire" and document["status"] == Status.SUCCESS.value:
        _atomic_write(args.out / "tdx-package.zip", body)
    document_text = (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    _atomic_write(args.out / "astock-package-records.json", document_text)
    summary = {
        "schema": "quanthus.sentiment.astock-tdx-adapter-receipt.v1",
        "market_date": document["market_date"],
        "status": document["status"],
        "reason": document["reason"],
        "received_at": document["received_at"],
        "raw_sha256": document["raw_sha256"],
        "raw_bytes": document["raw_bytes"],
        "records_sha256": hashlib.sha256(document_text).hexdigest(),
        "record_count": document["record_count"],
        "priced_count": document["priced_count"],
        "out": str(args.out),
    }
    _atomic_write(
        args.out / "ADAPTER-RECEIPT.json",
        (json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(),
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0 if document["status"] == Status.SUCCESS.value else 1


if __name__ == "__main__":
    raise SystemExit(main())
