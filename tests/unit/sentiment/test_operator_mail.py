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


def _fixture(tmp_path):
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    brief = {
        version: [
            {
                "id": f"matter-{version}",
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
    brief_bytes = (json.dumps(brief, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "BRIEF-CARDS.json").write_bytes(brief_bytes)
    receipt = {
        "result_date": "2026-12-01",
        "frozen_at": "2026-12-01T09:29:59+08:00",
        "sealed_at": "2026-12-01T09:29:58+08:00",
        "members": {"BRIEF-CARDS.json": hashlib.sha256(brief_bytes).hexdigest()},
        "counts": {
            version: {"JUDGED": 1, "FILTERED": 0, "MISSING": 0}
            for version in operator_mail.VERSIONS
        },
        "model_condition": "UNCHANGED",
    }
    receipt_bytes = (json.dumps(receipt, indent=2) + "\n").encode()
    (sealed / "SEALED.json").write_bytes(receipt_bytes)
    publication = {
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "published_at": "2026-12-01T09:29:59+08:00",
        "status": "ON_TIME",
    }
    (sealed / "PUBLICATION.json").write_text(json.dumps(publication) + "\n")
    return sealed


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
    draft = (tmp_path / "mail/EMAIL-DRAFT.md").read_text()
    assert "sealed package SHA256" in draft
    assert "P6 notification transport" not in draft


def test_rejects_unbound_brief(tmp_path):
    sealed = _fixture(tmp_path)
    (sealed / "BRIEF-CARDS.json").write_text("{}")
    with pytest.raises(ValueError, match="BRIEF_DIGEST"):
        operator_mail.build(sealed, tmp_path / "mail")


def test_market_facts_reach_temperature_card_and_overall_background(tmp_path):
    sealed = _fixture(tmp_path)
    facts = {
        "schema": "quanthus.sentiment.market-temperature-facts.v1",
        "market_date": "2026-11-30",
        "knowledge_cutoff": "2026-11-30T22:24:03+08:00",
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "security_id": "sh.000001", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "security_id": "sz.399001", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "security_id": "sh.000300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "security_id": "sz.399006", "close": "2301.0727", "change_ratio": "-0.022521"},
        ],
        "provenance": {"endpoint": "https://example.test/tdx.zip"},
    }
    facts_path = tmp_path / "MARKET-FACTS.json"
    facts_path.write_text(json.dumps(facts, ensure_ascii=False) + "\n")
    package = operator_mail.build(sealed, tmp_path / "mail", market_facts=facts_path)
    card = next(item for item in package["global_projection"]["fixed_global_cards"] if item["perspective"] == "market_temperature")
    assert card["status"] == "READY"
    assert package["market_facts_input"]["sha256"] == hashlib.sha256(facts_path.read_bytes()).hexdigest()
    draft = (tmp_path / "mail/EMAIL-DRAFT.md").read_text()
    assert "总判断背景" in draft
    assert "市场背景：TDX 日包" in draft
    assert "上涨 1534 家" in draft
    assert "上证指数收3600.6209点" in draft
    assert "深证成指收10599.238点" in draft


def test_invalid_market_facts_do_not_render_or_touch_news_cards(tmp_path):
    sealed = _fixture(tmp_path)
    facts_path = tmp_path / "MARKET-FACTS.json"
    facts_path.write_text(json.dumps({"schema": "wrong"}) + "\n")
    with pytest.raises(ValueError, match="MARKET_FACTS_SCHEMA_MISMATCH"):
        operator_mail.build(sealed, tmp_path / "mail", market_facts=facts_path)
    assert not (tmp_path / "mail/EMAIL-DRAFT.md").exists()
    package = operator_mail.build(sealed, tmp_path / "mail-no-facts")
    assert len(package["cards"]) == 1
    card = next(item for item in package["global_projection"]["fixed_global_cards"] if item["perspective"] == "market_temperature")
    assert card["status"] == "UNAVAILABLE"
