from datetime import date, datetime

from quanthus.sentiment.evaluation_b2 import evaluate_entries, receipt_window
from quanthus.sentiment.evaluation_market import BJT


def test_receipt_after_preopen_rolls_to_next_result_session():
    fri, mon, tue = (date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1))
    calendar = (fri, mon, tue)
    signal, result, cutoff = receipt_window(datetime(2026, 11, 30, 8, 30, tzinfo=BJT), calendar)
    assert (signal, result) == (fri, mon)
    assert cutoff == datetime(2026, 11, 30, 9, 5, tzinfo=BJT)
    signal, result, cutoff = receipt_window(datetime(2026, 11, 30, 9, 6, tzinfo=BJT), calendar)
    assert (signal, result) == (mon, tue)
    assert cutoff == datetime(2026, 11, 30, 22, 30, tzinfo=BJT)


def test_base_weights_exclude_enrichment_and_report_missing_answers():
    rows = [
        dict(id="1", layer="A", keyword=True, binary=0.6, ordinal=2),
        dict(id="2", layer="B", keyword=False, binary=None, ordinal=None),
        dict(id="3", layer="B", keyword=False, binary=0.1, ordinal=0),
        dict(id="4", layer="B", keyword=False, binary=0.6, ordinal=2),
    ]
    labels = {
        "1": dict(layer="A", label="SHOULD_FILTER", matter="b1", set="base"),
        "2": dict(layer="B", label="SHOULD_FILTER", matter="b2", set="base"),
        "3": dict(layer="B", label="MUST_JUDGE", matter="M4", set="enrichment"),
        "4": dict(layer="B", label="MUST_JUDGE", matter="M6", set="enrichment"),
    }
    stats = evaluate_entries(rows, labels)
    binary = stats["rules"]["binary"]
    assert binary["base_should_filter"]["missing"] == 1
    assert binary["base_should_filter"]["pass_rate_all"] == 0.5
    assert binary["base_should_filter"]["pass_rate_answered"] == 1
    assert binary["weighted_false_pass_full_package_share"] == 0.25
    assert binary["must_excluding_r2_M4_M5"]["passed_matters"] == 1
