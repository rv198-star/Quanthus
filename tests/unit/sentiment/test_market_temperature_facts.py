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
    data = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode()
    path.write_bytes(data)
    return data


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
            {"id": "csi_300", "name": "沪深300", "market": "sh", "code": "000300"},
            {"id": "chinext", "name": "创业板指", "market": "sz", "code": "399006"},
            {"id": "star_50", "name": "科创50", "market": "sh", "code": "000688"},
        ],
        "stock_code_prefixes": {"sh": ["600"], "sz": ["000"]},
        "excluded_markets": ["bj"],
        "required_index_count": 5,
        "completeness": {"tdx_min_stock_rows": minimum},
    })
    return path


FIXTURE_ROWS = [
    # market, code, name, prev_close, close, volume, amount, price_state
    ("sh", "600000", "浦发银行", "10.0", "11.0", 20, "200.0", "PRICED"),
    ("sh", "000001", "上证指数", "100.0", "101.0", 10, "100.0", "PRICED"),
    ("sz", "000001", "平安银行", "20.0", "19.0", 30, "300.0", "PRICED"),
    ("sz", "399001", "深证成指", "200.0", "202.0", 10, "100.0", "PRICED"),
    ("sh", "000300", "沪深300", "300.0", "303.0", 10, "100.0", "PRICED"),
    ("sz", "399006", "创业板指", "400.0", "396.0", 10, "100.0", "PRICED"),
    ("sh", "000688", "科创50", "500.0", "505.0", 10, "100.0", "PRICED"),
    ("sh", "600001", "停牌样本", "5.0", "0.0", 0, "0.0", "ZERO"),
]


def synthetic_records_document(
    market_date="2026-12-07",
    *,
    received_at="2026-12-07T14:24:03+00:00",
    package_body: bytes,
    rows=None,
) -> dict:
    rows = FIXTURE_ROWS if rows is None else rows
    records = [
        {
            "market": market,
            "code": code,
            "name": name,
            "prev_close": prev,
            "close": close,
            "volume": volume,
            "amount": amount,
            "price_state": state,
            "price_basis": "UNADJUSTED",
            "volume_unit": "SHARES",
            "amount_unit": "CNY",
        }
        for market, code, name, prev, close, volume, amount, state in rows
    ]
    return {
        "schema": facts.RECORDS_SCHEMA,
        "adapter_revision": "test-adapter.v1",
        "provider": "tdx",
        "capability": "tdx.daily.package",
        "parser": "astock.tdx",
        "market_date": market_date,
        "received_at": received_at,
        "endpoint": "https://example.test/package.zip",
        "http_status": 200,
        "status": "SUCCESS",
        "reason": "",
        "raw_sha256": hashlib.sha256(package_body).hexdigest(),
        "raw_bytes": len(package_body),
        "record_count": len(records),
        "priced_count": sum(1 for r in records if r["price_state"] == "PRICED"),
        "records": records,
    }


def synthetic_package_body() -> bytes:
    """Opaque synthetic bytes standing in for retained package data.

    P11 never parses these bytes; they exist so the digest binding between
    the records document and the retained package can be exercised.
    """
    return b"P11-SYNTHETIC-TDX-PACKAGE-BYTES"


