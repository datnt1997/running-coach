"""Segments and strides in a Plan edit: parsing, what counts as a change, what the rules ignore (#66)."""
from datetime import date

import pytest

from app.agent.plan_edits import parse_proposal, plan_days, workout
from app.agent.validation import check_plan_edit

T_SESSION = [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 6.0}]
AVAILABILITY = [
    {"day": d, "slots": 1, "maxKm": None, "qualityAllowed": d != "Wed"}
    for d in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
]
GOAL = {"distance": "half_marathon", "target_time": 6900, "race_date": date(2027, 3, 7), "weekly_availability": AVAILABILITY}


def _check(current_week, proposed_week):
    return check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=GOAL, today=date(2026, 12, 7),
        current={1: current_week}, proposed={1: proposed_week}, weekly_volumes={1: 60.0},
    )


def _proposal(**day):
    return {"weeks": [{"week_number": 1, "workouts": [{"day": d, "type": "easy", "distance_km": 5, **w}
                                                      for d, w in day.items()]}]}


def test_a_proposal_keeps_a_days_segments_and_strides():
    days = parse_proposal(_proposal(Thu={"type": "tempo", "distance_km": 8, "segments": T_SESSION, "strides": False}))
    (w,) = days[1]["Thu"]
    assert w["segments"] == T_SESSION and w["strides"] is False


def test_a_proposal_whose_segments_do_not_add_up_does_not_parse():
    with pytest.raises(ValueError, match="add up"):
        parse_proposal(_proposal(Thu={"type": "tempo", "distance_km": 8, "segments": [{"intensity": "T", "km": 5}]}))


def test_a_stored_workout_row_carries_its_segments_and_strides_into_the_plan():
    rows = [{"week_number": 1, "day_of_week": "Thu", "workout_type": "tempo", "distance_km": 8, "pace_zone": "Z3",
             "notes": None, "segments": T_SESSION, "strides": False},
            {"week_number": 1, "day_of_week": "Fri", "workout_type": "easy", "distance_km": 5, "pace_zone": "Z2",
             "notes": None, "segments": None, "strides": True}]
    days = plan_days(rows)[1]
    assert days["Thu"][0]["segments"] == T_SESSION and days["Thu"][0]["strides"] is False
    assert days["Fri"][0]["segments"] is None and days["Fri"][0]["strides"] is True


def test_a_day_whose_segments_change_counts_as_changed():
    before = [workout("tempo", 8, "Z3", segments=T_SESSION, strides=False)]
    after = [workout("tempo", 8, "Z3", segments=[{"intensity": "E", "km": 4.0}, {"intensity": "T", "km": 4.0}])]
    result = _check({"Thu": before}, {"Thu": after})
    assert [c["day"] for c in result["changes"]] == ["Thu"]


def test_a_day_whose_strides_change_counts_as_changed():
    result = _check({"Thu": [workout("easy", 5, "Z2", strides=False)]}, {"Thu": [workout("easy", 5, "Z2", strides=True)]})
    assert [c["day"] for c in result["changes"]] == ["Thu"]
    assert result["reasons"] == []


def test_an_unchanged_day_keeps_its_stored_segments_and_strides_when_the_proposal_leaves_them_out():
    before = {"Thu": [workout("tempo", 8, "Z3", segments=T_SESSION, strides=False)],
              "Fri": [workout("easy", 5, "Z2", strides=True)],
              "Sat": [workout("easy", 6, "Z2")]}
    after = {"Thu": [workout("tempo", 8, "Z3")], "Fri": [workout("easy", 5, "Z2")], "Sat": [workout("easy", 4, "Z2")]}
    result = _check(before, after)
    assert [c["day"] for c in result["changes"]] == ["Sat"]


def test_a_moved_run_keeps_its_segments_only_when_the_proposal_gives_them():
    before = {"Thu": [workout("tempo", 8, "Z3", segments=T_SESSION)], "Fri": []}
    after = {"Thu": [], "Fri": [workout("tempo", 8, "Z3", segments=T_SESSION)]}
    result = _check(before, after)
    (fri,) = [c for c in result["changes"] if c["day"] == "Fri"]
    assert fri["after"][0]["segments"] == T_SESSION


def test_an_easy_run_with_strides_passes_on_a_day_that_forbids_quality_workouts():
    result = _check({"Wed": [workout("easy", 5, "Z2")]}, {"Wed": [workout("easy", 5, "Z2", strides=True)]})
    assert result["reasons"] == [] and len(result["changes"]) == 1


def test_a_plan_without_segments_accepts_an_edit_to_an_easy_run():
    before = {"Thu": [workout("tempo", 8, "Z3")], "Sat": [workout("easy", 6, "Z2")]}
    after = {"Thu": [workout("tempo", 8, "Z3")], "Sat": [workout("easy", 4, "Z2")]}
    result = _check(before, after)
    assert result["reasons"] == [] and [c["day"] for c in result["changes"]] == ["Sat"]
