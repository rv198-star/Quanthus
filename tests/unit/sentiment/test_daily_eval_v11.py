from datetime import date, datetime, timedelta
from decimal import Decimal

from quanthus.sentiment.daily_contract import (
    interval_ends,
    matter_evidence,
    matters,
    stage_status,
    unique_documents,
    verified_publication,
)
from quanthus.sentiment.daily_eval import VERSIONS, Day, seal
from quanthus.sentiment.daily_score import paired, references, select
from quanthus.sentiment.evaluation_market import BENCHMARK, BJT, DailyClose


def test_final_receipt_records_late_publication_and_keeps_empty_distinct(tmp_path):
    day = Day(date(2026, 11, 30), date(2026, 12, 1))
    start, split = day.bounds("day")
    receipt = seal(
        tmp_path,
        day,
        dict.fromkeys(VERSIONS, "pin"),
        {
            "20261130T0900": {
                "items": [],
                "source_window": [start.isoformat(), (start + timedelta(hours=1)).isoformat()],
            }
        },
        "pin",
    )
    assert verified_publication(tmp_path)["status"] == (
        "ON_TIME" if datetime.now(BJT) < day.opening else "LATE"
    )
    assert receipt["slots"]["20261130T0900"]["status"] == "EMPTY"
    assert receipt["missing_windows"][0][0] == (start + timedelta(hours=1)).isoformat()
    ends = interval_ends(start, split, day.bounds("night")[1])
    assert len(ends) == 25 and split in ends
    weekend = Day(date(2026, 12, 4), date(2026, 12, 7))
    a, b = weekend.bounds("day")
    _, c = weekend.bounds("night")
    assert len(interval_ends(a, b, c)) == 73


def test_group_same_book_exact_document_and_leave_ambiguous_unmatched():
    def row(id_, title, text):
        return {
            "first_seen": "2026-11-30T08:45:00+08:00",
            "matter_evidence": matter_evidence(
                {"id": id_, "source_id": "sina", "title": title, "content": text}
            ),
        }

    items = {
        "01": row("one", "某交易所公布国债期货新规则公告", "《国债期货交易管理办法修订稿》"),
        "02": row("two", "发布新版规则", "根据《国债期货交易管理办法修订稿》"),
        "03": row("one", "第二版", "修改说明"),
        "04": row("three", "某交易所公布国债期货新规则公告", "《另一份完全不同的监管文件》"),
        "05": row("four", "某交易所公布国债期货新规则公告", "细则内容"),
    }
    assert matters(items) == {"01": "01", "02": "01", "03": "01", "04": "04", "05": "05"}
    assert matters(dict(reversed(list(items.items())))) == matters(items)
    assert stage_status([]) == "UNDISPATCHED"
    assert stage_status([{"state": "DecisionTimeoutError"}]) == "TIMEOUT"
    assert stage_status([{"state": "DecisionHttpError"}]) == "FAILED"
    assert stage_status([{"state": "DecisionTimeoutError"}, {"state": "answer"}]) == "ANSWERED"


def test_actual_reference_uses_close_versions_visible_at_common_cutoff():
    calendar = [date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1)]
    first, prior, previous, result = calendar
    etf = "512480"
    cutoff = datetime(2026, 12, 1, 9, 25, tzinfo=BJT)
    closes = [
        DailyClose(
            code,
            day,
            Decimal(px),
            datetime.combine(day, datetime.min.time(), BJT) + timedelta(hours=18),
        )
        for code, entries in (
            (BENCHMARK, [(first, "100"), (prior, "102"), (previous, "105")]),
            (etf, [(first, "100"), (prior, "101")]),
        )
        for day, px in entries
    ]
    closes.extend(
        [
            DailyClose(etf, previous, Decimal("108"), cutoff),
            DailyClose(etf, result, Decimal("120"), cutoff + timedelta(hours=6)),
        ]
    )
    ref = references(closes, calendar, previous, cutoff, False)
    assert ref[etf]["last_own_session"] == "HEADWIND"
    assert ref[etf]["last_market_session"] == "TAILWIND"
    assert (
        references(closes, calendar, previous, cutoff, True)[etf]["last_own_session"] == "TAILWIND"
    )


def test_selection_applies_minimum_support_then_paired_tie_break_and_leave_one_out():
    sessions = [date(2026, 12, day).isoformat() for day in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14)]
    rows = [
        {
            "result_date": day,
            "object": asset,
            "actual": "HEADWIND",
            "always_tailwind": "TAILWIND",
            "last_own_session": None,
            "last_market_session": None,
            VERSIONS[0]: "TAILWIND",
            VERSIONS[1]: "HEADWIND",
            VERSIONS[2]: "HEADWIND",
        }
        for day in sessions
        for asset in (BENCHMARK, "512480", "512400")
    ]
    result = select(rows, sessions)
    assert result["selected"] == VERSIONS[1]
    assert len(result["comparisons"][VERSIONS[1]]["leave_one_out"]) == 10
    assert result["candidate_ranking"]["average_difference"] == "0"
    index_only = [r for r in rows if r["object"] == BENCHMARK]
    assert select(index_only, sessions)["selected"] == VERSIONS[0]
    assert paired(index_only, VERSIONS[1], VERSIONS[0])["status"] == "INSUFFICIENT"
    # Two dates with unequal row counts have identical weight.
    unequal = [rows[0], *[dict(r, actual="TAILWIND") for r in rows[3:6]]]
    assert paired(unequal, VERSIONS[1], VERSIONS[0])["average_difference"] == "0"


def test_whole_recovery_keeps_the_first_admitted_source_version():
    def item(id_, version):
        return {"key": version, "matter_evidence": {"document": ["sina", id_]}}

    slots = {
        "recovery_day": {
            "source_window": ["a", "z"],
            "items": [item("1", "changed"), item("2", "new")],
        },
        "early": {"source_window": ["a", "b"], "items": [item("1", "original")]},
    }
    picked = unique_documents(slots)
    assert [row["key"] for row in picked["early"]["items"]] == ["original"]
    assert [row["key"] for row in picked["recovery_day"]["items"]] == ["new"]
    assert picked["recovery_day"]["supplied_count"] == 2
