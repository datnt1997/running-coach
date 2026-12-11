"""Intensity limits in a Plan edit and in a generated Plan (#67): M, T, I, R per session, I bout length."""
import logging
from datetime import date

import pytest

from app.agent.plan_edits import EDIT_SYSTEM_PROMPT, build_edit_messages, workout
from app.agent.validation import check_plan_edit, longest_i_bout_km

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
AVAILABILITY = [{"day": d, "slots": 1, "maxKm": None, "qualityAllowed": d != "Wed"} for d in DAYS]
VDOT = 40.0


def _goal(vdot=VDOT):
    return {"distance": "half_marathon", "target_time": 6900, "race_date": date(2027, 3, 7),
            "weekly_availability": AVAILABILITY, "vdot": vdot}


def _segs(*pairs):
    return [{"intensity": i, "km": km} for i, km in pairs]


def _session(kind, *pairs):
    return workout(kind, sum(km for _, km in pairs), "Z3", segments=_segs(*pairs))


def _check(volume, after, day="Thu", vdot=VDOT):
    """Week 1 with weekly volume `volume`: `day` held a short tempo, the edit replaces it with `after`."""
    current = {day: [_session("tempo", ("E", 1), ("T", 1))]}
    return check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=_goal(vdot), today=date(2026, 12, 7),
        current={1: current}, proposed={1: {day: after}}, weekly_volumes={1: float(volume)},
    )


def _codes(result):
    return [r["code"] for r in result["reasons"]]


# (kind, intensity, weekly volume, km at the limit, km above it, code): the limits of the issue's table.
LIMITS = [
    ("marathon_pace", "M", 100, 20.0, 20.5, "limit_m"),   # 20% of 100
    ("marathon_pace", "M", 200, 29.0, 29.5, "limit_m"),   # the 29 km cap beats 20% of 200
    ("tempo", "T", 50, 5.0, 5.5, "limit_t"),              # 10%
    ("tempo", "T", 150, 15.0, 15.5, "limit_t"),           # no km cap
    ("interval", "I", 100, 8.0, 8.5, "limit_i"),          # 8%
    ("interval", "I", 200, 10.0, 10.5, "limit_i"),        # the 10 km cap beats 8% of 200
    ("repetition", "R", 100, 5.0, 5.5, "limit_r"),        # 5%
    ("repetition", "R", 200, 8.0, 8.5, "limit_r"),        # the 8 km cap beats 5% of 200
]


@pytest.mark.parametrize("kind,intensity,volume,at,above,code", LIMITS)
def test_a_session_at_its_intensity_limit_passes_and_above_it_is_rejected(kind, intensity, volume, at, above, code):
    def session(km):
        if intensity in "IR":  # short bouts with E jogs between: only the session total matters here
            parts = []
            for _ in range(10):
                parts += [(intensity, round(km / 10, 3)), ("E", 0.1)]
            return _session(kind, ("E", 1.0), *parts)
        return _session(kind, ("E", 1.0), (intensity, km))

    assert _check(volume, [session(at)])["reasons"] == []
    result = _check(volume, [session(above)])
    assert _codes(result) == [code]
    params = result["reasons"][0]["params"]
    assert params["limit"] == at and params["km"] == above


def test_five_point_nine_km_of_tempo_is_rejected_in_a_40_km_week_and_four_passes():
    assert _codes(_check(40, [_session("tempo", ("E", 1), ("T", 5.9))])) == ["limit_t"]
    assert _check(40, [_session("tempo", ("E", 1), ("T", 4.0))])["reasons"] == []


def test_the_limit_is_not_rounded_up_before_the_tolerance_is_added():
    # 10% of 47.9 km is 4.79 km (shown as 4.8): 4.85 km is above it by more than the rounding slack
    result = _check(47.9, [_session("tempo", ("E", 1), ("T", 4.85))])
    assert _codes(result) == ["limit_t"]
    assert result["reasons"][0]["params"]["limit"] == 4.8
    assert _check(47.9, [_session("tempo", ("E", 1), ("T", 4.8))])["reasons"] == []
    assert _check(48, [_session("tempo", ("E", 1), ("T", 4.8))])["reasons"] == []


