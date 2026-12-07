import hashlib
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

MODULE = Path(__file__).parents[3] / "config/sentiment/daily-eval/operator_mail.py"
spec = spec_from_file_location("operator_mail", MODULE)
operator_mail = module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(operator_mail)

TITLE = "央行开展5000亿元MLF操作，维护流动性合理充裕"


def _write(path, payload):
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _fixture(tmp_path):
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    brief = {
        version: [
            {
                "id": "5254805",
                "matter": "matter-1",
                "instrument": "512480",
                "business_direction": "TAILWIND",
                "direction_confidence": "0.8",
                "cutoff": "2026-12-01T09:25:00+08:00",
                "received_at": "2026-12-01T08:00:00+08:00",
                "first_seen": "2026-11-30T10:00:00+08:00",
                "body_available_at": "2026-11-30T10:01:00+08:00",
                "content_sha256": "a" * 64,
                "grade": "official",
                "state": "JUDGED",
                "ordinal": 3,
            }
        ]
        for version in operator_mail.VERSIONS
    }
    brief_bytes = _write(sealed / "BRIEF-CARDS.json", brief)
    forecasts = {
        version: [
            {
                "id": "5254805",
                "matter": "matter-1",
                "instrument": "512480",
                "business_direction": "TAILWIND",
                "content_sha256": "a" * 64,
                "first_seen": "2026-11-30T10:00:00+08:00",
                "state": "JUDGED",
                "ordinal": 3,
            },
            {
                "id": "9999999",
                "matter": "matter-2",
                "instrument": "000300.SH",
                "business_direction": "HEADWIND",
                "content_sha256": "b" * 64,
                "first_seen": "2026-11-30T22:00:00+08:00",
                "state": "JUDGED",
                "ordinal": 3,
            },
        ]
        for version in operator_mail.VERSIONS
    }
    forecasts_bytes = _write(sealed / "FORECASTS.json", forecasts)
    titles_payload = {
        "5254805": {"title": TITLE, "grade": "attributed", "source_id": "sina-7x24"},
        "9999999": {
            "title": "美联储官员暗示12月降息概率上升，美股三大指数收涨",
            "grade": "attributed",
            "source_id": "sina-7x24",
        },
    }
    titles_bytes = _write(sealed / "TITLES.json", titles_payload)
    _write(
        sealed / "INPUTS.json",
        {
            "20261130T0900": {
                "items": [
                    {
                        "id": "5254805",
                        "key": "k" * 64,
                        "matter_evidence": {"document": ["sina-7x24", "5254805"]},
                    },
                    {
                        "id": "9999999",
                        "key": "m" * 64,
                        "matter_evidence": {"document": ["sina-7x24", "9999999"]},
                    }
                ]
            }
        },
    )
    _write(sealed / "MATTERS.json", {"policy": {}, "items": {"k" * 64: "matter-1", "m" * 64: "matter-2"}})
    receipt = {
        "result_date": "2026-12-01",
        "frozen_at": "2026-12-01T09:29:59+08:00",
        "sealed_at": "2026-12-01T09:29:58+08:00",
        "members": {
            "BRIEF-CARDS.json": hashlib.sha256(brief_bytes).hexdigest(),
            "FORECASTS.json": hashlib.sha256(forecasts_bytes).hexdigest(),
            "TITLES.json": hashlib.sha256(titles_bytes).hexdigest(),
        },
        "counts": {
            version: {"JUDGED": 1, "FILTERED": 0, "MISSING": 0}
            for version in operator_mail.VERSIONS
        },
        "model_condition": "UNCHANGED",
        "slots": {
            "20261130T0900": {"accepted": 42, "status": "READY"},
            "20261130T1000": {"accepted": 0, "status": "EMPTY"},
        },
        "missing_windows": [["2026-12-01T04:00:00+08:00", "2026-12-01T05:00:00+08:00"]],
    }
    receipt_bytes = _write(sealed / "SEALED.json", receipt)
    publication = {
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "published_at": "2026-12-01T09:29:59+08:00",
        "status": "ON_TIME",
    }
    _write(sealed / "PUBLICATION.json", publication)
    return sealed


