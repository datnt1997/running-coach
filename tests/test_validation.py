from datetime import date, timedelta

import pytest

from app.agent.validation import GoalOutOfScopeError, long_run_limit_km, long_run_pace_sec_per_km, validate_goal
from app.models.goal import GoalRequest


@pytest.mark.parametrize("week_km,easy_pace,limit", [
    (45, None, 13.5),   # under 64 km: 30%
    (66, None, 16.5),   # 64 km or more: 25% (research R2 worked case)
    (100, 400, 22.5),   # 150 minutes at 6:40/km comes before 25 km
])
def test_long_run_limit(week_km, easy_pace, limit):
    assert long_run_limit_km(week_km, easy_pace) == limit


def test_the_150_minute_cap_uses_the_fast_end_of_e_pace_plus_20_seconds():
    # VDOT 40: E is 5:55-6:38/km, so 6:15/km; 150 minutes is 24.0 km, not 22.6 km at the slow end.
    assert long_run_pace_sec_per_km(40) == 375
    assert long_run_limit_km(120, long_run_pace_sec_per_km(40)) == 24.0
    assert long_run_pace_sec_per_km(None) is None
from tests.availability import week_with_days


# Fixed reference date so the lead-time boundary cases are deterministic.
TODAY = date(2026, 1, 1)


def _goal(distance: str, target_time: str, race_date: date) -> GoalRequest:
    return GoalRequest(
        distance=distance,
        target_time=target_time,
        race_date=race_date,
        vdot=40.0,
        weekly_km=40,
        longest_run_km=18,
        weekly_availability=week_with_days(4),
        injury_history=None,
    )


def _race_date(weeks: int = 16, extra_days: int = 0) -> date:
    return TODAY + timedelta(weeks=weeks, days=extra_days)


# --- Half marathon target-time bounds -------------------------------------

def test_hm_at_exactly_bound_accepted():
    goal = _goal("half_marathon", "1:44:00", _race_date())
    validate_goal(goal, today=TODAY)  # should not raise


def test_hm_one_second_slower_accepted():
    goal = _goal("half_marathon", "1:44:01", _race_date())
    validate_goal(goal, today=TODAY)  # should not raise


def test_hm_one_second_faster_rejected():
    goal = _goal("half_marathon", "1:43:59", _race_date())
    with pytest.raises(GoalOutOfScopeError):
        validate_goal(goal, today=TODAY)


# --- Full marathon target-time bounds -------------------------------------

def test_fm_at_exactly_bound_accepted():
    goal = _goal("full_marathon", "3:59:00", _race_date(weeks=20))
    validate_goal(goal, today=TODAY)  # should not raise


def test_fm_one_second_faster_rejected():
    goal = _goal("full_marathon", "3:58:59", _race_date(weeks=20))
    with pytest.raises(GoalOutOfScopeError):
        validate_goal(goal, today=TODAY)


# --- Race-date lead-time bounds -------------------------------------------

def test_race_date_exactly_6_weeks_accepted():
    goal = _goal("half_marathon", "1:55:00", _race_date(weeks=6))
    validate_goal(goal, today=TODAY)  # should not raise


def test_race_date_5_weeks_6_days_rejected():
    goal = _goal("half_marathon", "1:55:00", _race_date(weeks=5, extra_days=6))
    with pytest.raises(GoalOutOfScopeError):
        validate_goal(goal, today=TODAY)


@pytest.mark.parametrize("week_km,pace,limit", [
    (55, None, 13.8),   # a half marathon: 25% of any week (Daniels, chapter 13)
    (65, None, 16.2),
    (100, 373, 19.3),   # 120 minutes at 6:13/km comes before 25 km
])
def test_half_marathon_long_run_limit(week_km, pace, limit):
    assert long_run_limit_km(week_km, pace, "half_marathon") == limit


def test_the_race_is_not_a_long_run():
    from app.agent.validation import _longest
    days = {"Sat": [{"type": "easy", "distanceKm": 4.0}], "Sun": [{"type": "race", "distanceKm": 21.1}]}
    assert _longest(days) == 4.0


def test_week_detailing_accepts_the_race_over_the_long_run_limit():
    from app.agent.week_detail import parse_week_details

    def args(day_type):
        return {"weeks": [{"week_number": 7, "workouts": [
            {"day": "Sun", "type": day_type, "distance_km": 21.1, "pace_zone": "M", "notes": "",
             "segments": [{"intensity": "M", "km": 21.1}]},
        ]}]}
    week = {"week_number": 7, "phase": "taper", "weekly_volume_km": 50.3, "long_run_limit_km": 7.3, "kind": "race"}
    assert parse_week_details(args("race"), [week], 40.2)[7][0].distance_km == 21.1
    with pytest.raises(ValueError):
        parse_week_details(args("long"), [week], 40.2)


@pytest.mark.parametrize("week_km,longest,limit", [
    (44.2, None, 11.1),    # no history: 25% of a half marathon week
    (44.2, 8, 11.1),       # a longest run under the share changes nothing
    (44.2, 14, 14.0),      # already run 14 km: may run it again (32% of the week, within 35%)
    (44.2, 21, 15.5),      # run 21 km: up to 35% of the week
    (30, 21, 10.5),        # a small week keeps the share cap
])
def test_a_long_recent_run_raises_the_half_marathon_limit_up_to_35_percent_of_the_week(week_km, longest, limit):
    assert long_run_limit_km(week_km, None, "half_marathon", longest) == limit


def test_the_minutes_cap_still_holds_for_an_experienced_runner():
    # 120 minutes at 6:13/km is 19.3 km, below 35% of a 70 km week (24.5 km)
    assert long_run_limit_km(70, 373, "half_marathon", 30) == 19.3