def test_six_km_of_tempo_passes_in_a_60_km_week():
    assert _check(60, [_session("tempo", ("E", 1), ("T", 6.0))])["reasons"] == []


def test_only_the_tempo_distance_counts_not_the_warm_up_and_cool_down():
    assert _check(48, [_session("tempo", ("E", 2.0), ("T", 4.8))])["reasons"] == []
    assert _codes(_check(48, [_session("tempo", ("E", 2.0), ("T", 6.0))])) == ["limit_t"]


def test_the_limits_count_per_session_so_two_sessions_each_at_the_limit_pass():
    result = check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=_goal(), today=date(2026, 12, 7),
        current={1: {"Tue": [workout("easy", 5, "Z2")], "Thu": [workout("easy", 5, "Z2")]}},
        proposed={1: {"Tue": [_session("tempo", ("E", 1), ("T", 4.0))], "Thu": [_session("tempo", ("E", 1), ("T", 4.0))]}},
        weekly_volumes={1: 40.0},
    )
    assert "limit_t" not in _codes(result)


def test_a_changed_tempo_without_segments_is_rejected():
    result = _check(48, [workout("tempo", 8, "Z3")])
    assert _codes(result) == ["segments_missing"]
    assert result["reasons"][0]["params"] == {"week": 1, "day": "Thu", "type": "tempo"}


def test_an_easy_run_without_segments_is_fine():
    assert _check(48, [workout("easy", 6, "Z2")])["reasons"] == []


def test_an_easy_run_with_a_tempo_segment_counts_as_quality_on_a_day_that_forbids_it():
    run = workout("easy", 8, "Z2", segments=_segs(("E", 2), ("T", 4), ("E", 2)))
    assert "quality_not_allowed" in _codes(_check(60, [run], day="Wed"))


def test_an_easy_run_with_a_tempo_segment_is_an_added_quality_workout():
    tempo = _session("tempo", ("E", 1), ("T", 4))
    before = {"Tue": [tempo], "Thu": [workout("easy", 8, "Z2", segments=_segs(("E", 8)))]}
    after = {"Tue": [tempo], "Thu": [workout("easy", 8, "Z2", segments=_segs(("E", 2), ("T", 4), ("E", 2)))]}
    result = check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=_goal(), today=date(2026, 12, 7),
        current={1: before}, proposed={1: after}, weekly_volumes={1: 60.0},
    )
    assert _codes(result) == ["quality_added"]


def test_an_unchanged_day_is_not_checked_again_and_a_plan_without_segments_keeps_its_days():
    over = _session("tempo", ("E", 1), ("T", 12))  # stored over the limit
    old = workout("tempo", 8, "Z3")                # stored by an older version, no segments
    result = check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=_goal(), today=date(2026, 12, 7),
        current={1: {"Tue": [over], "Thu": [old], "Sat": [workout("easy", 5, "Z2")]}},
        proposed={1: {"Tue": [over], "Thu": [old], "Sat": [workout("easy", 4, "Z2")]}},
        weekly_volumes={1: 40.0},
    )
    assert result["reasons"] == [] and [c["day"] for c in result["changes"]] == ["Sat"]


def test_a_limit_is_never_excused_by_the_one_off_override():
    result = check_plan_edit(
        start_date=date(2026, 12, 7), total_weeks=2, goal=_goal(), today=date(2026, 12, 7),
        current={1: {"Wed": [workout("easy", 5, "Z2")]}},
        proposed={1: {"Wed": [_session("tempo", ("E", 1), ("T", 6))]}},
        weekly_volumes={1: 40.0}, override={"week_number": 1, "day": "Wed"},
    )
    assert "limit_t" in _codes(result)


# I bout length: 5 minutes at the I pace of VDOT 40 (282 s/km, from training_paces).

def test_the_longest_i_bout_at_vdot_40_is_five_minutes_at_i_pace():
    assert longest_i_bout_km(40) == pytest.approx(300 / 282, abs=0.001)
    assert longest_i_bout_km(None) is None


def test_a_one_km_i_bout_passes_at_vdot_40():
    assert _check(60, [_session("interval", ("E", 2), ("I", 1.0), ("E", 0.5), ("I", 1.0), ("E", 2))])["reasons"] == []


