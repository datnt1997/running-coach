"""The pace shown beside each Planned workout (app/api/plans.py:target_paces)."""

from app.api.plans import target_paces
from app.vdot import training_paces

VDOT = 40.1  # E 5:54-6:38, M 5:28, T 5:05, I 4:41, R 4:23 per km


def seg(intensity, km):
    return {"intensity": intensity, "km": km}


def test_a_tempo_run_shows_its_threshold_pace_and_not_the_easy_warm_up():
    assert target_paces([seg("E", 3.5), seg("T", 4), seg("E", 3.5)], VDOT) == [{"intensity": "T", "pace": "5:05/km"}]


def test_cruise_intervals_show_the_threshold_pace_once():
    reps = [seg("E", 2), seg("T", 1.6), seg("E", 0.1), seg("T", 1.6), seg("E", 0.1), seg("T", 1.6), seg("E", 0.6)]

    assert target_paces(reps, VDOT) == [{"intensity": "T", "pace": "5:05/km"}]


def test_a_session_of_two_intensities_lists_them_in_running_order():
    assert target_paces([seg("E", 2), seg("T", 3), seg("R", 0.4), seg("E", 1)], VDOT) == [
        {"intensity": "T", "pace": "5:05/km"}, {"intensity": "R", "pace": "4:23/km"}]


def test_a_timed_rest_between_reps_has_no_pace_and_breaks_nothing():
    rest = {"rest_s": 60, "mode": "jog"}

    assert target_paces([seg("E", 2), seg("T", 1.6), rest, seg("T", 1.6), seg("E", 1)], VDOT) == [
        {"intensity": "T", "pace": "5:05/km"}]


def test_an_easy_run_shows_the_easy_range():
    assert target_paces([seg("E", 3)], VDOT) == [{"intensity": "E", "pace": "5:54–6:38/km"}]


def test_the_paces_are_the_ones_the_prompts_give():
    paces = training_paces(VDOT)
    shown = target_paces([seg("I", 1)], VDOT)[0]["pace"]

    assert shown == f"{paces['interval'] // 60}:{paces['interval'] % 60:02d}/km"


def test_no_pace_without_a_vdot_or_segments():
    assert target_paces([seg("T", 4)], None) is None
    assert target_paces(None, VDOT) is None
    assert target_paces([], VDOT) is None


async def test_the_plan_response_gives_each_workout_its_paces_from_the_goals_vdot(client, seeded_plan):
    from psycopg.types.json import Jsonb

    from app.db.connection import get_pool

    segments = [seg("E", 2), seg("T", 1.6), seg("E", 0.1), seg("T", 1.6), seg("E", 0.6)]
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE workout_sessions SET segments = %s WHERE id = %s", (Jsonb(segments), seeded_plan["workout_id"])
        )

    plan = (await client.get(f"/plan/{seeded_plan['plan_id']}")).json()
    paces = [w["targetPaces"] for week in plan["weeks"] for w in week["workouts"] if w["targetPaces"]]

    assert [{"intensity": "T", "pace": "5:06/km"}] in paces  # the Goal's VDOT is 40.0


def test_the_target_vdot_is_what_the_race_distance_and_time_are_worth():
    from app.api.plans import target_vdot
    from app.vdot import RACE_METERS, race_time_for_vdot

    vdot = target_vdot("half_marathon", "2:00:00")

    assert vdot == round(vdot, 1)
    # The inverse of the formula gives the target time back, within what one decimal of VDOT is worth.
    assert abs(race_time_for_vdot(vdot, RACE_METERS["half_marathon"]) - 7200) < 40
    assert target_vdot("full_marathon", "4:00:00") < target_vdot("full_marathon", "3:30:00")


def test_no_target_vdot_without_a_known_distance_or_a_readable_time():
    from app.api.plans import target_vdot

    assert target_vdot("5k", "0:25:00") is None
    assert target_vdot("half_marathon", None) is None
    assert target_vdot("half_marathon", "soon") is None
    assert target_vdot("half_marathon", "0:00:00") is None


async def test_the_plan_response_gives_the_vdots_to_check_against_the_book(client, seeded_plan):
    plan = (await client.get(f"/plan/{seeded_plan['plan_id']}")).json()

    assert plan["vdot"] == 40.0
    assert plan["targetTime"] == "2:00:00"
    assert 34 < plan["targetVdot"] < 40  # a 2:00:00 half marathon is worth less than VDOT 40
