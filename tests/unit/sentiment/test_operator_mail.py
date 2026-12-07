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


def test_formal_build_consumes_matching_explanation_artifact(tmp_path):
    sealed = _fixture(tmp_path)
    first = operator_mail.build(sealed, tmp_path / "mail")
    projection = first["global_projection"]
    rows = []
    for card in projection["fixed_global_cards"]:
        rows.extend((card["title"], "fixed", event) for event in card.get("events", []))
    if projection.get("dynamic_lead_card"):
        rows.append(("动态主导事件", "dynamic", projection["dynamic_lead_card"]))
    from quanthus.sentiment.explanations import POLICY_VERSION, SCHEMA, fact_key

    items = {}
    for perspective, kind, event in rows:
        pseudo = {
            "kind": kind,
            "perspective": perspective,
            "title": event["title"],
            "direction_label": event["direction_label"],
            "impact": event["impact"],
            "reliability": event["reliability"],
            "evidence_time": event["evidence_time"],
        }
        fact = event["title"][:12]
        items[fact_key(pseudo)] = {
            "explanation_sentence": fact + "这一事实说明事件本身已经出现可验证进展。",
            "why_matters": fact + "影响" + event["impact"] + "的预期，重要性来自事实本身的传导。",
            "watch": "接下来看" + fact + "是否有后续公告、数据或官方确认。",
        }
    artifact = tmp_path / "EXPLANATIONS.json"
    artifact.write_text(
        json.dumps(
            {
                "schema": SCHEMA,
                "policy_version": POLICY_VERSION,
                "model": "offline-test",
                "generated_at": "2026-12-01T00:00:00+00:00",
                "items": items,
            },
            ensure_ascii=False,
        )
    )
    package = operator_mail.build(sealed, tmp_path / "mail2", explanation_cache=artifact)
    layer = package["global_projection"]["explanation_layer"]
    assert layer["model_io"] is False
    assert layer["cache_write"] is False
    assert layer["missing_count"] == 0
    assert "暂缺" not in (tmp_path / "mail2/EMAIL-DRAFT.md").read_text()
    timing = json.loads((tmp_path / "mail2/TIMING.json").read_text())
    assert timing["explanation_model_io"] is False
    assert timing["explanation_cache_write"] is False


def test_formal_build_rejects_stale_policy_artifact_as_missing(tmp_path):
    sealed = _fixture(tmp_path)
    artifact = tmp_path / "stale.json"
    artifact.write_text(
        json.dumps(
            {
                "schema": "quanthus.sentiment.explanation-cache.v1",
                "policy_version": "old-policy",
                "model": "offline-test",
                "items": {"sha256:x": {"explanation_sentence": "x", "why_matters": "y", "watch": "z"}},
            },
            ensure_ascii=False,
        )
    )
    package = operator_mail.build(sealed, tmp_path / "mail", explanation_cache=artifact)
    layer = package["global_projection"]["explanation_layer"]
    assert layer["cache_error"] == "EXPLANATION_CACHE_POLICY_MISMATCH"
    assert layer["missing_count"] == layer["row_count"]


def test_formal_build_survives_invalid_utf8_cache(tmp_path):
    sealed = _fixture(tmp_path)
    artifact = tmp_path / "bad.json"
    artifact.write_bytes(b"\xff\xfe\x00")
    package = operator_mail.build(sealed, tmp_path / "mail", explanation_cache=artifact)
    layer = package["global_projection"]["explanation_layer"]
    assert layer["cache_error"] and layer["cache_error"].startswith("EXPLANATION_CACHE_CORRUPT")
    assert (tmp_path / "mail/EMAIL-DRAFT.md").is_file()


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