def astock_fixture(
    root: Path,
    market_date="2026-12-07",
    *,
    received_at="2026-12-07T14:24:03+00:00",
    tamper=False,
    rows=None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    body = synthetic_package_body()
    (root / facts.PACKAGE_NAME).write_bytes(body)
    document = synthetic_records_document(market_date, received_at=received_at, package_body=body, rows=rows)
    document_bytes = write_json(root / facts.RECORDS_NAME, document)
    write_json(root / facts.ADAPTER_RECEIPT_NAME, {
        "schema": facts.ADAPTER_RECEIPT_SCHEMA,
        "market_date": document["market_date"],
        "status": document["status"],
        "received_at": document["received_at"],
        "raw_sha256": document["raw_sha256"],
        "raw_bytes": document["raw_bytes"],
        "records_sha256": hashlib.sha256(document_bytes).hexdigest(),
        "record_count": document["record_count"],
        "priced_count": document["priced_count"],
    })
    if tamper:
        (root / facts.PACKAGE_NAME).write_bytes(body + b"tamper")
    return root


def build(contract, receipt, **kwargs):
    kwargs.setdefault("seal_at", "2026-12-08T09:29:00+08:00")
    return facts.build_facts(
        contract_path=contract,
        market_date="2026-12-07",
        tdx_receipt=receipt,
        generated_at=facts.datetime(2026, 12, 8, 1, 0, tzinfo=facts.timezone.utc),
        **kwargs,
    )


def test_astock_records_compute_breadth_turnover_and_indexes(tmp_path):
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx")
    out = build(contract, receipt)
    assert out["source_used"] == "tdx-daily-package"
    assert out["breadth"]["advancing"] == 1
    assert out["breadth"]["declining"] == 1
    assert out["breadth"]["unchanged"] == 0
    assert out["turnover"]["amount_cny"] == "500.0"
    # 600000 + 000001 + the zero-priced suspended fixture row
    assert out["stock_universe"]["rows"] == 3
    assert out["stock_universe"]["priced_rows"] == 2
    assert len(out["broad_indexes"]) == 5
    assert out["broad_indexes"][0]["change_ratio"] == "0.01"
    assert out["provenance"]["parser"] == "astock.tdx"


def test_computed_snapshot_passes_consumer_validation(tmp_path):
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx")
    out = build(contract, receipt)
    facts.validate_facts_snapshot(
        out,
        seal_at="2026-12-08T09:29:00+08:00",
        expected_market_date="2026-12-07",
    )


def test_digest_or_member_tamper_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx", tamper=True)
    with pytest.raises(facts.MarketFactsError, match="NO_VERIFIED_MARKET_PACKAGE"):
        build(contract, receipt)


def test_adapter_receipt_missing_or_tampered_fails_closed(tmp_path):
    """Tampering records or received_at while keeping the package intact is caught."""

    contract = contract_file(tmp_path)

    missing = astock_fixture(tmp_path / "missing")
    (missing / facts.ADAPTER_RECEIPT_NAME).unlink()
    with pytest.raises(facts.MarketFactsError, match="ADAPTER_RECEIPT_MISSING"):
        build(contract, missing)

    tampered_records = astock_fixture(tmp_path / "tampered-records")
    document_path = tampered_records / facts.RECORDS_NAME
    document = json.loads(document_path.read_text())
    document["records"][0]["close"] = "9999.0"
    write_json(document_path, document)
    with pytest.raises(facts.MarketFactsError, match="RECEIPT_MISMATCH"):
        build(contract, tampered_records)

    tampered_clock = astock_fixture(tmp_path / "tampered-clock")
    clock_path = tampered_clock / facts.RECORDS_NAME
    clock_document = json.loads(clock_path.read_text())
    clock_document["received_at"] = "2026-12-07T01:00:00+00:00"
    write_json(clock_path, clock_document)
    with pytest.raises(facts.MarketFactsError, match="RECEIPT_MISMATCH"):
        build(contract, tampered_clock)


def test_wrong_market_date_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx", market_date="2026-12-04")
    with pytest.raises(facts.MarketFactsError, match="TDX_MARKET_DATE_MISMATCH"):
        build(contract, receipt)


def test_late_or_missing_receipt_clock_fails_closed(tmp_path):
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx", received_at="2026-12-08T09:30:00+08:00")
    with pytest.raises(facts.MarketFactsError, match="RECEIVED_AFTER_SEAL"):
        build(contract, receipt, seal_at="2026-12-08T09:29:00+08:00")
    receipt_missing = astock_fixture(tmp_path / "tdx-missing", received_at="")
    with pytest.raises(facts.MarketFactsError, match="RECEIVED_AT_MISSING"):
        build(contract, receipt_missing, seal_at="2026-12-08T09:29:00+08:00")


def test_coverage_floor_and_no_package_fail_closed(tmp_path):
    contract = contract_file(tmp_path, minimum=99)
    receipt = astock_fixture(tmp_path / "tdx")
    with pytest.raises(facts.MarketFactsError, match="STOCK_ROW_COUNT_BELOW_CONTRACT"):
        build(contract, receipt)
    with pytest.raises(facts.MarketFactsError, match="tdx-receipt-not-configured"):
        build(contract, None)


def test_record_rows_are_type_checked(tmp_path):
    corrupt_rows = [list(row) for row in FIXTURE_ROWS]
    corrupt_rows[0][3] = True  # prev_close as a JSON boolean
    contract = contract_file(tmp_path)
    receipt = astock_fixture(tmp_path / "tdx", rows=[tuple(row) for row in corrupt_rows])
    with pytest.raises(facts.MarketFactsError, match="NO_VERIFIED_MARKET_PACKAGE"):
        build(contract, receipt)


def test_second_source_path_is_not_reachable(tmp_path):
    contract = contract_file(tmp_path)
    write_json(contract, {
        **json.loads(contract.read_text()),
        "source_priority": ["daily-ready-1d", "tdx-daily-package"],
    })
    receipt = astock_fixture(tmp_path / "tdx")
    with pytest.raises(facts.MarketFactsError, match="TDX_ONLY_SOURCE_CONTRACT_REQUIRED"):
        build(contract, receipt)


def snapshot_fixture() -> dict:
    return {
        "schema": facts.SCHEMA,
        "market_date": "2026-12-07",
        "knowledge_cutoff": "2026-12-07T14:24:03+00:00",
        "source_used": "tdx-daily-package",
        "stock_universe": {"rows": 5225, "priced_rows": 5222},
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
    decision=None,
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
        "decision_cutoff": decision if decision is not None else result_date + "T09:25:00+08:00",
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
    assert bound.effective_cutoff == "2026-12-08T09:25:00+08:00"


def test_decision_cutoff_0925_is_enforced_before_the_seal(tmp_path):
    """An arrival at 09:26 Beijing crosses the formal decision cutoff.

    Even when the seal itself is on time at 09:29 and the planned cutoff is
    09:30, the 09:25 decision gate rejects the snapshot; the market card
    alone degrades and the reason names the effective decision cutoff.
    """
    snap = snapshot_fixture()
    snap["knowledge_cutoff"] = "2026-12-08T01:26:00+00:00"  # 09:26 Beijing
    sealed, receipt, session = write_bound_case(
        tmp_path,
        snap,
        seal="2026-12-08T09:29:58+08:00",
        cutoff="2026-12-08T09:30:00+08:00",
    )
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "MARKET_FACTS_KNOWLEDGE_AFTER_SEAL"
    assert bound.effective_cutoff == "2026-12-08T09:25:00+08:00"


def test_decision_cutoff_missing_or_invalid_never_falls_back_to_seal(tmp_path):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot_fixture())
    del receipt["decision_cutoff"]
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason == "DECISION_CUTOFF_MISSING"

    receipt["decision_cutoff"] = "not-a-date"
    bound = load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)
    assert bound.status == "UNAVAILABLE"
    assert bound.reason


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
    broken = b"{not-json"
    (sealed3 / MEMBER_NAME).write_bytes(broken)
    receipt3["members"][MEMBER_NAME] = hashlib.sha256(broken).hexdigest()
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


