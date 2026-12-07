import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest

from quanthus.sentiment import market_temperature_facts as facts
from quanthus.sentiment.market_temperature_binding import MEMBER_NAME, load_bound_market_facts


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
    kwargs.setdefault("seal_at", "2026-12-08T09:29:00+08:00")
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


def snapshot_fixture() -> dict:
    return {
        "schema": facts.SCHEMA,
        "market_date": "2026-12-07",
        "knowledge_cutoff": "2026-12-07T14:24:03+00:00",
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "security_id": "sh.000001", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "security_id": "sz.399001", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "security_id": "sh.000300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "security_id": "sz.399006", "close": "2301.0727", "change_ratio": "-0.022521"},
            {"id": "star_50", "name": "科创50", "security_id": "sh.000688", "close": "1328.3672", "change_ratio": "-0.024037"},
        ],
    }


def friday_snapshot() -> dict:
    """Synthetic Friday package used only to prove session-calendar binding."""

    snapshot = snapshot_fixture()
    snapshot["market_date"] = "2026-12-04"
    snapshot["knowledge_cutoff"] = "2026-12-04T14:24:03+00:00"
    return snapshot


def write_bound_case(
    root: Path,
    snapshot: dict | None,
    *,
    previous="2026-12-07",
    result_date="2026-12-08",
    seal="2026-12-08T09:29:58+08:00",
    cutoff="2026-12-08T09:30:00+08:00",
):
    sealed = root / "sealed"
    members = {}
    if snapshot is not None:
        data = (json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        sealed.mkdir(parents=True, exist_ok=True)
        (sealed / MEMBER_NAME).write_bytes(data)
        members[MEMBER_NAME] = hashlib.sha256(data).hexdigest()
    receipt = {
        "result_date": result_date,
        "previous_session": previous,
        "sealed_at": seal,
        "cutoff": cutoff,
        "members": members,
    }
    session = {"previous_session": previous, "result_date": result_date}
    return sealed, receipt, session


def test_bound_snapshot_ready_and_beijing_display(tmp_path):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot_fixture())
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "READY"
    assert bound.facts is not None
    assert facts.display_instant(bound.facts["knowledge_cutoff"]) == "2026-12-07 22:24 北京时间"


def test_weekend_uses_session_previous_not_result_minus_one(tmp_path):
    # A Monday-morning seal must bind the Friday session: the Friday package is
    # accepted even though result_date minus one day would be Sunday.
    sealed, receipt, session = write_bound_case(
        tmp_path,
        friday_snapshot(),
        previous="2026-12-04",
        result_date="2026-12-07",
        seal="2026-12-07T09:29:58+08:00",
        cutoff="2026-12-07T09:30:00+08:00",
    )
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "READY"
    assert bound.market_date == "2026-12-04"


def test_stale_package_with_ontime_arrival_hits_date_mismatch(tmp_path):
    # A Friday package sealed into a Tuesday run was received before the
    # effective cutoff, so the rejection must be the date mismatch alone.
    sealed, receipt, session = write_bound_case(
        tmp_path,
        friday_snapshot(),
        previous="2026-12-07",
        result_date="2026-12-08",
        seal="2026-12-08T09:29:58+08:00",
        cutoff="2026-12-08T09:30:00+08:00",
    )
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "MARKET_FACTS_MARKET_DATE_MISMATCH"


def test_late_seal_never_widens_knowledge(tmp_path):
    # The package arrived after the planned 09:30 cutoff but before the actual
    # late seal at 10:05; the effective cutoff stays at the planned time.
    snap = snapshot_fixture()
    snap["knowledge_cutoff"] = "2026-12-08T09:45:00+08:00"
    sealed, receipt, session = write_bound_case(
        tmp_path,
        snap,
        seal="2026-12-08T10:05:00+08:00",
        cutoff="2026-12-08T09:30:00+08:00",
    )
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "MARKET_FACTS_KNOWLEDGE_AFTER_SEAL"
    assert bound.effective_cutoff == "2026-12-08T09:30:00+08:00"


def test_missing_or_unbound_session_degrades_without_raise(tmp_path):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot_fixture())
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=None)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "PREVIOUS_SESSION_MISSING"

    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session={"result_date": "2026-12-08"})
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "PREVIOUS_SESSION_MISSING"

    mismatch = dict(receipt, previous_session="2026-12-03")
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=mismatch, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "PREVIOUS_SESSION_MISMATCH"


def test_missing_planned_cutoff_degrades_without_raise(tmp_path):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot_fixture())
    del receipt["cutoff"]
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "PLANNED_CUTOFF_MISSING"