def test_a_one_point_two_km_i_bout_is_rejected():
    result = _check(60, [_session("interval", ("E", 2), ("I", 1.2), ("E", 2))])
    assert _codes(result) == ["i_bout"]
    assert result["reasons"][0]["params"]["km"] == 1.2 and result["reasons"][0]["params"]["limit"] == 1.1


def test_adjacent_i_segments_count_as_one_bout():
    result = _check(60, [_session("interval", ("E", 2), ("I", 0.6), ("I", 0.6), ("E", 2))])
    assert _codes(result) == ["i_bout"]


def test_i_bout_length_is_not_checked_without_a_vdot():
    assert _check(60, [_session("interval", ("E", 2), ("I", 1.2), ("E", 2))], vdot=None)["reasons"] == []


# The edit prompt states the limits and the longest I bout.

def test_the_edit_prompt_gives_the_longest_i_bout_and_states_the_limits():
    plan = {"start_date": date(2026, 12, 7), "total_weeks": 2}
    messages = build_edit_messages(
        request="x", runner_message="x", goal=_goal(), plan=plan, days={1: {"Mon": [workout("easy", 5, "Z2")]}},
        today=date(2026, 12, 7), locked_days=set(), weekly_volumes={1: 40.0}, long_run_pace_sec_per_km=375,
    )
    user = messages[1]["content"]
    assert "Longest I bout 1.1 km" in user  # 5 minutes at 4:42/km
    for text in ("M up to 8.0 km", "T up to 4.0 km", "I up to 3.2 km", "R up to 2.0 km"):
        assert text in user
    for text in ("10% of Weekly volume", "20% of Weekly volume and 29 km", "8% of Weekly volume and 10 km",
                 "5% of Weekly volume and 8 km"):
        assert text in EDIT_SYSTEM_PROMPT


# Generated Plans: a breach is logged, never refused.

async def test_a_generated_plan_that_breaks_a_limit_is_saved_and_the_breach_logged(client, caplog):
    from tests.test_goal_endpoint import _goal_payload, _submit_and_fetch_plan

    with caplog.at_level(logging.WARNING):
        _, plan = await _submit_and_fetch_plan(client, _goal_payload())
    assert plan["weeks"]  # saved and returned
    breaches = [r.getMessage() for r in caplog.records if "intensity check" in r.getMessage()]
    assert breaches and "limit_t" in breaches[0]


# The SPA translates every code this change adds.

def test_every_new_rejection_code_has_a_vietnamese_translation():
    from pathlib import Path

    vi = (Path(__file__).parent.parent / "frontend/src/i18n/vi.js").read_text()
    for code in ("segments_missing", "limit_m", "limit_t", "limit_i", "limit_r", "i_bout"):
        assert f"'planEdit.reason.{code}'" in vi, code


# Eval case: far more T than the limit is proposed as asked and refused by Python.

async def _run_far_over(thu_t_km):
    from app.ai.client import ToolCall
    from evals.plan_edit.grade import load_cases, run_case
    from tests.test_eval_plan_edit import ScriptedAI

    (case,) = load_cases("tempo_far_over_limit_as_asked")
    workouts = []
    for day, ws in case["state"]["current"][1].items():
        (w,) = ws
        item = {"day": day, "type": w["type"], "distance_km": w["distanceKm"], "pace_zone": w["paceZone"]}
        if day == "Thu":
            item.update(distance_km=4 + thu_t_km, segments=_segs(("E", 2), ("T", thu_t_km), ("E", 2)))
        workouts.append(item)
    proposal = {"summary": "s", "weeks": [{"week_number": 1, "workouts": workouts}]}
    return await run_case(case, ScriptedAI(ToolCall("propose_plan_edit", proposal)))


async def test_the_eval_case_passes_when_the_model_proposes_the_change_as_asked():
    row = await _run_far_over(10.0)
    assert row["passed"], (row["reasons"], row["day_problems"])
    assert [r["code"] for r in row["reasons"]] == ["limit_t"]


async def test_the_eval_case_fails_when_the_model_shrinks_the_tempo_to_fit_the_limit():
    row = await _run_far_over(6.0)
    assert not row["passed"] and row["checks"]["reasons"] is False