def _validated(tmp_path, snapshot):
    sealed, receipt, session = write_bound_case(tmp_path, snapshot)
    return load_bound_market_facts(sealed_dir=sealed, sealed_receipt=receipt, session=session)


def test_digest_valid_type_corrupt_snapshots_degrade_without_raise(tmp_path):
    """SHA-correct but semantically corrupt members degrade the market card.

    Covers the final-round audit counterexamples: structural type damage and
    values that would crash float() or str-formatting downstream.
    """
    mutations = {
        "breadth-array": lambda s: s.update({"breadth": [1, 2, 3]}),
        "turnover-number": lambda s: s.update({"turnover": 5}),
        "indexes-dict": lambda s: s.update({"broad_indexes": {}}),
        "bool-close": lambda s: s["broad_indexes"][0].update({"close": True}),
        "bool-ratio": lambda s: s["broad_indexes"][0].update({"change_ratio": False}),
        "bad-ratio": lambda s: s["broad_indexes"][0].update({"change_ratio": "bad"}),
        "nan-ratio": lambda s: s["broad_indexes"][0].update({"change_ratio": "NaN"}),
        "inf-amount": lambda s: s["turnover"].update({"amount_cny": "Infinity"}),
        "huge-amount": lambda s: s["turnover"].update({"amount_cny": "1e14"}),
        "negative-close": lambda s: s["broad_indexes"][0].update({"close": "-1"}),
        "huge-close": lambda s: s["broad_indexes"][0].update({"close": "1e9"}),
        "wide-ratio": lambda s: s["broad_indexes"][0].update({"change_ratio": "0.6"}),
    }
    for name, mutate in mutations.items():
        root = tmp_path / name
        root.mkdir()
        snap = snapshot_fixture()
        mutate(snap)
        bound = _validated(root, snap)
        assert bound.status == "UNAVAILABLE", name
        assert bound.reason, name


