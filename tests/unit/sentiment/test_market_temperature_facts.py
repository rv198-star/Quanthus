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


def contract_file(tmp_path: Path) -> Path:
    path = tmp_path / "contract.json"
    write_json(path, {
        "schema": facts.CONTRACT_SCHEMA,
        "contract_version": "test.v1",
        "market_scope": "sse-szse-a-share",
        "source_priority": ["daily-ready-1d", "tdx-daily-package"],
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "market": "sh", "code": "000001"},
            {"id": "szse_component", "name": "深证成指", "market": "sz", "code": "399001"},
        ],
        "stock_code_prefixes": {"sh": ["600"], "sz": ["000"]},
        "excluded_markets": ["bj"],
        "required_index_count": 2,
        "completeness": {"daily_min_1d_rows": 1, "tdx_min_stock_rows": 1},
    })
    return path


def daily_fixture(root: Path, market_date="2026-12-04") -> Path:
    row = {
        "amount": "200.00", "close": "11.0000", "code": "sh.600000",
        "date": market_date, "pctChg": "10.0000", "volume": "20",
    }
    minute = {
        "amount": "999.00", "close": "11.0000", "code": "sh.600000",
        "date": market_date, "volume": "99",
    }
    payload = {
        "schema": "baostock-batch-output.v1",
        "results": [
            {"status": "SUCCESS", "request": {"frequency": "1d", "code": "sh.600000"}, "records": [row]},
            {"status": "SUCCESS", "request": {"frequency": "5m", "code": "sh.600000"}, "records": [minute]},
        ],
    }
    member = root / "batch-000" / "stdout.json"
    write_json(member, payload)
    summary = {
        "status": "SUCCESS", "failed": 0, "market_date": market_date,
        "finished_at": "2026-12-05T01:27:30+08:00",
    }
    package = root / "package"
    write_json(package / "collection-summary.json", summary)
    manifest = {
        "schema": facts.DAILY_PACKAGE_SCHEMA,
        "market_date": market_date,
        "run_id": "test",
        "collection_summary_sha256": hashlib.sha256((package / "collection-summary.json").read_bytes()).hexdigest(),
        "members": {"batch-000/stdout.json": {"sha256": hashlib.sha256(member.read_bytes()).hexdigest(), "bytes": member.stat().st_size}},
    }
    write_json(package / "manifest.json", manifest)
    (package / "READY").write_text(hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest() + "\n")
    return root


def test_daily_ready_uses_only_1d_and_hashes(tmp_path):
    root = daily_fixture(tmp_path / "daily")
    source = facts.load_daily_ready_package(root, "2026-12-04")
    assert len(source.bars) == 1
    row = source.bars[0]
    assert row.amount == facts.Decimal("200.00")
    assert row.previous_close == facts.Decimal("10.0000")
    assert source.received_at == "2026-12-05T01:27:30+08:00"


def test_daily_ready_rejects_member_tamper(tmp_path):
    root = daily_fixture(tmp_path / "daily")
    member = root / "batch-000" / "stdout.json"
    member.write_text(member.read_text() + " ")
    with pytest.raises(facts.MarketFactsError, match="MEMBER_DIGEST"):
        facts.load_daily_ready_package(root, "2026-12-04")


def test_daily_ready_rejects_declared_summary_tamper(tmp_path):
    root = daily_fixture(tmp_path / "daily")
    summary = root / "package" / "collection-summary.json"
    summary.write_text(summary.read_text() + " ")
    with pytest.raises(facts.MarketFactsError, match="SUMMARY_DIGEST"):
        facts.load_daily_ready_package(root, "2026-12-04")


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


def tdx_fixture(root: Path, market_date="2026-12-07") -> Path:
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
        "received_at": "2026-12-07T14:24:03+00:00",
        "endpoint": "https://example.test/package.zip",
        "http_status": 200,
        "status": "SUCCESS",
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "raw_bytes": len(raw),
        "record_count": 5,
        "priced_count": 4,
        "entries": {},
    })
    return root


def test_tdx_package_computes_breadth_turnover_and_indexes(tmp_path):
    contract = contract_file(tmp_path)
    tdx = tdx_fixture(tmp_path / "tdx")
    out = facts.build_facts(
        contract_path=contract,
        market_date="2026-12-07",
        daily_package=None,
        tdx_receipt=tdx,
        generated_at=facts.datetime(2026, 12, 8, 1, 0, tzinfo=facts.timezone.utc),
    )
    assert out["source_used"] == "tdx-daily-package"
    assert out["breadth"]["advancing"] == 1
    assert out["breadth"]["declining"] == 1
    assert out["breadth"]["unchanged"] == 0
    assert out["turnover"]["amount_cny"] == "500.0"
    assert len(out["broad_indexes"]) == 2
    assert out["broad_indexes"][0]["change_ratio"] == "0.01"


def test_no_verified_package_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    with pytest.raises(facts.MarketFactsError, match="NO_VERIFIED_MARKET_PACKAGE"):
        facts.build_facts(
            contract_path=contract,
            market_date="2026-12-07",
            daily_package=None,
            tdx_receipt=None,
        )


def test_daily_breadth_can_use_same_date_tdx_indexes(tmp_path):
    contract = contract_file(tmp_path)
    daily = daily_fixture(tmp_path / "daily", market_date="2026-12-07")
    tdx = tdx_fixture(tmp_path / "tdx", market_date="2026-12-07")
    out = facts.build_facts(
        contract_path=contract,
        market_date="2026-12-07",
        daily_package=daily,
        tdx_receipt=tdx,
    )
    assert out["source_used"] == "daily-ready-1d"
    assert out["index_source_used"] == "tdx-daily-package"
    assert out["index_source_fallback"].startswith("BROAD_INDEX_COUNT_BELOW_CONTRACT")
    assert len(out["broad_indexes"]) == 2
