import json
from datetime import date, datetime, time
from decimal import Decimal

import pytest

from quanthus.decision_api import ChoiceAnswer
from quanthus.sentiment.decisions import PublicCase, batch_request
from quanthus.sentiment.evaluation_market import BJT, DailyClose, freeze_references
from quanthus.sentiment.evaluation_r1 import (
    NO_DIRECTION,
    brief_rows,
    entry_request,
    joint_direction,
    judgment_request,
    materiality_level,
)


def test_joint_request_has_object_direction_pairs_and_conditional_confidence():
    request = batch_request("model", (PublicCase("news", "text"),))
    merged = judgment_request(request)
    assert merged.input == request.input
    assert [q.name for q in merged.questions] == [
        "c000.is_substantive_new_shock",
        "c000.source_certainty",
        "c000.impact_scope",
        "c000.impact_horizon",
        "c000.target_direction",
    ]
    merged.validate()
    chosen = joint_direction(
        ChoiceAnswer(
            "SOLAR__HEADWIND",
            0.3,
            (("SOLAR__HEADWIND", 0.3), ("SOLAR__TAILWIND", 0.1)),
        )
    )
    assert (chosen.instrument, chosen.direction, chosen.confidence) == (
        "515790",
        "HEADWIND",
        Decimal(".75"),
    )
    assert joint_direction(ChoiceAnswer(NO_DIRECTION, 0.8, ())).direction is None


def test_brief_ranks_latest_matter_before_limit_and_preserves_split():
    def card(matter, id_, *, level=2, confidence=".9", cutoff="08:00", side="TAILWIND"):
        return dict(
            result_date="2026-11-25",
            matter=matter,
            id=id_,
            ordinal=level,
            direction_confidence=confidence,
            cutoff=cutoff,
            business_direction=side,
        )

    rows = [card(f"m{i}", str(i)) for i in range(7)]
    rows += [
        card("z", "highest", level=3, confidence=".6"),
        card("m0", "superseding", level=1, confidence=".99", cutoff="09:05"),
        card("m1", "contrary", level=2, confidence=".95", side="HEADWIND"),
    ]
    selected = brief_rows(rows)
    assert [r["matter"] for r in selected] == ["z", "m2", "m3", "m4", "m5"]
    # A same-window conflict is recorded on the merged card when slots allow it.
    only_one = brief_rows([row for row in rows if row["matter"] == "m1"])
    assert only_one[0]["business_direction"] == "CHAIN_SPLIT"


def test_diagnostic_1530_reference_uses_prior_session_only(tmp_path):
    previous, signal, result = (date(2026, 11, day) for day in (23, 24, 25))
    closes = [
        DailyClose(code, day, value, datetime(2026, 11, 30, tzinfo=BJT))
        for code, values in (("000300.SH", (100, 102, 50)), ("512480", (100, 98, 150)))
        for day, value in zip((previous, signal, result), map(Decimal, values), strict=True)
    ]
    actual, diagnostic = tmp_path / "actual.json", tmp_path / "diag.json"
    freeze_references(actual, (previous, signal, result), closes, (signal,))
    freeze_references(
        diagnostic, (previous, signal, result), closes, (signal,), close_known_at=time(15, 30)
    )
    assert all(row["last_own_session"] is None for row in json.loads(actual.read_bytes())["rows"])
    rows = json.loads(diagnostic.read_bytes())["rows"]
    assert {r["last_own_session"] for r in rows if r["object"] == "512480"} == {"HEADWIND"}
    assert {r["last_market_session"] for r in rows} == {"TAILWIND"}


def test_entry_keeps_one_slot_and_modal_probability_with_lower_tie():
    request = batch_request("model", (PublicCase("news", "text"),))
    entry = entry_request(request)
    entry.validate()
    assert entry.input == request.input
    assert [atom.name for atom in entry.questions] == ["c000.market_materiality_level"]
    assert materiality_level((("无", 0, 0.0), ("低", 1, 0.4), ("中", 2, 0.4), ("高", 3, 0.2))) == 1
    with pytest.raises(ValueError, match="R1_REQUIRES_ONE_EVIDENCE_SLOT"):
        entry_request(batch_request("model", (PublicCase("news", "a"), PublicCase("news", "b"))))
