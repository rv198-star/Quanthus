import importlib.util
from pathlib import Path

from quanthus.sentiment.route_promotion import POLICY_VERSION, repair_event


SCRIPT = Path(__file__).parents[3] / "scripts" / "p11_route_promotion_repair.py"
SPEC = importlib.util.spec_from_file_location("p11_route_promotion_repair", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def event(title: str, **extra):
    return {
        "event_id": "evt-1",
        "source": "sina-7x24",
        "source_published_at": "2026-12-04T08:00:00+08:00",
        "content_sha256": "a" * 64,
        "route": "FILTERED_LOW_VALUE",
        "title": title,
        **extra,
    }


def test_required_generic_topic_is_retained_and_promoted_when_material():
    repaired = repair_event(event("WTI crude breaks 90 as refinery outage lifts oil risk"))
    assert repaired["route"] == "PROMOTED_FIXED_VIEW"
    assert repaired["blocking"] is False
    assert repaired["promotion_target"] == "fixed_view"
    assert repaired["repair_policy"] == POLICY_VERSION


def test_cross_topic_impact_promotes_dynamic_event():
    repaired = repair_event(event("Yen breaks 160 as oil pipeline attack lifts crude risk"))
    assert repaired["route"] == "PROMOTED_DYNAMIC_EVENT"
    assert repaired["promotion_target"] == "dynamic_event"
    assert {hit["topic"] for hit in repaired["topic_hits"]} >= {"FX", "ENERGY_OIL"}


def test_link_evidence_missing_blocks():
    repaired = repair_event(event("Central bank warning", content_sha256=""))
    assert repaired["route"] == "LINK_EVIDENCE_MISSING"
    assert repaired["blocking"] is True
    assert "content_sha256" in repaired["route_reason"]


def test_unrelated_low_value_event_is_unchanged():
    repaired = repair_event(event("Local company hosts routine conference"))
    assert repaired["route"] == "FILTERED_LOW_VALUE"
    assert repaired["route_reason"] == "UNCHANGED_NO_REPAIR_TOPIC"


def test_case_derived_terms_are_not_repair_topics():
    repaired = repair_event(event("IBM announces a migration roadmap for advanced cryptography"))
    assert repaired["route"] == "FILTERED_LOW_VALUE"
    assert repaired["topic_hits"] == []


def test_offline_script_is_wrapper_for_same_policy(tmp_path):
    ledger = tmp_path / "ledger.json"
    output = tmp_path / "out.json"
    ledger.write_text(__import__("json").dumps({"events": [event("WTI crude breaks 90")]}, ensure_ascii=False))
    result = MODULE.transform(ledger, output, None)
    assert output.is_file()
    assert result["policy_version"] == POLICY_VERSION
    assert result["repaired_route_counts"]["PROMOTED_FIXED_VIEW"] == 1
