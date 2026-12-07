"""Build P11's bounded market-temperature input from existing daily packages.

The adapter is read-only. It never refreshes market data, repairs a collection
job, or treats a partial work directory as publishable input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

SCHEMA = "quanthus.sentiment.market-temperature-facts.v1"
CONTRACT_SCHEMA = "quanthus.sentiment.market-temperature-minimum.v1"
TDX_EVIDENCE_SCHEMA = "tdx-presence-evidence.v1"
DAILY_PACKAGE_SCHEMA = "astock-daily-package-v1"
_CODE = re.compile(r"[0-9]{6}")


class MarketFactsError(ValueError):
    """Input fails the bounded market-facts contract."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise MarketFactsError(f"UNREADABLE_JSON:{path}") from exc
    if not isinstance(value, dict):
        raise MarketFactsError(f"JSON_OBJECT_REQUIRED:{path}")
    return value


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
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


def load_contract(path: Path) -> dict[str, Any]:
    contract = read_json(path)
    if contract.get("schema") != CONTRACT_SCHEMA:
        raise MarketFactsError("MARKET_FACTS_CONTRACT_SCHEMA_MISMATCH")
    indexes = contract.get("broad_indexes")
    prefixes = contract.get("stock_code_prefixes")
    if not isinstance(indexes, list) or not 1 <= len(indexes) <= 5:
        raise MarketFactsError("MARKET_FACTS_INDEX_SCOPE_INVALID")
    if set(prefixes or {}) != {"sh", "sz"}:
        raise MarketFactsError("MARKET_FACTS_STOCK_SCOPE_INVALID")
    return contract


