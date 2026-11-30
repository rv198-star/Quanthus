from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

MODULE = Path(__file__).parents[3] / "config/sentiment/daily-eval/launch.py"
spec = spec_from_file_location("daily_launch", MODULE)
launch = module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(launch)


def test_window_open_prefers_next_result_day():
    active = [
        {"previous_session": "2026-11-30", "result_date": "2026-12-01"},
        {"previous_session": "2026-12-01", "result_date": "2026-12-02"},
    ]
    assert launch.select_session(active, "2026-12-01")["result_date"] == "2026-12-02"


def test_before_next_window_keeps_earlier_result_day():
    active = [{"previous_session": "2026-11-30", "result_date": "2026-12-01"}]
    assert launch.select_session(active, "2026-12-01")["result_date"] == "2026-12-01"