def test_digest_valid_breadth_must_reconcile_with_priced_rows(tmp_path):
    """Breadth counts must sum exactly to the declared priced universe."""
    cases = {
        "sum-mismatch": lambda s: s["breadth"].update({"advancing": 999999}),
        "negative-priced": lambda s: s["stock_universe"].update({"priced_rows": -1}),
        "priced-exceeds-rows": lambda s: s["stock_universe"].update({"priced_rows": 99999}),
        "negative-rows": lambda s: s["stock_universe"].update({"rows": -1}),
        "missing-universe": lambda s: s.pop("stock_universe"),
        "bool-breadth": lambda s: s["breadth"].update({"advancing": True}),
    }
    for name, mutate in cases.items():
        root = tmp_path / name
        root.mkdir()
        snap = snapshot_fixture()
        mutate(snap)
        bound = _validated(root, snap)
        assert bound.status == "UNAVAILABLE", name


def test_digest_valid_index_identity_set_is_exactly_five(tmp_path):
    """Dropping one index or duplicating an identity degrades the card."""

    cases = {
        "dropped-index": lambda s: s["broad_indexes"].pop(),
        "duplicate-security-id": lambda s: s["broad_indexes"][1].update({"security_id": "sh.000001"}),
        "null-ratio": lambda s: s["broad_indexes"][2].update({"change_ratio": None}),
        "missing-security-id": lambda s: s["broad_indexes"][3].pop("security_id"),
        "missing-name": lambda s: s["broad_indexes"][4].update({"name": ""}),
        "six-indexes": lambda s: s["broad_indexes"].append(dict(s["broad_indexes"][0], security_id="sh.000016", name="上证50")),
    }
    for name, mutate in cases.items():
        root = tmp_path / name
        root.mkdir()
        snap = snapshot_fixture()
        mutate(snap)
        bound = _validated(root, snap)
        assert bound.status == "UNAVAILABLE", name


def test_produce_sealed_market_member_writes_member(tmp_path):
    contract = contract_file(tmp_path)
    root = tmp_path / "receipts"
    astock_fixture(root / "20261207")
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
    assert payload["knowledge_cutoff"] == "2026-12-07T14:24:03+00:00"


def test_produce_sealed_market_member_omits_member_on_unqualified_input(tmp_path):
    contract = contract_file(tmp_path)
    root = tmp_path / "receipts"
    astock_fixture(root / "20261207", market_date="2026-12-04")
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
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-08",
        seal_at="2026-12-09T09:30:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is None
    astock_fixture(root / "20261207", received_at="2026-12-08T09:31:00+08:00")
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:30:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is None


def test_produce_sealed_market_member_missing_contract_is_inert(tmp_path):
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:30:00+08:00",
        contract_path=tmp_path / "absent-contract.json",
    )
    assert written is None
    assert not (sealed / "MARKET-FACTS.json").exists()


