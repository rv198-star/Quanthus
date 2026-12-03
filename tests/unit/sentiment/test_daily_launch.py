from importlib.util import module_from_spec, spec_from_file_location
from datetime import timedelta, timezone
from pathlib import Path

MODULE = Path(__file__).parents[3] / "config/sentiment/daily-eval/launch.py"
spec = spec_from_file_location("daily_launch", MODULE)
launch = module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(launch)
BJT = timezone(timedelta(hours=8))


def test_window_open_prefers_next_result_day():
    active = [
        {"previous_session": "2026-11-30", "result_date": "2026-12-01"},
        {"previous_session": "2026-12-01", "result_date": "2026-12-02"},
    ]
    assert launch.select_session(active, "2026-12-01")["result_date"] == "2026-12-02"


def test_before_next_window_keeps_earlier_result_day():
    active = [{"previous_session": "2026-11-30", "result_date": "2026-12-01"}]
    assert launch.select_session(active, "2026-12-01")["result_date"] == "2026-12-01"


def test_result_day_catchup_is_due_after_0800(tmp_path):
    row = {"previous_session": "2026-12-02", "result_date": "2026-12-03"}
    before = launch.datetime(2026, 12, 3, 7, 59, tzinfo=BJT)
    after = launch.datetime(2026, 12, 3, 8, 1, tzinfo=BJT)
    assert not launch.result_day_catchup_due(tmp_path, row, before)
    assert launch.result_day_catchup_due(tmp_path, row, after)
    after_grace = launch.datetime(2026, 12, 3, 8, 11, tzinfo=BJT)
    assert not launch.result_day_catchup_due(tmp_path, row, after_grace)


def test_result_day_catchup_clears_after_boundary_slot(tmp_path):
    control = tmp_path / "control"
    control.mkdir()
    (control / "2026-12-03.json").write_text(
        '{"slots": {"0800": {"end_inclusive": "2026-12-03T08:00:00+08:00"}}}'
    )
    row = {"previous_session": "2026-12-02", "result_date": "2026-12-03"}
    now = launch.datetime(2026, 12, 3, 8, 1, tzinfo=BJT)
    assert not launch.result_day_catchup_due(tmp_path, row, now)


def test_initial_result_day_is_skipped_before_0800():
    assert launch.should_skip_initial_prewindow(
        launch.time(6, 15), "2026-12-01", "2026-12-01"
    )
    assert not launch.should_skip_initial_prewindow(
        launch.time(6, 15), "2026-12-02", "2026-12-01"
    )


def test_initial_result_day_seal_is_skipped():
    assert launch.should_skip_initial_seal("seal", "2026-12-01", "2026-12-01")
    assert not launch.should_skip_initial_seal("seal", "2026-12-02", "2026-12-01")
    assert not launch.should_skip_initial_seal("rolling", "2026-12-01", "2026-12-01")