def _decimal(value: Any, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 - exact input validation
        raise MarketFactsError(f"INVALID_DECIMAL:{field}") from exc
    if not result.is_finite():
        raise MarketFactsError(f"NONFINITE_DECIMAL:{field}")
    return result


@dataclass(frozen=True)
class DailyBar:
    market: str
    code: str
    close: Decimal
    previous_close: Decimal | None
    volume: int
    amount: Decimal
    price_state: str


@dataclass(frozen=True)
class SourceFacts:
    source_kind: str
    market_date: str
    received_at: str
    bars: tuple[DailyBar, ...]
    provenance: dict[str, Any]


def _split_security(value: str) -> tuple[str, str]:
    parts = value.strip().lower().split(".", 1)
    if len(parts) != 2 or parts[0] not in {"sh", "sz"} or not _CODE.fullmatch(parts[1]):
        raise MarketFactsError(f"INVALID_SECURITY_ID:{value!r}")
    return parts[0], parts[1]


def load_daily_ready_package(root: Path, market_date: str) -> SourceFacts:
    """Read one immutable READY BaoStock daily package, using only 1d rows."""

    package = root / "package"
    ready_path = package / "READY"
    manifest_path = package / "manifest.json"
    summary_path = package / "collection-summary.json"
    for path in (ready_path, manifest_path, summary_path):
        if not path.is_file():
            raise MarketFactsError(f"DAILY_PACKAGE_MEMBER_MISSING:{path.name}")
    manifest = read_json(manifest_path)
    summary = read_json(summary_path)
    if manifest.get("schema") != DAILY_PACKAGE_SCHEMA:
        raise MarketFactsError("DAILY_PACKAGE_SCHEMA_MISMATCH")
    if manifest.get("market_date") != market_date or summary.get("market_date") != market_date:
        raise MarketFactsError("DAILY_PACKAGE_MARKET_DATE_MISMATCH")
    if ready_path.read_text().strip() != sha256(manifest_path):
        raise MarketFactsError("DAILY_PACKAGE_READY_DIGEST_MISMATCH")
    summary_sha256 = sha256(summary_path)
    declared_summary_sha256 = manifest.get("collection_summary_sha256")
    if declared_summary_sha256 is not None and declared_summary_sha256 != summary_sha256:
        raise MarketFactsError("DAILY_PACKAGE_SUMMARY_DIGEST_MISMATCH")
    if summary.get("status") != "SUCCESS" or summary.get("failed") != 0:
        raise MarketFactsError("DAILY_PACKAGE_NOT_COMPLETE")

    members = manifest.get("members")
    if not isinstance(members, dict) or not members:
        raise MarketFactsError("DAILY_PACKAGE_MEMBERS_MISSING")
    rows: dict[str, DailyBar] = {}
    total_1d = 0
    for member, meta in sorted(members.items()):
        path = root / member
        if not isinstance(meta, dict) or not path.is_file():
            raise MarketFactsError(f"DAILY_PACKAGE_MEMBER_MISSING:{member}")
        if meta.get("sha256") != sha256(path):
            raise MarketFactsError(f"DAILY_PACKAGE_MEMBER_DIGEST_MISMATCH:{member}")
        payload = read_json(path)
        if payload.get("schema") != "baostock-batch-output.v1":
            raise MarketFactsError(f"DAILY_BATCH_SCHEMA_MISMATCH:{member}")
        for item in payload.get("results", []):
            if not isinstance(item, dict) or item.get("status") != "SUCCESS":
                continue
            request = item.get("request") or {}
            if request.get("frequency") != "1d":
                continue
            records = item.get("records")
            if not isinstance(records, list) or len(records) != 1:
                raise MarketFactsError("DAILY_1D_RECORD_COUNT_INVALID")
            record = records[0]
            if record.get("date") != market_date:
                raise MarketFactsError("DAILY_1D_MARKET_DATE_MISMATCH")
            market, code = _split_security(str(record.get("code") or request.get("code") or ""))
            security_id = f"{market}.{code}"
            if security_id in rows:
                raise MarketFactsError(f"DAILY_DUPLICATE_1D_ROW:{security_id}")
            close = _decimal(record.get("close"), "close")
            pct_change = record.get("pctChg")
            previous_close = None
            if pct_change not in (None, ""):
                ratio = _decimal(pct_change, "pctChg") / Decimal(100)
                if ratio != Decimal(-1):
                    previous_close = close / (Decimal(1) + ratio)
            rows[security_id] = DailyBar(
                market=market,
                code=code,
                close=close,
                previous_close=previous_close,
                volume=int(_decimal(record.get("volume", 0), "volume")),
                amount=_decimal(record.get("amount", 0), "amount"),
                price_state="PRICED" if close > 0 else "ZERO",
            )
            total_1d += 1
    if not rows or total_1d != len(rows):
        raise MarketFactsError("DAILY_1D_ROWS_INCOMPLETE")
    return SourceFacts(
        source_kind="daily-ready-1d",
        market_date=market_date,
        received_at=str(summary.get("finished_at") or ""),
        bars=tuple(rows.values()),
        provenance={
            "package_root": str(root),
            "manifest_sha256": sha256(manifest_path),
            "collection_summary_sha256": summary_sha256,
            "collection_summary_sha256_declared": declared_summary_sha256,
            "run_id": manifest.get("run_id"),
            "image": manifest.get("image"),
            "source_revision": manifest.get("source_revision"),
            "member_count": len(members),
            "status": summary.get("status"),
        },
    )


def _decode_gbk(value: bytes, market: str, code: str) -> str | None:
    try:
        return value.split(b"\x00", 1)[0].decode("gbk").strip() or None
    except UnicodeDecodeError as exc:
        raise MarketFactsError(f"INVALID_TDX_NAME:{market}.{code}") from exc


def _parse_tdx_market(archive: zipfile.ZipFile, market: str, compact_date: str) -> list[DailyBar]:
    cod_name = f"{market}{compact_date[2:]}.cod"
    md1_name = f"{market}{compact_date[2:]}.md1"
    names = set(archive.namelist())
    if market == "bj" and cod_name not in names and md1_name not in names:
        return []
    if cod_name not in names or md1_name not in names:
        raise MarketFactsError(f"MISSING_TDX_MARKET:{market}")
    cod, md1 = archive.read(cod_name), archive.read(md1_name)
    if len(cod) % 150 or len(md1) % 512:
        raise MarketFactsError(f"MISALIGNED_TDX_BLOCK:{market}")
    code_count, block_count = len(cod) // 150, len(md1) // 512
    if code_count != block_count:
        raise MarketFactsError(f"TDX_BLOCK_COUNT_MISMATCH:{market}")
    rows: list[DailyBar] = []
    seen_codes: set[str] = set()
    seen_sequences: set[int] = set()
    for offset in range(0, len(cod), 150):
        record = cod[offset : offset + 150]
        code = record[:6].rstrip(b"\x00 ").decode("ascii", "replace")
        if not _CODE.fullmatch(code):
            raise MarketFactsError(f"INVALID_TDX_CODE:{market}.{code!r}")
        sequence = struct.unpack("<H", record[32:34])[0]
        if code in seen_codes or sequence in seen_sequences or sequence >= block_count:
            raise MarketFactsError(f"DUPLICATE_OR_OOB_TDX_BLOCK:{market}.{code}")
        seen_codes.add(code)
        seen_sequences.add(sequence)
        block = md1[sequence * 512 : (sequence + 1) * 512]
        if len(block) != 512:
            raise MarketFactsError(f"OOB_TDX_BLOCK:{market}.{code}")
        previous_close, opening, high, low, close, amount = (
            struct.unpack("<d", block[4:12])[0],
            struct.unpack("<d", block[12:20])[0],
            struct.unpack("<d", block[20:28])[0],
            struct.unpack("<d", block[28:36])[0],
            struct.unpack("<d", block[36:44])[0],
            struct.unpack("<d", block[72:80])[0],
        )
        if not all(math.isfinite(value) for value in (previous_close, opening, high, low, close, amount)):
            raise MarketFactsError(f"NONFINITE_TDX_VALUE:{market}.{code}")
        if min(previous_close, opening, high, low, close, amount) < 0:
            raise MarketFactsError(f"NEGATIVE_TDX_VALUE:{market}.{code}")
        volume = struct.unpack("<Q", block[56:64])[0]
        if close > 0:
            # Zero/suspended vendor rows may truncate the final GBK byte in
            # their display-name field. Names are diagnostic only and are not
            # part of the market-facts contract, so match astock.tdx's
            # boundary and validate them only for priced rows.
            _decode_gbk(record[40:72], market, code)
        rows.append(
            DailyBar(
                market=market,
                code=code,
                close=Decimal(str(round(close, 4))),
                previous_close=Decimal(str(round(previous_close, 4))),
                volume=volume,
                amount=Decimal(str(round(amount, 2))),
                price_state="PRICED" if close > 0 else "ZERO",
            )
        )
    return rows


def load_tdx_daily_package(receipt_dir: Path, market_date: str) -> SourceFacts:
    evidence_path = receipt_dir / "evidence.json"
    package_path = receipt_dir / "tdx-package.zip"
    evidence = read_json(evidence_path)
    if evidence.get("schema") != TDX_EVIDENCE_SCHEMA:
        raise MarketFactsError("TDX_EVIDENCE_SCHEMA_MISMATCH")
    if evidence.get("provider") != "tdx" or evidence.get("status") != "SUCCESS":
        raise MarketFactsError("TDX_EVIDENCE_NOT_SUCCESS")
    if evidence.get("market_date") != market_date:
        raise MarketFactsError("TDX_MARKET_DATE_MISMATCH")
    if not package_path.is_file():
        raise MarketFactsError("TDX_PACKAGE_MISSING")
    body = package_path.read_bytes()
    if len(body) != evidence.get("raw_bytes") or hashlib.sha256(body).hexdigest() != evidence.get("raw_sha256"):
        raise MarketFactsError("TDX_PACKAGE_DIGEST_MISMATCH")
    compact_date = market_date.replace("-", "")
    try:
        with zipfile.ZipFile(package_path) as archive:
            rows = []
            for market in ("sh", "sz", "bj"):
                rows.extend(_parse_tdx_market(archive, market, compact_date))
    except (OSError, zipfile.BadZipFile, EOFError, KeyError, struct.error) as exc:
        raise MarketFactsError("INVALID_TDX_PACKAGE") from exc
    if len(rows) != evidence.get("record_count"):
        raise MarketFactsError("TDX_RECORD_COUNT_MISMATCH")
    priced = sum(row.price_state == "PRICED" for row in rows)
    if priced != evidence.get("priced_count"):
        raise MarketFactsError("TDX_PRICED_COUNT_MISMATCH")
    return SourceFacts(
        source_kind="tdx-daily-package",
        market_date=market_date,
        received_at=str(evidence.get("received_at") or ""),
        bars=tuple(rows),
        provenance={
            "receipt_dir": str(receipt_dir),
            "endpoint": evidence.get("endpoint"),
            "http_status": evidence.get("http_status"),
            "raw_sha256": evidence.get("raw_sha256"),
            "raw_bytes": evidence.get("raw_bytes"),
            "record_count": evidence.get("record_count"),
            "priced_count": evidence.get("priced_count"),
        },
    )


def _is_stock(row: DailyBar, contract: Mapping[str, Any]) -> bool:
    prefixes = contract["stock_code_prefixes"].get(row.market, ())
    return any(row.code.startswith(prefix) for prefix in prefixes)


def _ratio(close: Decimal, previous_close: Decimal | None) -> str | None:
    if previous_close in (None, Decimal(0)):
        return None
    return format((close / previous_close) - Decimal(1), "f")


def compute_facts(
    source: SourceFacts,
    contract: Mapping[str, Any],
    *,
    generated_at: str,
    index_source: SourceFacts | None = None,
) -> dict[str, Any]:
    stocks = [row for row in source.bars if row.market in {"sh", "sz"} and _is_stock(row, contract)]
    minimum_key = "daily_min_1d_rows" if source.source_kind == "daily-ready-1d" else "tdx_min_stock_rows"
    minimum = int(contract.get("completeness", {}).get(minimum_key, 1))
    if len(stocks) < minimum:
        raise MarketFactsError("STOCK_ROW_COUNT_BELOW_CONTRACT")
    priced = [row for row in stocks if row.close > 0 and row.previous_close not in (None, Decimal(0))]
    advancing = sum(row.close > row.previous_close for row in priced)
    declining = sum(row.close < row.previous_close for row in priced)
    unchanged = sum(row.close == row.previous_close for row in priced)
    amount = sum((row.amount for row in stocks), Decimal(0))
    volume = sum(row.volume for row in stocks)

    index_rows = (index_source or source).bars
    by_identity = {(row.market, row.code): row for row in index_rows}
    indexes = []
    missing_indexes = []
    for spec in contract["broad_indexes"]:
        row = by_identity.get((spec["market"], spec["code"]))
        if row is None or row.close <= 0 or row.previous_close in (None, Decimal(0)):
            missing_indexes.append(spec["id"])
            continue
        indexes.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "security_id": f"{row.market}.{row.code}",
                "close": format(row.close, "f"),
                "previous_close": format(row.previous_close, "f"),
                "change_ratio": _ratio(row.close, row.previous_close),
                "amount_cny": format(row.amount, "f"),
                "volume_shares": row.volume,
                "price_basis": "UNADJUSTED",
            }
        )
    required = int(contract.get("required_index_count", len(contract["broad_indexes"])))
    if len(indexes) < required:
        raise MarketFactsError("BROAD_INDEX_COUNT_BELOW_CONTRACT:" + ",".join(missing_indexes))

    return {
        "schema": SCHEMA,
        "contract_schema": CONTRACT_SCHEMA,
        "contract_version": contract.get("contract_version"),
        "market_date": source.market_date,
        "knowledge_cutoff": source.received_at,
        "generated_at": generated_at,
        "source_used": source.source_kind,
        "index_source_used": (index_source or source).source_kind,
        "source_priority": list(contract.get("source_priority", ())),
        "provenance": source.provenance,
        "index_provenance": (index_source or source).provenance,
        "market_scope": contract.get("market_scope"),
        "stock_universe": {
            "rows": len(stocks),
            "priced_rows": len(priced),
            "excluded_markets": list(contract.get("excluded_markets", ())),
            "code_prefixes": contract.get("stock_code_prefixes"),
        },
        "breadth": {
            "advancing": advancing,
            "declining": declining,
            "unchanged": unchanged,
            "basis": "close versus previous_close for priced in-scope stock rows",
        },
        "turnover": {
            "amount_cny": format(amount, "f"),
            "volume_shares": volume,
            "unit": "CNY and shares as supplied by the source package",
        },
        "broad_indexes": indexes,
        "missing_items": [],
    }


