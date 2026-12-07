import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

MODULE = Path(__file__).parents[3] / "config/sentiment/daily-eval/resend_notifier.py"
sys.path.insert(0, str(MODULE.parent))
spec = importlib.util.spec_from_file_location("resend_notifier", MODULE)
resend = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(resend)

os.environ["QUANTHUS_P11_EXPLANATION_LIVE"] = "0"


def fixture(tmp_path):
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    cards = {
        version: [
            {
                "id": "item-" + version,
                "matter": "matter-1",
                "instrument": "512480",
                "business_direction": "TAILWIND",
                "direction_confidence": "0.8",
                "cutoff": "2026-12-01T09:25:00+08:00",
                "received_at": "2026-12-01T08:01:00+08:00",
                "body_available_at": "2026-12-01T08:01:00+08:00",
                "content_sha256": "a" * 64,
                "grade": "official",
                "state": "JUDGED",
                "ordinal": 3,
            }
        ]
        for version in resend.build.__globals__["VERSIONS"]
    }
    raw = (json.dumps(cards, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    (sealed / "BRIEF-CARDS.json").write_bytes(raw)
    receipt = {
        "result_date": "2026-12-01",
        "frozen_at": "2026-12-01T09:29:59+08:00",
        "sealed_at": "2026-12-01T09:29:58+08:00",
        "versions": {"v2.6.13": "a", "v2.6.14": "b", "v2.6.15": "c"},
        "counts": {
            version: {"JUDGED": 1, "FILTERED": 0, "MISSING": 0}
            for version in resend.build.__globals__["VERSIONS"]
        },
        "members": {"BRIEF-CARDS.json": hashlib.sha256(raw).hexdigest()},
    }
    receipt_raw = (json.dumps(receipt, indent=2) + "\n").encode()
    (sealed / "SEALED.json").write_bytes(receipt_raw)
    (sealed / "PUBLICATION.json").write_text(
        json.dumps(
            {
                "receipt_sha256": hashlib.sha256(receipt_raw).hexdigest(),
                "published_at": "2026-12-01T09:29:59+08:00",
                "status": "ON_TIME",
            }
        )
        + "\n"
    )
    return sealed


class Response:
    def __init__(self, status=200, body=b'{"id":"email-1"}'):
        self.status, self.body = status, body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self, *_):
        return self.body


def test_submitted_unverified_receipt_and_idempotency(tmp_path, monkeypatch):
    sealed = fixture(tmp_path)
    monkeypatch.setenv("QUANTHUS_RESEND_API_KEY", "secret")
    monkeypatch.setenv("QUANTHUS_RESEND_FROM", "report@example.com")
    monkeypatch.setattr(resend.request, "urlopen", lambda *args, **kwargs: Response())
    result = resend.send(sealed, tmp_path / "out")
    assert result["delivery_status"] == "submitted_unverified"
    assert result["message_id"] == "email-1"
    assert result["idempotency_key"].startswith("p11-759-sealed:2026-12-01:")
    assert result["recipient"] == "61718@qq.com"
    assert result["sealed_at"] == "2026-12-01T09:29:58+08:00"
    assert result["data_confidence"] == ["official"]
    assert result["missing_items"] == []
    second = resend.send(sealed, tmp_path / "out")
    assert second["status"] == "skipped"


def test_four_xx_fails_without_retry(tmp_path, monkeypatch):
    sealed = fixture(tmp_path)
    monkeypatch.setenv("QUANTHUS_RESEND_API_KEY", "secret")
    monkeypatch.setenv("QUANTHUS_RESEND_FROM", "report@example.com")
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        from urllib.error import HTTPError

        raise HTTPError("https://api.resend.com/emails", 401, "bad", {}, None)

    monkeypatch.setattr(resend.request, "urlopen", fail)
    monkeypatch.setattr(resend.time, "sleep", lambda _: pytest.fail("4xx retried"))
    result = resend.send(sealed, tmp_path / "out")
    assert result["delivery_status"] == "failed"
    assert result["attempts"] == 1
    assert len(calls) == 1


def test_failed_receipt_allows_later_retry_and_exact_date_gate(tmp_path, monkeypatch):
    sealed = fixture(tmp_path)
    monkeypatch.setenv("QUANTHUS_RESEND_API_KEY", "secret")
    monkeypatch.setenv("QUANTHUS_RESEND_FROM", "report@example.com")
    monkeypatch.setenv("QUANTHUS_RESEND_RETRIES", "0")
    from urllib.error import HTTPError

    calls = []

    def fail(*args, **kwargs):
        calls.append("failed")
        raise HTTPError("https://api.resend.com/emails", 500, "busy", {}, None)

    monkeypatch.setattr(resend.request, "urlopen", fail)
    first = resend.send(sealed, tmp_path / "out", expected_result_date="2026-12-01")
    assert first["delivery_status"] == "failed"
    assert first["attempts"] == 1
    monkeypatch.setattr(resend.request, "urlopen", lambda *args, **kwargs: Response())
    second = resend.send(sealed, tmp_path / "out", expected_result_date="2026-12-01")
    assert second["delivery_status"] == "submitted_unverified"
    assert len(calls) == 1
    assert (
        resend.send(sealed, tmp_path / "out", expected_result_date="2026-12-02")["reason"]
        == "SEALED_RESULT_DATE_MISMATCH"
    )


def test_late_publication_is_not_sent(tmp_path, monkeypatch):
    sealed = fixture(tmp_path)
    publication = json.loads((sealed / "PUBLICATION.json").read_text())
    publication["status"] = "LATE"
    (sealed / "PUBLICATION.json").write_text(json.dumps(publication) + "\n")
    assert (
        resend.send(sealed, tmp_path / "out", expected_result_date="2026-12-01")["reason"]
        == "PUBLICATION_NOT_ON_TIME"
    )


def test_input_window_incomplete_writes_named_skip_receipt(tmp_path, monkeypatch):
    sealed = fixture(tmp_path)
    receipt = json.loads((sealed / "SEALED.json").read_text())
    receipt["missing_windows"] = [["2026-12-01T08:00:00+08:00", "2026-12-01T09:00:00+08:00"]]
    (sealed / "SEALED.json").write_text(json.dumps(receipt) + "\n")
    publication = json.loads((sealed / "PUBLICATION.json").read_text())
    publication["receipt_sha256"] = hashlib.sha256(
        (sealed / "SEALED.json").read_bytes()
    ).hexdigest()
    (sealed / "PUBLICATION.json").write_text(json.dumps(publication) + "\n")
    monkeypatch.setenv("QUANTHUS_RESEND_API_KEY", "secret")
    monkeypatch.setenv("QUANTHUS_RESEND_FROM", "report@example.com")
    result = resend.send(sealed, tmp_path / "out", expected_result_date="2026-12-01")
    assert result["reason"] == "INPUT_WINDOW_INCOMPLETE"
    transport = tmp_path / "out/2026-12-01/TRANSPORT-RECEIPT.json"
    saved = json.loads(transport.read_text())
    assert saved["delivery_status"] == "not_sent_input_incomplete"
    assert saved["attempts"] == 0


def test_notifier_no_send_uses_same_explanation_cache(tmp_path):
    sealed = fixture(tmp_path)
    out = tmp_path / "out"
    result_date = "2026-12-01"
    preliminary = resend.build(
        sealed,
        tmp_path / "preliminary",
        explanation_cache=None,
        explanation_live=False,
    )
    rows = []
    for card in preliminary["global_projection"]["fixed_global_cards"]:
        for event in card.get("events", []):
            rows.append((card["title"], "fixed", event))
    if preliminary["global_projection"].get("dynamic_lead_card"):
        rows.append(("动态主导事件", "dynamic", preliminary["global_projection"]["dynamic_lead_card"]))
    cache = {}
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
        from quanthus.sentiment.explanations import fact_key

        fact = event["title"][:12]
        cache[fact_key(pseudo)] = {
            "explanation_sentence": fact + "这一事实说明事件本身已经出现可验证进展。",
            "why_matters": fact + "影响" + event["impact"] + "的预期，重要性来自事实本身的传导。",
            "watch": "接下来看" + fact + "是否有后续公告、数据或官方确认。",
        }
    cache_path = tmp_path / "explanations.json"
    cache_path.write_text(
        json.dumps(
            {
                "schema": "quanthus.sentiment.explanation-cache.v1",
                "model": "offline-test",
                "generated_at": "2026-12-01T00:00:00+00:00",
                "items": cache,
            },
            ensure_ascii=False,
        )
    )
    result = resend.send(
        sealed,
        out,
        expected_result_date=result_date,
        explanation_cache=cache_path,
        explanation_live=False,
        no_send=True,
    )
    assert result["status"] == "not_sent_no_transport_validation"
    package = json.loads((out / result_date / "EMAIL-PACKAGE.json").read_text())
    layer = package["global_projection"]["explanation_layer"]
    assert layer["missing_count"] == 0
    assert layer["live_requested"] is False
    assert not (out / result_date / "TRANSPORT-RECEIPT.json").exists()
