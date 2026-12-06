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
    _write(
        sealed / "INPUTS.json",
        {
            "20261130T0900": {
                "items": [
                    {
                        "id": "5254805",
                        "key": "k" * 64,
                        "matter_evidence": {"document": ["sina-7x24", "5254805"]},
                    }
                ]
            }
        },
    )
    _write(sealed / "MATTERS.json", {"policy": {}, "items": {"k" * 64: "matter-1"}})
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
        "一、四个固定视角",
        "二、动态主导事件",
        "三、硬风险",
        "四、持仓与观察清单",
        "五、数据缺口与限制",
    ):
        assert section in draft
    for perspective in ("宏观与政策", "市场温度与宽基", "行业与产业链", "外部市场与跨资产"):
        assert perspective in draft
    for question in ("发生了什么", "影响哪里", "为何重要", "证据多可靠", "接下来看什么"):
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
    ):
        assert forbidden not in draft
    assert "偏利好" in draft
    assert "半导体" in draft


def test_missing_control_keeps_placeholder_and_title_gap(tmp_path):
    sealed = _fixture(tmp_path)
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
    control = _control(tmp_path)
    owner_path = tmp_path / "owner" / "P10-OWNER-RETURN.json"
    payload = json.loads(owner_path.read_text())
    payload["window"]["rows"][0]["title"] = "被篡改的标题"
    owner_path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="OWNER_RETURN_DIGEST_MISMATCH"):
        operator_mail.build(sealed, tmp_path / "mail", control=control)