def _control(tmp_path):
    owner_dir = tmp_path / "owner"
    owner = {
        "schema": "quanthus.p10.735.shadow-input.owner-return.v1",
        "window": {
            "rows": [
                {
                    "source_document_id": "5254805",
                    "title": TITLE,
                    "kind": "flash-news-fulltext",
                }
            ]
        },
    }
    owner_path = owner_dir / "P10-OWNER-RETURN.json"
    owner_bytes = _write(owner_path, owner)
    control = {
        "slots": {
            "20261130T0900": {
                "owner_path": str(owner_path),
                "owner_sha256": hashlib.sha256(owner_bytes).hexdigest(),
            }
        }
    }
    control_path = tmp_path / "control.json"
    _write(control_path, control)
    return control_path


def test_build_operator_only_package(tmp_path):
    sealed = _fixture(tmp_path)
    package = operator_mail.build(sealed, tmp_path / "mail")
    assert package["audience"] == "operator-only"
    assert package["transport"] == "resend-or-manual-review"
    assert package["send_enabled"] is True
    assert len(package["cards"]) == 1
    assert set(package["cards"][0]["direction"]) == set(operator_mail.VERSIONS)
    assert set(package["cards"][0]["data_confidence"].values()) == {"official"}
    assert set(package["cards"][0]["model_confidence"]) == set(operator_mail.VERSIONS)
    assert package["sealed_at"] == "2026-12-01T09:29:58+08:00"
    assert package["schema"] == "quanthus.sentiment.operator-email.v2"


def test_chinese_draft_is_complete_five_plus_one_layout(tmp_path):
    sealed = _fixture(tmp_path)
    control = _control(tmp_path)
    operator_mail.build(sealed, tmp_path / "mail", control=control)
    draft = (tmp_path / "mail/EMAIL-DRAFT.md").read_text()
    for section in (
        "一、总判断",
        "二、系统性硬风险",
        "三、四个固定视角",
        "四、动态主导事件",
        "五、持仓与观察清单",
        "六、数据缺口与限制",
    ):
        assert section in draft
    for perspective in ("宏观与政策", "市场温度与宽基", "行业与产业链", "外部市场与跨资产"):
        assert perspective in draft
    for question in ("发生了什么", "影响哪里", "一句解释", "为何重要", "证据多可靠", "接下来看什么"):
        assert question in draft
    assert TITLE in draft
    for forbidden in (
        "TAILWIND",
        "HEADWIND",
        "JUDGED",
        "BROAD_MARKET",
        "0.8",
        "a" * 64,
        "买入",
        "卖出",
        "加仓",
        "READY",
        "来源等级未知",
        "清单外行业",
        "主导事件是",
    ):
        assert forbidden not in draft
    assert "偏利好" in draft
    assert "半导体" in draft
    assert "媒体署名快讯" in draft
    assert "输入窗口证据强度" in draft


def test_dynamic_lead_comes_from_high_ordinal_promotion_pool(tmp_path):
    sealed = _fixture(tmp_path)
    package = operator_mail.build(sealed, tmp_path / "mail")
    lead = package["global_projection"]["dynamic_lead_card"]
    assert lead is not None
    assert "美联储" in lead["title"]
    assert lead["promotion_source"] in ("high_impact_pool", "repair_promoted_dynamic")


def test_route_promotion_repair_is_bound_to_sealed_forecasts(tmp_path):
    sealed = _fixture(tmp_path)
    package = operator_mail.build(sealed, tmp_path / "mail")
    repair = package["route_promotion_repair"]
    assert repair["policy_version"] == "p11-route-promotion-repair.v2"
    assert repair["sealed_member"] == "FORECASTS.json"
    expected = json.loads((sealed / "SEALED.json").read_text())["members"]["FORECASTS.json"]
    assert repair["sealed_member_sha256"] == expected
    assert repair["candidate_count"] >= 1
    assert repair["route_counts"]


