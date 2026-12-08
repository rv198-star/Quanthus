"""Build P11's bounded market-temperature input from one verified TDX daily package.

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
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

SCHEMA = "quanthus.sentiment.market-temperature-facts.v1"
CONTRACT_SCHEMA = "quanthus.sentiment.market-temperature-minimum.v1"
TDX_EVIDENCE_SCHEMA = "tdx-presence-evidence.v1"
_CODE = re.compile(r"[0-9]{6}")
BJT = timezone(timedelta(hours=8))

# Reader-facing sanity bounds. They sit far above any historically observed
# A-share value so a genuine package is never rejected, while digits-only
# garbage injected into a digest-valid snapshot degrades the market card.
_MAX_TURNOVER_CNY = Decimal("1e14")
_MAX_INDEX_CLOSE = Decimal("1e9")
_MAX_INDEX_RATIO_ABS = Decimal("0.5")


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
            # part of the market-facts contract, so validate them only for
            # priced rows.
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


def parse_tdx_archive(package_path: Path, market_date: str) -> list[DailyBar]:
    """Parse one TDX daily archive into rows or raise a bounded error."""

    compact_date = market_date.replace("-", "")
    try:
        with zipfile.ZipFile(package_path) as archive:
            rows = []
            for market in ("sh", "sz", "bj"):
                rows.extend(_parse_tdx_market(archive, market, compact_date))
    except (OSError, zipfile.BadZipFile, EOFError, KeyError, struct.error) as exc:
        raise MarketFactsError("INVALID_TDX_PACKAGE") from exc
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
    rows = parse_tdx_archive(package_path, market_date)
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
) -> dict[str, Any]:
    stocks = [row for row in source.bars if row.market in {"sh", "sz"} and _is_stock(row, contract)]
    minimum = int(contract.get("completeness", {}).get("tdx_min_stock_rows", 1))
    if len(stocks) < minimum:
        raise MarketFactsError("STOCK_ROW_COUNT_BELOW_CONTRACT")
    priced = [row for row in stocks if row.close > 0 and row.previous_close not in (None, Decimal(0))]
    advancing = sum(row.close > row.previous_close for row in priced)
    declining = sum(row.close < row.previous_close for row in priced)
    unchanged = sum(row.close == row.previous_close for row in priced)
    amount = sum((row.amount for row in stocks), Decimal(0))
    volume = sum(row.volume for row in stocks)

    index_rows = source.bars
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
        "source_priority": list(contract.get("source_priority", ())),
        "provenance": source.provenance,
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
    tdx_receipt: Path | None,
) -> SourceFacts:
    if list(contract.get("source_priority", ())) != ["tdx-daily-package"]:
        raise MarketFactsError("TDX_ONLY_SOURCE_CONTRACT_REQUIRED")
    if tdx_receipt is None:
        raise MarketFactsError("NO_VERIFIED_MARKET_PACKAGE:tdx-receipt-not-configured")
    try:
        return load_tdx_daily_package(tdx_receipt, market_date)
    except (MarketFactsError, OSError, KeyError, TypeError, ValueError) as exc:
        raise MarketFactsError("NO_VERIFIED_MARKET_PACKAGE:" + str(exc)) from exc


def parse_instant(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise MarketFactsError(f"INVALID_INSTANT:{field}") from exc
    if parsed.tzinfo is None:
        raise MarketFactsError(f"TIMEZONE_REQUIRED:{field}")
    return parsed


def display_instant(value: str) -> str:
    """Return a reader-facing Beijing timestamp with explicit timezone."""

    return parse_instant(value, "display_instant").astimezone(BJT).strftime("%Y-%m-%d %H:%M 北京时间")


def enforce_seal_cutoff(source: SourceFacts, seal_at: str) -> None:
    seal = parse_instant(seal_at, "seal_at")
    if not source.received_at:
        raise MarketFactsError("TDX_RECEIVED_AT_MISSING")
    received = parse_instant(source.received_at, "received_at")
    if received > seal:
        raise MarketFactsError("TDX_PACKAGE_RECEIVED_AFTER_SEAL")


def sha256_bytes(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _strict_decimal(value: Any, field: str) -> Decimal:
    """Parse a schema-declared numeric string, rejecting bools and numbers."""

    if isinstance(value, bool) or not isinstance(value, str) or not value:
        raise MarketFactsError(f"MARKET_FACTS_FIELD_TYPE_INVALID:{field}")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise MarketFactsError(f"MARKET_FACTS_FIELD_TYPE_INVALID:{field}") from exc
    if not result.is_finite():
        raise MarketFactsError(f"MARKET_FACTS_VALUE_NONFINITE:{field}")
    return result


def _strict_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MarketFactsError(f"MARKET_FACTS_FIELD_TYPE_INVALID:{field}")
    return value


def validate_facts_snapshot(
    facts: Mapping[str, Any],
    *,
    seal_at: str,
    expected_market_date: str | None = None,
    expected_sha256: str | None = None,
    actual_sha256: str | None = None,
) -> None:
    """Validate one generated market-facts snapshot for a sealed consumer.

    Every displayed or aggregated field is type- and range-checked here so a
    digest-valid but semantically corrupt member degrades the market card
    instead of reaching the render path. JSON booleans, in-range-but-wrong
    magnitude values and breadth that does not reconcile with the declared
    priced universe are all rejected.
    """

    if not isinstance(facts, Mapping):
        raise MarketFactsError("MARKET_FACTS_JSON_OBJECT_REQUIRED")
    if facts.get("schema") != SCHEMA:
        raise MarketFactsError("MARKET_FACTS_SCHEMA_MISMATCH")
    if facts.get("source_used") != "tdx-daily-package":
        raise MarketFactsError("MARKET_FACTS_NOT_TDX_SINGLE_SOURCE")
    market_date = facts.get("market_date")
    if not isinstance(market_date, str) or not market_date:
        raise MarketFactsError("MARKET_FACTS_MARKET_DATE_MISSING")
    try:
        date.fromisoformat(market_date)
    except ValueError as exc:
        raise MarketFactsError("MARKET_FACTS_MARKET_DATE_INVALID") from exc
    if expected_market_date is not None and market_date != expected_market_date:
        raise MarketFactsError("MARKET_FACTS_MARKET_DATE_MISMATCH")
    knowledge = facts.get("knowledge_cutoff")
    if not isinstance(knowledge, str) or not knowledge:
        raise MarketFactsError("MARKET_FACTS_KNOWLEDGE_CUTOFF_MISSING")
    if parse_instant(knowledge, "knowledge_cutoff") > parse_instant(seal_at, "seal_at"):
        raise MarketFactsError("MARKET_FACTS_KNOWLEDGE_AFTER_SEAL")

    breadth = facts.get("breadth")
    if not isinstance(breadth, Mapping):
        raise MarketFactsError("MARKET_FACTS_BREADTH_TYPE_INVALID")
    counts = {}
    for key in ("advancing", "declining", "unchanged"):
        counts[key] = _strict_int(breadth.get(key), f"breadth.{key}")
        if not 0 <= counts[key] <= 1_000_000:
            raise MarketFactsError("MARKET_FACTS_BREADTH_INVALID")

    universe = facts.get("stock_universe")
    if not isinstance(universe, Mapping):
        raise MarketFactsError("MARKET_FACTS_STOCK_UNIVERSE_TYPE_INVALID")
    rows = _strict_int(universe.get("rows"), "stock_universe.rows")
    priced_rows = _strict_int(universe.get("priced_rows"), "stock_universe.priced_rows")
    if rows < 0 or priced_rows < 0 or priced_rows > rows:
        raise MarketFactsError("MARKET_FACTS_STOCK_UNIVERSE_INVALID")
    if counts["advancing"] + counts["declining"] + counts["unchanged"] != priced_rows:
        raise MarketFactsError("MARKET_FACTS_BREADTH_INVALID")

    turnover = facts.get("turnover")
    if not isinstance(turnover, Mapping):
        raise MarketFactsError("MARKET_FACTS_TURNOVER_TYPE_INVALID")
    amount = _strict_decimal(turnover.get("amount_cny"), "turnover.amount_cny")
    if amount < 0 or amount >= _MAX_TURNOVER_CNY:
        raise MarketFactsError("MARKET_FACTS_TURNOVER_INVALID")

    indexes = facts.get("broad_indexes")
    if not isinstance(indexes, list):
        raise MarketFactsError("MARKET_FACTS_BROAD_INDEX_TYPE_INVALID")
    if len(indexes) < 4:
        raise MarketFactsError("MARKET_FACTS_BROAD_INDEX_COUNT_BELOW_CONTRACT")
    for index, row in enumerate(indexes):
        if not isinstance(row, Mapping):
            raise MarketFactsError(f"MARKET_FACTS_BROAD_INDEX_ROW_TYPE_INVALID:{index}")
        close = _strict_decimal(row.get("close"), f"broad_indexes[{index}].close")
        if close <= 0 or close >= _MAX_INDEX_CLOSE:
            raise MarketFactsError("MARKET_FACTS_BROAD_INDEX_INVALID")
        ratio_value = row.get("change_ratio")
        if ratio_value is not None:
            ratio = _strict_decimal(ratio_value, f"broad_indexes[{index}].change_ratio")
            if abs(ratio) > _MAX_INDEX_RATIO_ABS:
                raise MarketFactsError("MARKET_FACTS_BROAD_INDEX_INVALID")

    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
            raise MarketFactsError("MARKET_FACTS_MEMBER_DIGEST_INVALID")
        if actual_sha256 is None:
            raise MarketFactsError("MARKET_FACTS_ACTUAL_DIGEST_REQUIRED")
        if actual_sha256 != expected_sha256:
            raise MarketFactsError("MARKET_FACTS_MEMBER_DIGEST_MISMATCH")


def build_facts(
    *,
    contract_path: Path,
    market_date: str,
    tdx_receipt: Path | None,
    seal_at: str,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    contract = load_contract(contract_path)
    date.fromisoformat(market_date)
    source = select_source(contract, market_date, tdx_receipt=tdx_receipt)
    enforce_seal_cutoff(source, seal_at)
    facts = compute_facts(
        source,
        contract,
        generated_at=(generated_at or datetime.now(timezone.utc)).isoformat(),
    )
    return facts


def produce_sealed_market_member(
    *,
    sealed_dir: Path,
    market_date: str,
    seal_at: str,
    contract_path: Path,
    receipt_root: Path | None = None,
) -> Path | None:
    """Write MARKET-FACTS.json into the sealed folder before digest binding.

    Returns the written path when a same-session, in-time, contract-complete TDX
    package exists; any missing, wrong-day, late, corrupt or below-coverage input
    returns None so the sealer simply omits the member. Nothing is collected,
    repaired or backfilled here; the receipt directory is read-only input.
    """

    if contract_path is None or not contract_path.is_file():
        return None
    root = receipt_root
    if root is None:
        try:
            root_text = load_contract(contract_path).get("tdx_receipt_root")
        except (MarketFactsError, OSError):
            return None
        root = Path(root_text) if isinstance(root_text, str) and root_text else None
    if root is None:
        return None
    receipt_dir = root / market_date.replace("-", "")
    try:
        facts = build_facts(
            contract_path=contract_path,
            market_date=market_date,
            tdx_receipt=receipt_dir,
            seal_at=seal_at,
        )
    except (MarketFactsError, OSError, KeyError, TypeError, ValueError):
        return None
    target = sealed_dir / "MARKET-FACTS.json"
    data = (json.dumps(facts, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    with tempfile.NamedTemporaryFile(prefix=".market-facts.", dir=sealed_dir, delete=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        staging = Path(stream.name)
    os.replace(staging, target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--market-date", required=True)
    parser.add_argument("--tdx-receipt", type=Path)
    parser.add_argument("--seal-at", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    facts = build_facts(
        contract_path=args.contract,
        market_date=args.market_date,
        tdx_receipt=args.tdx_receipt,
        seal_at=args.seal_at,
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