def test_digest_mismatch_missing_and_bad_json_degrade_without_raise(tmp_path):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot_fixture())
    receipt["members"][MEMBER_NAME] = "0" * 64
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "MARKET_FACTS_MEMBER_DIGEST_MISMATCH"

    sealed2, receipt2, session2 = write_bound_case(tmp_path / "missing", None)
    receipt2["members"][MEMBER_NAME] = "a" * 64
    bound2 = load_bound_market_facts(sealed_dir=sealed2, sealed_receipt=receipt2, session=session2)
    assert bound2.status == "UNAVAILABLE"
    assert bound2.reason == "MARKET_FACTS_FILE_MISSING"

    sealed3, receipt3, session3 = write_bound_case(tmp_path / "badjson", snapshot_fixture())
    (sealed3 / MEMBER_NAME).write_text("{")
    actual = "x" * 64
    receipt3["members"][MEMBER_NAME] = actual
    bound3 = load_bound_market_facts(sealed_dir=sealed3, sealed_receipt=receipt3, session=session3)
    assert bound3.status == "UNAVAILABLE"
    assert bound3.reason


def test_late_snapshot_degrades_in_same_call(tmp_path):
    snap = snapshot_fixture()
    snap["knowledge_cutoff"] = "2026-12-08T09:30:00+08:00"
    sealed, receipt, session = write_bound_case(tmp_path, snap)
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "MARKET_FACTS_KNOWLEDGE_AFTER_SEAL"



def test_produce_sealed_market_member_writes_member(tmp_path):
    contract = contract_file(tmp_path)
    root = tmp_path / "receipts"
    tdx_fixture(root / "20261207")
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:30:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is not None
    assert written.name == "MARKET-FACTS.json"
    payload = json.loads(written.read_bytes())
    assert payload["market_date"] == "2026-12-07"


def test_produce_sealed_market_member_omits_member_on_unqualified_input(tmp_path):
    contract = contract_file(tmp_path)
    root = tmp_path / "receipts"
    tdx_fixture(root / "20261207", market_date="2026-12-04")
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:30:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is None
    assert not (sealed / "MARKET-FACTS.json").exists()
    tdx_fixture(root / "20261207", received_at="2026-12-08T09:31:00+08:00")
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:30:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is None


def test_validate_rejects_type_corrupt_fields(tmp_path):
    base = snapshot_fixture()
    seal = "2026-12-08T09:29:58+08:00"
    # breadth values must be real ints
    corrupt = json.loads(json.dumps(base))
    corrupt["breadth"]["advancing"] = "1534"
    with pytest.raises(facts.MarketFactsError, match="BREADTH_INVALID"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    # turnover amount must parse as a non-negative number
    corrupt = json.loads(json.dumps(base))
    corrupt["turnover"]["amount_cny"] = "not-a-number"
    with pytest.raises(facts.MarketFactsError, match="TURNOVER_INVALID"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    corrupt = json.loads(json.dumps(base))
    corrupt["turnover"]["amount_cny"] = 1573883654225.70
    with pytest.raises(facts.MarketFactsError, match="TURNOVER"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    # index close must be a positive parseable number and change_ratio parseable
    corrupt = json.loads(json.dumps(base))
    corrupt["broad_indexes"][0]["close"] = "abc"
    with pytest.raises(facts.MarketFactsError, match="BROAD_INDEX_INVALID"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    corrupt = json.loads(json.dumps(base))
    corrupt["broad_indexes"][0]["change_ratio"] = None
    with pytest.raises(facts.MarketFactsError, match="BROAD_INDEX_INVALID"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    corrupt = json.loads(json.dumps(base))
    corrupt["broad_indexes"][0]["name"] = ""
    with pytest.raises(facts.MarketFactsError, match="BROAD_INDEX_INVALID"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    corrupt = json.loads(json.dumps(base))
    corrupt["broad_indexes"] = "not-a-list"
    with pytest.raises(facts.MarketFactsError, match="BROAD_INDEX"):
        facts.validate_facts_snapshot(corrupt, seal_at=seal, expected_market_date="2026-12-07")
    # the intact fixture still passes
    facts.validate_facts_snapshot(base, seal_at=seal, expected_market_date="2026-12-07")


def test_type_corrupt_member_degrades_in_binding_without_raise(tmp_path):
    snap = json.loads(json.dumps(snapshot_fixture()))
    snap["breadth"]["advancing"] = "1534"
    sealed, receipt, session = write_bound_case(tmp_path, snap)
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert "BREADTH_INVALID" in bound.reason