def select_source(
    contract: Mapping[str, Any],
    market_date: str,
    *,
    daily_package: Path | None,
    tdx_receipt: Path | None,
) -> tuple[SourceFacts, list[dict[str, str]]]:
    loaders = {
        "daily-ready-1d": (daily_package, load_daily_ready_package),
        "tdx-daily-package": (tdx_receipt, load_tdx_daily_package),
    }
    failures = []
    for kind in contract.get("source_priority", ()):
        path, loader = loaders.get(kind, (None, None))
        if loader is None:
            failures.append({"source": kind, "error": "UNKNOWN_SOURCE_KIND"})
            continue
        if path is None:
            failures.append({"source": kind, "error": "SOURCE_PATH_NOT_CONFIGURED"})
            continue
        try:
            return loader(path, market_date), failures
        except (MarketFactsError, OSError, KeyError, TypeError, ValueError) as exc:
            failures.append({"source": kind, "error": str(exc)})
    raise MarketFactsError("NO_VERIFIED_MARKET_PACKAGE:" + json.dumps(failures, ensure_ascii=False, sort_keys=True))


def build_facts(
    *,
    contract_path: Path,
    market_date: str,
    daily_package: Path | None,
    tdx_receipt: Path | None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    contract = load_contract(contract_path)
    date.fromisoformat(market_date)
    source, failures = select_source(
        contract, market_date, daily_package=daily_package, tdx_receipt=tdx_receipt
    )
    index_source = None
    try:
        facts = compute_facts(
            source,
            contract,
            generated_at=(generated_at or datetime.now(timezone.utc)).isoformat(),
        )
    except MarketFactsError as exc:
        if not str(exc).startswith("BROAD_INDEX_COUNT_BELOW_CONTRACT"):
            raise
        # BaoStock Daily deliberately contains equities only. The bounded
        # contract may still use Daily for breadth/amount while a verified
        # same-date TDX package supplies the at-most-five broad indexes.
        if source.source_kind != "daily-ready-1d" or tdx_receipt is None:
            raise
        index_source = load_tdx_daily_package(tdx_receipt, market_date)
        facts = compute_facts(
            source,
            contract,
            generated_at=(generated_at or datetime.now(timezone.utc)).isoformat(),
            index_source=index_source,
        )
        facts["index_source_fallback"] = str(exc)
    if failures:
        facts["source_fallbacks"] = failures
    return facts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--market-date", required=True)
    parser.add_argument("--daily-package", type=Path)
    parser.add_argument("--tdx-receipt", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    facts = build_facts(
        contract_path=args.contract,
        market_date=args.market_date,
        daily_package=args.daily_package,
        tdx_receipt=args.tdx_receipt,
    )
    atomic_json(args.output, facts)
    print(json.dumps({
        "status": "SUCCESS",
        "market_date": facts["market_date"],
        "source_used": facts["source_used"],
        "advancing": facts["breadth"]["advancing"],
        "declining": facts["breadth"]["declining"],
        "amount_cny": facts["turnover"]["amount_cny"],
        "indexes": len(facts["broad_indexes"]),
        "output": str(args.output),
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
