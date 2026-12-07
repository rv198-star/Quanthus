import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest

from quanthus.sentiment import market_temperature_facts as facts


def write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def contract_file(tmp_path: Path, *, minimum=1) -> Path:
    path = tmp_path / "contract.json"
    write_json(path, {
        "schema": facts.CONTRACT_SCHEMA,
        "contract_version": "test.v1",
        "market_scope": "sse-szse-a-share",
        "source_priority": ["tdx-daily-package"],
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "market": "sh", "code": "000001"},
            {"id": "szse_component", "name": "深证成指", "market": "sz", "code": "399001"},
        ],
        "stock_code_prefixes": {"sh": ["600"], "sz": ["000"]},
        "excluded_markets": ["bj"],
        "required_index_count": 2,
        "completeness": {"tdx_min_stock_rows": minimum},
    })
    return path


def cod_record(code: bytes, sequence: int, name: str) -> bytes:
    record = bytearray(150)
    record[:6] = code
    struct.pack_into("<H", record, 32, sequence)
    encoded = name.encode("gbk")
    record[40:40 + len(encoded)] = encoded
    return bytes(record)


def raw_name_cod_record(code: bytes, sequence: int, raw_name: bytes) -> bytes:
    record = bytearray(150)
    record[:6] = code
    struct.pack_into("<H", record, 32, sequence)
    record[40:40 + len(raw_name)] = raw_name
    return bytes(record)


def md1_block(previous: float, close: float, volume: int, amount: float) -> bytes:
    block = bytearray(512)
    struct.pack_into("<d", block, 4, previous)
    struct.pack_into("<d", block, 12, close)
    struct.pack_into("<d", block, 20, close)
    struct.pack_into("<d", block, 28, close)
    struct.pack_into("<d", block, 36, close)
    struct.pack_into("<Q", block, 56, volume)
    struct.pack_into("<d", block, 72, amount)
    return bytes(block)


def tdx_fixture(
    root: Path,
    market_date="2026-12-07",
    *,
    received_at="2026-12-07T14:24:03+00:00",
    tamper=False,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    ymd = market_date.replace("-", "")[2:]
    rows = [
        ("sh", b"600000", 0, "浦发银行", 10.0, 11.0, 20, 200.0),
        ("sh", b"000001", 1, "上证指数", 100.0, 101.0, 10, 100.0),
        ("sz", b"000001", 0, "平安银行", 20.0, 19.0, 30, 300.0),
        ("sz", b"399001", 1, "深证成指", 200.0, 202.0, 10, 100.0),
    ]
    with zipfile.ZipFile(root / "tdx-package.zip", "w") as archive:
        for market in ("sh", "sz", "bj"):
            selected = [row for row in rows if row[0] == market]
            cod = b"".join(cod_record(code, seq, name) for _, code, seq, name, *_ in selected)
            md1 = b"".join(md1_block(prev, close, volume, amount) for _, _, _, _, prev, close, volume, amount in selected)
            if market == "sh":
                cod += raw_name_cod_record(b"600001", 2, b"\xc9")
                md1 += md1_block(0.0, 0.0, 0, 0.0)
            archive.writestr(f"{market}{ymd}.cod", cod)
            archive.writestr(f"{market}{ymd}.md1", md1)
    raw = (root / "tdx-package.zip").read_bytes()
    write_json(root / "evidence.json", {
        "schema": facts.TDX_EVIDENCE_SCHEMA,
        "provider": "tdx",
        "market_date": market_date,
        "received_at": received_at,
        "endpoint": "https://example.test/package.zip",
        "http_status": 200,
        "status": "SUCCESS",
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "raw_bytes": len(raw),
        "record_count": 5,
        "priced_count": 4,
        "entries": {},
    })
    if tamper:
        with zipfile.ZipFile(root / "tdx-package.zip", "a") as archive:
            archive.writestr("tamper.txt", "tamper")
    return root


def build(contract, tdx, **kwargs):
    return facts.build_facts(
        contract_path=contract,
        market_date="2026-12-07",
        tdx_receipt=tdx,
        generated_at=facts.datetime(2026, 12, 8, 1, 0, tzinfo=facts.timezone.utc),
        **kwargs,
    )


def test_tdx_package_computes_breadth_turnover_and_indexes(tmp_path):
    contract = contract_file(tmp_path)
    tdx = tdx_fixture(tmp_path / "tdx")
    out = build(contract, tdx)
    assert out["source_used"] == "tdx-daily-package"
    assert "index_source_used" not in out
    assert out["breadth"]["advancing"] == 1
    assert out["breadth"]["declining"] == 1
    assert out["breadth"]["unchanged"] == 0
    assert out["turnover"]["amount_cny"] == "500.0"
    assert len(out["broad_indexes"]) == 2
    assert out["broad_indexes"][0]["change_ratio"] == "0.01"


def test_digest_or_member_tamper_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    tdx = tdx_fixture(tmp_path / "tdx", tamper=True)
    with pytest.raises(facts.MarketFactsError, match="NO_VERIFIED_MARKET_PACKAGE"):
        build(contract, tdx)


def test_wrong_market_date_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    tdx = tdx_fixture(tmp_path / "tdx", market_date="2026-12-04")
    with pytest.raises(facts.MarketFactsError, match="TDX_MARKET_DATE_MISMATCH"):
        build(contract, tdx)


def test_late_or_missing_receipt_clock_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    tdx = tdx_fixture(tmp_path / "tdx", received_at="2026-12-08T09:30:00+08:00")
    with pytest.raises(facts.MarketFactsError, match="RECEIVED_AFTER_SEAL"):
        build(contract, tdx, seal_at="2026-12-08T09:29:00+08:00")
    tdx_missing = tdx_fixture(tmp_path / "tdx-missing", received_at="")
    with pytest.raises(facts.MarketFactsError, match="RECEIVED_AT_MISSING"):
        build(contract, tdx_missing, seal_at="2026-12-08T09:29:00+08:00")


def test_coverage_floor_and_no_package_fail_closed(tmp_path):
    contract = contract_file(tmp_path, minimum=99)
    tdx = tdx_fixture(tmp_path / "tdx")
    with pytest.raises(facts.MarketFactsError, match="STOCK_ROW_COUNT_BELOW_CONTRACT"):
        build(contract, tdx)
    with pytest.raises(facts.MarketFactsError, match="tdx-receipt-not-configured"):
        build(contract, None)


def test_second_source_path_is_not_reachable(tmp_path):
    contract = contract_file(tmp_path)
    write_json(contract, {
        **json.loads(contract.read_text()),
        "source_priority": ["daily-ready-1d", "tdx-daily-package"],
    })
    tdx = tdx_fixture(tmp_path / "tdx")
    with pytest.raises(facts.MarketFactsError, match="TDX_ONLY_SOURCE_CONTRACT_REQUIRED"):
        build(contract, tdx)
