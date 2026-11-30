from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

MODULE = Path(__file__).parents[3] / "config/sentiment/daily-eval/late_window_observer.py"
spec = spec_from_file_location("late_window_observer", MODULE)
observer = module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(observer)


def test_first_seen_and_unique_cards():
    assert observer._first_seen(
        {"first_seen_at": "2026-12-01T08:10:00+08:00"}
    ) == datetime.fromisoformat("2026-12-01T08:10:00+08:00")
    cards = observer._unique_cards(
        [
            {"cards": [{"source_id": "s", "id": "1", "revision": "a", "status": "old"}]},
            {"cards": [{"source_id": "s", "id": "1", "revision": "a", "status": "new"}]},
        ]
    )
    assert cards[("s", "1", "a")]["status"] == "new"


def test_pending_counts_are_documented():
    assert "MODEL_PENDING_756" in observer.PENDING
    assert observer._clock("2026-12-01T08:00:00+08:00").utcoffset()
