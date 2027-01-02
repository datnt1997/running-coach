import pytest

from datetime import date
from uuid import uuid4

from app.models.plan import PlannedWorkout
from app.models.run import Run
from app import config, i18n
from app.agent.run_comment import build_comment_messages
from app.agent.prompt import (
    build_messages,
    build_weekly_summary_messages,
)
from app.models.goal import GoalRequest
from tests.availability import week_with_days


def test_default_language_is_vietnamese():
    assert i18n.get_language() == "vi"


def test_unknown_language_raises(monkeypatch):
    monkeypatch.setattr(config, "APP_LANGUAGE", "xx")
    with pytest.raises(ValueError):
        i18n.get_language()
    with pytest.raises(RuntimeError, match="APP_LANGUAGE"):
        config.validate_config()


def test_language_instruction_names_language():
    assert "Vietnamese" in i18n.language_instruction()


def test_plan_prompt_has_instruction():
    goal = GoalRequest(
        distance="half_marathon", target_time="1:55:00", race_date="2030-01-01",
        vdot=40.0, weekly_km=40, longest_run_km=18, weekly_availability=week_with_days(4),
    )
    assert i18n.language_instruction() in build_messages(goal)[0]["content"]


def test_weekly_summary_prompt_has_instruction():
    messages = build_weekly_summary_messages(1, [])
    assert i18n.language_instruction() in messages[0]["content"]


def _planned(workout_type, distance_km, pace_zone):
    return PlannedWorkout(id=uuid4(), date=date(2026, 3, 1), workout_type=workout_type, distance_km=distance_km,
                          pace_zone=pace_zone, week_number=1, phase="base")


def test_run_comment_prompt_has_instruction():
    run = Run(id=1, day=date(2026, 3, 1), distance_m=5000, moving_s=1800, average_heartrate=None)

    messages = build_comment_messages(run, [], _planned("easy", 5, "Z2"), None, None, None, None)
    assert i18n.language_instruction() in messages[0]["content"]


def _analysis_text(profile):
    run = Run(id=1, day=date(2026, 3, 1), distance_m=8000, moving_s=2400, average_heartrate=168)

    return "\n".join(
        m["content"] for m in build_comment_messages(run, [], _planned("tempo", 8, "T"), profile, None, None, None)
    )


def test_run_comment_prompt_includes_lactate_threshold_when_set():
    text = _analysis_text({"max_hr": 190, "resting_hr": 50, "lactate_threshold_hr": 171})
    assert "171" in text and "lactate" in text.lower()


def test_run_comment_prompt_omits_lactate_threshold_when_unset():
    for profile in (None, {"max_hr": 190, "resting_hr": 50}, {"lactate_threshold_hr": None}):
        assert "lactate" not in _analysis_text(profile).lower()


def test_adherence_codes_are_given_in_the_runners_words():
    from app.i18n import adherence_text

    assert adherence_text("too_slow", "below_prescribed", "underloaded") == (
        "Mức tuân thủ: pace quá chậm, nhịp tim thấp hơn mức chỉ định, khối lượng thiếu tải")
    assert adherence_text(None, "unavailable", "on_target") == (
        "Mức tuân thủ: pace không có dữ liệu, nhịp tim không có dữ liệu, khối lượng đúng mục tiêu")
    assert "xyz" in adherence_text("xyz", None, None)  # a value that is no known code stays as stored