def test_repair_can_promote_cross_topic_dynamic_candidate(tmp_path):
    sealed = _fixture(tmp_path)
    forecasts = json.loads((sealed / "FORECASTS.json").read_text())
    for version in operator_mail.VERSIONS:
        for row in forecasts[version]:
            if row["matter"] == "matter-2":
                row["ordinal"] = 2
    titles = json.loads((sealed / "TITLES.json").read_text())
    titles["9999999"]["title"] = "日元跌破160关口，原油管道袭击推升能源风险"
    forecast_bytes = (json.dumps(forecasts, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    title_bytes = (json.dumps(titles, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "FORECASTS.json").write_bytes(forecast_bytes)
    (sealed / "TITLES.json").write_bytes(title_bytes)
    receipt = json.loads((sealed / "SEALED.json").read_text())
    receipt["members"]["FORECASTS.json"] = hashlib.sha256(forecast_bytes).hexdigest()
    receipt["members"]["TITLES.json"] = hashlib.sha256(title_bytes).hexdigest()
    receipt_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "SEALED.json").write_bytes(receipt_bytes)
    publication = json.loads((sealed / "PUBLICATION.json").read_text())
    publication["receipt_sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
    (sealed / "PUBLICATION.json").write_text(json.dumps(publication, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    package = operator_mail.build(sealed, tmp_path / "mail")
    repair_counts = package["route_promotion_repair"]["route_counts"]
    assert repair_counts.get("PROMOTED_DYNAMIC_EVENT", 0) >= 1
    lead = package["global_projection"]["dynamic_lead_card"]
    assert "日元" in lead["title"] or "原油" in lead["title"]


def test_fixed_perspective_uses_ordinal2_promotion_candidate(tmp_path):
    sealed = _fixture(tmp_path)
    forecasts = json.loads((sealed / "FORECASTS.json").read_text())
    for version in operator_mail.VERSIONS:
        for row in forecasts[version]:
            if row["matter"] == "matter-2":
                row["ordinal"] = 2
    data = (json.dumps(forecasts, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "FORECASTS.json").write_bytes(data)
    receipt = json.loads((sealed / "SEALED.json").read_text())
    receipt["members"]["FORECASTS.json"] = hashlib.sha256(data).hexdigest()
    receipt_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "SEALED.json").write_bytes(receipt_bytes)
    publication = json.loads((sealed / "PUBLICATION.json").read_text())
    publication["receipt_sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
    (sealed / "PUBLICATION.json").write_text(json.dumps(publication, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    package = operator_mail.build(sealed, tmp_path / "mail")
    cards = {card["perspective"]: card for card in package["global_projection"]["fixed_global_cards"]}
    external_titles = [event["title"] for event in cards["external_cross_asset"]["events"]]
    fixed_titles = [event["title"] for card in cards.values() for event in card["events"]]
    lead = package["global_projection"]["dynamic_lead_card"]
    assert lead is not None
    assert "美联储" in lead["title"]
    assert all("美联储" not in title for title in fixed_titles)


def test_configured_empty_watchlist_collapses_to_no_material_change(tmp_path):
    sealed = _fixture(tmp_path)
    watchlist = tmp_path / "watchlist.json"
    watchlist.write_text(json.dumps({"schema": "quanthus.sentiment.watchlist.v1", "holdings": [], "watchlist": []}))
    package = operator_mail.build(sealed, tmp_path / "mail", watchlist=watchlist)
    sections = package["global_projection"]["watchlist_sections"]
    assert sections["configured"] is True
    assert sections["entries"] == []
    draft = (tmp_path / "mail/EMAIL-DRAFT.md").read_text()
    assert "无重大变化" in draft
    assert "尚未配置" not in draft


def test_titles_digest_mismatch_rejected(tmp_path):
    sealed = _fixture(tmp_path)
    payload = json.loads((sealed / "TITLES.json").read_text())
    payload["5254805"]["title"] = "被篡改标题"
    (sealed / "TITLES.json").write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="TITLES_DIGEST_MISMATCH"):
        operator_mail.build(sealed, tmp_path / "mail")


def test_missing_control_keeps_placeholder_and_title_gap(tmp_path):
    sealed = _fixture(tmp_path)
    (sealed / "TITLES.json").unlink()
    package = operator_mail.build(sealed, tmp_path / "mail")
    projection = package["global_projection"]
    assert projection["title_missing_count"] == 1
    draft = (tmp_path / "mail/EMAIL-DRAFT.md").read_text()
    assert "标题缺失" in draft
    assert "UNAVAILABLE" in draft


def test_rejects_unbound_brief(tmp_path):
    sealed = _fixture(tmp_path)
    (sealed / "BRIEF-CARDS.json").write_text("{}")
    with pytest.raises(ValueError, match="BRIEF_DIGEST"):
        operator_mail.build(sealed, tmp_path / "mail")


def test_rejects_owner_digest_mismatch(tmp_path):
    sealed = _fixture(tmp_path)
    (sealed / "TITLES.json").unlink()
    control = _control(tmp_path)
    owner_path = tmp_path / "owner" / "P10-OWNER-RETURN.json"
    payload = json.loads(owner_path.read_text())
    payload["window"]["rows"][0]["title"] = "被篡改的标题"
    owner_path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="OWNER_RETURN_DIGEST_MISMATCH"):
        operator_mail.build(sealed, tmp_path / "mail", control=control)



def _market_facts_payload(market_date="2026-11-27", cutoff="2026-11-27T14:24:03+00:00"):
    return {
        "schema": "quanthus.sentiment.market-temperature-facts.v1",
        "market_date": market_date,
        "knowledge_cutoff": cutoff,
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "close": "2301.0727", "change_ratio": "-0.022521"},
            {"id": "star_50", "name": "科创50", "close": "1328.3672", "change_ratio": "-0.024037"},
        ],
    }


def _bind_market(sealed, payload=None, *, previous="2026-11-27", cutoff="2026-12-01T09:30:00+08:00",
                 seal="2026-12-01T09:29:58+08:00", digest_mode="valid", write_file=True):
    receipt = json.loads((sealed / "SEALED.json").read_bytes())
    receipt["previous_session"] = previous
    receipt["cutoff"] = cutoff
    receipt["sealed_at"] = seal
    session_bytes = _write(sealed / "SESSION.json", {"previous_session": previous, "result_date": receipt["result_date"]})
    receipt["members"]["SESSION.json"] = hashlib.sha256(session_bytes).hexdigest()
    if payload is not None and write_file:
        member_bytes = _write(sealed / "MARKET-FACTS.json", payload)
        receipt["members"]["MARKET-FACTS.json"] = (
            hashlib.sha256(member_bytes).hexdigest() if digest_mode == "valid" else "0" * 64
        )
    elif write_file is False:
        receipt["members"]["MARKET-FACTS.json"] = "a" * 64
    receipt_bytes = _write(sealed / "SEALED.json", receipt)
    publication = {
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "published_at": "2026-12-01T09:29:59+08:00",
        "status": "ON_TIME",
    }
    _write(sealed / "PUBLICATION.json", publication)
    return sealed


def _news_face(package):
    projection = package["global_projection"]
    return {
        "dynamic": projection["dynamic_lead_card"],
        "hard_risk": projection["hard_risk_alerts"],
        "news_cards": [
            card for card in projection["fixed_global_cards"]
            if card["perspective"] != "market_temperature"
        ],
        "cards": package["cards"],
    }


def test_formal_entry_binds_ready_market_facts_with_real_news_cards(tmp_path):
    sealed = _bind_market(_fixture(tmp_path), _market_facts_payload())
    package = operator_mail.build(sealed, tmp_path / "out")
    projection = package["global_projection"]
    card = next(c for c in projection["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "READY"
    assert "上涨 1534 家" in card["fact_summary"]
    assert "科创50收1328.3672点，涨跌 -2.40%" in card["fact_summary"]
    assert "2026-11-27 22:24 北京时间" in card["fact_summary"]
    assert card["market_facts"]["available"] is True
    binding = package["market_facts_binding"]
    assert binding["status"] == "READY"
    assert binding["member_sha256"] == binding["actual_sha256"]
    assert binding["sealed_member_digest"] == binding["member_sha256"]
    assert "市场背景" in projection["overall_assessment"]["text"]
    assert package["cards"]
    assert projection["dynamic_lead_card"] is not None
    markdown = (tmp_path / "out" / "EMAIL-DRAFT.md").read_text()
    assert "上涨 1534 家" in markdown
    assert "2026-11-27 22:24 北京时间" in markdown


def test_formal_entry_wrong_day_package_degrades_temperature_news_preserved(tmp_path):
    base_root = tmp_path / "base-root"
    base_root.mkdir()
    base = _fixture(base_root)
    sealed = _fixture(tmp_path)
    stale_payload = _market_facts_payload(market_date="2026-11-26", cutoff="2026-11-26T14:24:03+00:00")
    _bind_market(sealed, stale_payload)
    package = operator_mail.build(sealed, tmp_path / "out")
    baseline = operator_mail.build(base, base_root / "baseline-out")
    projection = package["global_projection"]
    card = next(c for c in projection["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
    assert "MARKET_FACTS_MARKET_DATE_MISMATCH" in card["fact_summary"]
    assert package["market_facts_binding"]["reason"] == "MARKET_FACTS_MARKET_DATE_MISMATCH"
    assert _news_face(package) == _news_face(baseline)


def test_formal_entry_type_corrupt_member_degrades_news_uninterrupted(tmp_path):
    # high-priority regression: SHA-valid but type-corrupt facts must never raise
    # through the formal build and must never block the news draft
    for label, mutate in (
        ("breadth-string", lambda p: p["breadth"].__setitem__("advancing", "1534")),
        ("turnover-number", lambda p: p["turnover"].__setitem__("amount_cny", 1573883654225.70)),
        ("index-close-text", lambda p: p["broad_indexes"][0].__setitem__("close", "abc")),
        ("indexes-not-list", lambda p: p.__setitem__("broad_indexes", "not-a-list")),
        ("breadth-not-dict", lambda p: p.__setitem__("breadth", [1534, 3554, 134])),
    ):
        root = tmp_path / label
        root.mkdir()
        sealed = _fixture(root)
        payload = _market_facts_payload()
        mutate(payload)
        _bind_market(sealed, payload)
        package = operator_mail.build(sealed, root / "out")
        binding = package["market_facts_binding"]
        assert binding["status"] == "UNAVAILABLE", label
        assert binding["reason"], label
        card = next(c for c in package["global_projection"]["fixed_global_cards"] if c["perspective"] == "market_temperature")
        assert card["status"] == "UNAVAILABLE", label
        assert package["cards"], label
        assert (root / "out" / "EMAIL-DRAFT.md").is_file(), label


def test_formal_entry_late_seal_does_not_widen_pit(tmp_path):
    sealed = _fixture(tmp_path)
    payload = _market_facts_payload(cutoff="2026-12-01T01:45:00+00:00")
    _bind_market(sealed, payload, cutoff="2026-12-01T09:30:00+08:00", seal="2026-12-01T10:05:00+08:00")
    package = operator_mail.build(sealed, tmp_path / "out")
    binding = package["market_facts_binding"]
    assert binding["status"] == "UNAVAILABLE"
    assert binding["reason"] == "MARKET_FACTS_KNOWLEDGE_AFTER_SEAL"
    assert binding["effective_cutoff"] == "2026-12-01T09:30:00+08:00"


def test_formal_entry_digest_mismatch_missing_member_and_bad_json_degrade(tmp_path):
    for name, payload_present, digest_mode, write_file in (
        ("digest-mismatch", True, "mismatch", True),
        ("member-missing", False, "valid", True),
        ("file-missing", True, "valid", False),
    ):
        root = tmp_path / name
        root.mkdir()
        sealed = _fixture(root)
        payload = _market_facts_payload() if payload_present else None
        _bind_market(sealed, payload, digest_mode=digest_mode, write_file=write_file)
        package = operator_mail.build(sealed, root / "out")
        binding = package["market_facts_binding"]
        assert binding["status"] == "UNAVAILABLE", name
        assert binding["reason"], name
        assert package["cards"], name
    root = tmp_path / "bad-json"
    root.mkdir()
    sealed = _fixture(root)
    _bind_market(sealed, _market_facts_payload())
    broken = b"{not-json"
    (sealed / "MARKET-FACTS.json").write_bytes(broken)
    receipt = json.loads((sealed / "SEALED.json").read_bytes())
    receipt["members"]["MARKET-FACTS.json"] = hashlib.sha256(broken).hexdigest()
    receipt_bytes = _write(sealed / "SEALED.json", receipt)
    publication = {"receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(), "published_at": "2026-12-01T09:29:59+08:00", "status": "ON_TIME"}
    _write(sealed / "PUBLICATION.json", publication)
    package = operator_mail.build(sealed, root / "out")
    assert package["market_facts_binding"]["status"] == "UNAVAILABLE"
    assert package["cards"]


def test_formal_entry_unbound_session_degrades_temperature_news_preserved(tmp_path):
    sealed = _fixture(tmp_path)
    package = operator_mail.build(sealed, tmp_path / "out")
    binding = package["market_facts_binding"]
    assert binding["status"] == "UNAVAILABLE"
    assert binding["reason"] == "PREVIOUS_SESSION_MISSING"
    card = next(c for c in package["global_projection"]["fixed_global_cards"] if c["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
    assert package["cards"]
    assert package["global_projection"]["dynamic_lead_card"] is not None


def test_formal_entry_nonfinite_values_degrade_news_uninterrupted(tmp_path):
    # high-priority regression: SHA-valid, JSON-parseable facts carrying NaN,
    # Infinity or out-of-range numbers must degrade the market temperature alone
    # inside the same formal build; the news draft must still be written
    cases = {
        "amount-nan": lambda p: p["turnover"].__setitem__("amount_cny", "NaN"),
        "amount-inf": lambda p: p["turnover"].__setitem__("amount_cny", "Infinity"),
        "amount-huge": lambda p: p["turnover"].__setitem__("amount_cny", "1e30"),
        "amount-negative": lambda p: p["turnover"].__setitem__("amount_cny", "-5"),
        "close-inf": lambda p: p["broad_indexes"][0].__setitem__("close", "Infinity"),
        "close-negative": lambda p: p["broad_indexes"][0].__setitem__("close", "-3600"),
        "close-overflow": lambda p: p["broad_indexes"][0].__setitem__("close", "1e30"),
        "ratio-nan": lambda p: p["broad_indexes"][0].__setitem__("change_ratio", "NaN"),
        "ratio-absurd": lambda p: p["broad_indexes"][0].__setitem__("change_ratio", "0.9"),
        "ratio-inf": lambda p: p["broad_indexes"][0].__setitem__("change_ratio", "-Infinity"),
        "breadth-negative": lambda p: p["breadth"].__setitem__("advancing", -1),
        "breadth-huge": lambda p: p["breadth"].__setitem__("advancing", 10**9),
        "volume-huge": lambda p: p["turnover"].__setitem__("volume_shares", 10**18),
    }
    for label, mutate in cases.items():
        root = tmp_path / label
        root.mkdir()
        sealed = _fixture(root)
        payload = _market_facts_payload()
        mutate(payload)
        _bind_market(sealed, payload)
        package = operator_mail.build(sealed, root / "out")
        binding = package["market_facts_binding"]
        assert binding["status"] == "UNAVAILABLE", label
        assert binding["reason"] and "INVALID" in binding["reason"], (label, binding["reason"])
        card = next(c for c in package["global_projection"]["fixed_global_cards"] if c["perspective"] == "market_temperature")
        assert card["status"] == "UNAVAILABLE", label
        assert package["cards"], label
        assert (root / "out" / "EMAIL-DRAFT.md").is_file(), label


def test_formal_entry_reasonable_edge_values_stay_ready(tmp_path):
    # the sanity bounds must not reject real packages: large turnover and deep
    # one-day moves within historical daily-limit range remain valid input
    sealed = _fixture(tmp_path)
    payload = _market_facts_payload()
    payload["turnover"]["amount_cny"] = "2000000000000.00"
    payload["broad_indexes"][0]["change_ratio"] = "-0.10"
    _bind_market(sealed, payload)
    package = operator_mail.build(sealed, tmp_path / "out")
    assert package["market_facts_binding"]["status"] == "READY"