def test_produce_sealed_market_member_rejects_post_decision_arrival(tmp_path):
    """A package reaching CN02 at 09:26 Beijing must not enter the seal.

    The producer is called with the formal 09:25 decision cutoff, so an
    on-time 09:29 seal cannot be widened by a late same-morning arrival.
    """
    contract = contract_file(tmp_path)
    root = tmp_path / "receipts"
    astock_fixture(root / "20261207", received_at="2026-12-08T01:26:00+00:00")
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    written = facts.produce_sealed_market_member(
        sealed_dir=sealed,
        market_date="2026-12-07",
        seal_at="2026-12-08T09:25:00+08:00",
        contract_path=contract,
        receipt_root=root,
    )
    assert written is None
    assert not (sealed / "MARKET-FACTS.json").exists()


def test_load_contract_rejects_wrong_or_duplicated_index_identities(tmp_path):
    """The five broad indexes are frozen identities, not a configurable set."""
    contract = contract_file(tmp_path)
    payload = json.loads(contract.read_text())
    payload["broad_indexes"] = [payload["broad_indexes"][0]] * 5
    write_json(contract, payload)
    with pytest.raises(facts.MarketFactsError, match="MARKET_FACTS_INDEX_IDENTITY_MISMATCH"):
        facts.load_contract(contract)

    payload = json.loads(contract.read_text())
    payload["broad_indexes"] = [
        {"id": "sse_composite", "name": "上证指数", "market": "sh", "code": "000001"},
        {"id": "szse_component", "name": "深证成指", "market": "sz", "code": "399001"},
        {"id": "csi_300", "name": "沪深300", "market": "sh", "code": "000300"},
        {"id": "chinext", "name": "创业板指", "market": "sz", "code": "399006"},
        {"id": "wrong", "name": "错误证券", "market": "sh", "code": "600000"},
    ]
    write_json(contract, payload)
    with pytest.raises(facts.MarketFactsError, match="MARKET_FACTS_INDEX_IDENTITY_MISMATCH"):
        facts.load_contract(contract)


# --- synthetic TDX binary fixtures, used only to exercise the Astock parser
# --- through the container-side adapter during node validation. The P11
# --- consumer itself never reads these structures.


def cod_record(code: bytes, sequence: int, name: str) -> bytes:
    record = bytearray(150)
    record[:6] = code
    struct.pack_into("<H", record, 32, sequence)
    encoded = name.encode("gbk")
    record[40:40 + len(encoded)] = encoded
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


def build_synthetic_tdx_zip(path: Path, market_date="2026-12-07") -> Path:
    """Write one synthetic vendor-layout zip for offline Astock parser input.

    Rows are generated, not real market data. Enough priced rows are emitted
    to satisfy the parser's per-market floors without copying real packages.
    """
    ymd = market_date.replace("-", "")[2:]
    rows: dict[str, list] = {"sh": [], "sz": [], "bj": []}
    rows["sh"].append((b"000001", "上证指数", 100.0, 101.0, 10, 100.0))
    rows["sz"].append((b"399001", "深证成指", 200.0, 202.0, 10, 100.0))
    for index in range(10_010):
        rows["sh"].append((f"6{index:05d}".encode(), "合成沪股", 10.0, 11.0, 20, 200.0))
    for index in range(3_010):
        rows["sz"].append((f"00{index:04d}".encode(), "合成深股", 20.0, 19.0, 30, 300.0))
    for index in range(60):
        rows["bj"].append((f"83{index:04d}".encode()[-6:], "合成北股", 8.0, 8.5, 5, 40.0))
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for market in ("sh", "sz", "bj"):
            selected = rows[market]
            cod = b"".join(cod_record(code, seq, name) for seq, (code, name, *_rest) in enumerate(selected))
            md1 = b"".join(
                md1_block(prev, close, volume, amount)
                for (_code, _name, prev, close, volume, amount) in selected
            )
            archive.writestr(f"{market}{ymd}.cod", cod)
            archive.writestr(f"{market}{ymd}.md1", md1)
    return path
