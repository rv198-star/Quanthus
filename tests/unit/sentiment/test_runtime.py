from dataclasses import replace
from pathlib import Path

from quanthus.sentiment.dag import Trigger, TriggerInput, run_trigger
from quanthus.sentiment.decisions import PublicCase, batch_request
from quanthus.sentiment.runtime import ACTUAL, PUBLIC, SCHEMA, _clock, run, sha256_text
from quanthus.sentiment.trees import Policy

ROOT = Path(__file__).resolve().parents[3]


def v26():
    return Policy.load(ROOT / "config/sentiment/dag.v2.6.json")


def row(item, published, *, received=None, precision="EXACT", kind="disclosure", grade="official"):
    text = "实际控制人被留置"
    return {
        "id": item,
        "revision": "v1",
        "source_id": "issuer",
        "url": "https://example.com/filing",
        "title": text,
        "content": text,
        "content_sha256": sha256_text(text),
        "kind": kind,
        "grade": grade,
        "precision": precision,
        "basis": "synthetic",
        "published_at": published,
        "received_at": received,
        "evidence": [{"ref": "fixture", "sha256": "a" * 64}],
        "uses": ["stage1_public_text_or_market", "stage1_actual_shadow"],
    }


def package(*rows):
    return {
        "schema": SCHEMA,
        "input_version": "fixture-v1",
        "case": "fixture",
        "signal_date": "2026-03-20",
        "target_date": "2026-03-23",
        "records": list(rows),
    }


def test_public_and_actual_clocks_keep_late_input_out_of_0800():
    now = "2026-03-23T07:31:00+08:00"
    later = "2026-03-23T08:01:00+08:00"
    payload = package(row("known", now, received=later), row("unknown", now, grade="attributed"))
    public = run(payload, v26(), PUBLIC)
    actual = run(payload, v26(), ACTUAL)
    assert [len(stage["cards"]) for stage in public["stages"]] == [0, 2, 0]
    assert public["stages"][1]["cards"][1]["received_at"] is None
    assert [len(stage["cards"]) for stage in actual["stages"]] == [0, 0, 1]
    assert actual["stages"][2]["parent_sha256"] == actual["stages"][1]["sha256"]
    assert actual["rejected"] == [{"id": "unknown", "reason": "ACTUAL_RECEIPT_UNAVAILABLE"}]


def test_public_date_and_revision_late_window_and_low_confidence():
    target = package(
        row("date-bound", "2026-03-23", precision="DATE"),
        row("low", "2026-03-23T07:00:00+08:00", grade="unconfirmed"),
        row("am-news", "2026-03-23T08:30:00+08:00", kind="news"),
        row("revision", "2026-03-23T09:29:25+08:00", kind="news"),
    )
    target["target_session_close"] = True
    stages = run(target, v26(), PUBLIC)["stages"]
    assert [len(stage["cards"]) for stage in stages] == [0, 1, 0, 2]
    assert stages[1]["cards"][0]["status"] == "UNCONFIRMED_LEAD"
    assert stages[2]["network_calls"] == 0
    assert {card["id"] for card in stages[3]["cards"]} == {"am-news", "revision"}


def test_existing_account_path_binds_0800_policy_and_parent(batch, envelope, policy):
    at_8 = _clock(f"{batch.next_trade_date}T08:00:00+08:00")
    at_9 = at_8.replace(hour=9, minute=5)
    overnight = TriggerInput(batch, envelope, Trigger.OVERNIGHT, at_8, "COMPLETE")
    pre = TriggerInput(batch, envelope, Trigger.PREOPEN, at_9, "COMPLETE")
    import pytest

    with pytest.raises(ValueError, match="TRIGGER_CLOCK_MISMATCH"):
        run_trigger(overnight, policy)
    parent = run_trigger(overnight, v26())
    assert run_trigger(pre, v26(), prior=parent).parent_digest == parent.sha256
    with pytest.raises(ValueError, match="TRIGGER_PARENT_MISMATCH"):
        run_trigger(pre, v26(), prior=replace(parent, envelope_digest="wrong"))


def test_news_question_only_changes_for_new_contract():
    item = PublicCase("news", "tariff", ("macro",))
    original = batch_request("p", (item,))
    contextual = batch_request("p", (replace(item, known_material=("earlier statement",)),))
    assert original.questions[1:] == contextual.questions[1:]
    assert original.questions[0].name == contextual.questions[0].name
    assert "相对给定的已知材料" in contextual.questions[0].instructions
    assert "earlier statement" in contextual.input and "earlier statement" not in original.input


def test_late_market_values_wait_for_market_window_and_do_not_form_price_shape():
    session = {
        "instrument": "SOX",
        "session_open": "2026-03-20T22:30:00+08:00",
        "session_close": "2026-03-21T04:00:00+08:00",
    }
    schedule = row("sox-schedule", "2026-03-23T07:30:00+08:00", kind="schedule")
    schedule["market"] = {**session, "session_proof": True}
    close = row("sox-close", "2026-03-23T08:01:00+08:00", kind="market")
    close["market"] = {**session, "close": "102", "return": "0.02", "complete": True}
    event = row("sox-event", "2026-03-20T21:00:00+08:00", kind="news")
    event["topics"] = ["semiconductor"]
    inputs = package(schedule, close, event)
    inputs["target_session_close"] = True
    warm, overnight, preopen, after_close = run(inputs, v26(), PUBLIC)["stages"]
    assert warm["market"]["observations"] == []
    assert overnight["market"]["observations"][0]["status"] == "SCHEDULE_REFERENCE_ONLY"
    assert overnight["price"][0]["status"] == "ANCHOR_UNAVAILABLE"
    assert preopen["market"]["status"] == "INHERITED_NO_RECHECK"
    assert after_close["price"][0]["status"] == "ANCHOR_UNAVAILABLE"
    assert after_close["market"]["observations"][1]["direction"] == "UP"
