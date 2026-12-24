"""Segments and strides through the whole app: generation, storage, the API, Plan edits, prompts (#66)."""
import re
from datetime import date, timedelta

from psycopg.types.json import Jsonb

from app.agent.prompt import build_messages
from app.db.connection import get_pool
from app.models.goal import GoalRequest
from tests.availability import week_with_days
from tests.test_plan_edits import _ask_for_edit, _edit, _week, chat_ai, plan  # noqa: F401 - fixtures
from tests.test_goal_endpoint import _submit_and_fetch_plan

T_SESSION = [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 6.0}, {"intensity": "E", "km": 2.0}]


def _week_with(proposal_week, **extra):
    """A proposal's week where `Day=dict` merges more keys (segments, strides) into that day's workout."""
    return [{**w, **extra.get(w["day"], {})} for w in proposal_week]


async def _set(plan, week, day, **columns):
    async with get_pool().connection() as conn:
        for name, value in columns.items():
            await conn.execute(
                f"UPDATE workout_sessions SET {name} = %s WHERE plan_id = %s AND week_number = %s AND day_of_week = %s",
                (Jsonb(value) if name == "segments" else value, plan["plan_id"], week, day),
            )
        await conn.commit()


async def _plan_workouts(client, plan, week):
    body = (await client.get(f"/plan/{plan['plan_id']}")).json()
    return {w["day"]: w for w in next(x for x in body["weeks"] if x["weekNumber"] == week)["workouts"]}


async def test_a_newly_generated_plan_stores_segments_and_strides(client):
    payload = {
        "distance": "half_marathon", "targetTime": "1:55:00", "raceDate": (date.today() + timedelta(weeks=16)).isoformat(),
        "vdot": 40.0, "weeklyKm": 40, "longestRunKm": 18, "weeklyAvailability": week_with_days(4),
    }
    _, plan_body = await _submit_and_fetch_plan(client, payload)

    week = plan_body["weeks"][1]  # weeks 1 and 2 are detailed; week 2 has the tempo
    by_day = {w["day"]: w for w in week["workouts"]}
    tempo = by_day["Tue"]
    assert [s["intensity"] for s in tempo["segments"]] == ["E", "T", "E"]
    assert round(sum(s["km"] for s in tempo["segments"]), 1) == round(tempo["distanceKm"], 1)
    assert by_day["Wed"]["strides"] is True and by_day["Mon"]["strides"] is False

    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT segments, strides FROM workout_sessions WHERE workout_type = 'tempo' LIMIT 1")
        segments, strides = await cur.fetchone()
    assert [s["intensity"] for s in segments] == ["E", "T", "E"] and strides is False


async def test_a_plan_without_segments_still_loads(client, plan):
    by_day = await _plan_workouts(client, plan, 3)
    assert by_day["Thu"]["segments"] is None and by_day["Thu"]["strides"] is False


async def test_an_edit_to_an_easy_run_of_a_plan_without_segments_is_accepted(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Thu=("easy", 3.0)))
    assert reply["planEdit"]["status"] == "pending"
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200


async def test_an_unchanged_day_keeps_its_stored_segments_through_an_edit(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    await _set(plan, 3, "Wed", segments=T_SESSION)
    # The proposal gives every day of the week but leaves Wed's segments out; only Thu changes.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Thu=("easy", 3.0)))
    assert [c["day"] for c in reply["planEdit"]["changes"]] == ["Thu"]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200

    wed = (await _plan_workouts(client, plan, 3))["Wed"]
    assert wed["segments"] == T_SESSION


async def test_a_changed_day_stores_the_segments_it_was_given(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    await _set(plan, 3, "Wed", segments=T_SESSION)
    longer = [{"intensity": "E", "km": 2.5}, {"intensity": "T", "km": 4.0}, {"intensity": "E", "km": 2.5}]  # T within 10% of 45 km
    week = _week_with(_week(Wed=("tempo", 9.0), Sat=("easy", 7.0)), Wed={"segments": longer})
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, {"summary": "s", "weeks": [{"week_number": 3, "workouts": week}]})
    assert reply["planEdit"]["status"] == "pending"
    assert reply["planEdit"]["changes"][0]["after"][0]["segments"] == longer
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200

    assert (await _plan_workouts(client, plan, 3))["Wed"]["segments"] == longer


async def test_segments_that_do_not_add_up_make_the_proposal_unusable(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    bad = [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 3.0}]
    week = _week_with(_week(Wed=("tempo", 9.0), Sat=("easy", 7.0)), Wed={"segments": bad})
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, {"summary": "s", "weeks": [{"week_number": 3, "workouts": week}]})
    assert reply["planEdit"]["status"] == "rejected"
    assert reply["planEdit"]["reasons"][0]["code"] == "no_proposal"


async def test_an_easy_run_with_strides_passes_on_a_day_that_forbids_quality_and_is_stored(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    # Mon allows no Quality workouts.
    week = _week_with(_week(), Mon={"strides": True})
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, {"summary": "strides", "weeks": [{"week_number": 3, "workouts": week}]})
    edit = reply["planEdit"]
    assert edit["status"] == "pending", edit
    assert edit["changes"] == [{
        "week": 3, "day": "Mon",
        "before": [{"type": "easy", "distanceKm": 5.0, "paceZone": "Z2", "segments": None, "strides": False}],
        "after": [{"type": "easy", "distanceKm": 5.0, "paceZone": "Z2", "segments": None, "strides": True}],
    }]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    assert (await _plan_workouts(client, plan, 3))["Mon"]["strides"] is True


async def test_what_the_edit_model_was_given_includes_segments_and_strides(client, chat_ai, plan_edit_ai, plan):  # noqa: F811
    await _set(plan, 3, "Wed", segments=T_SESSION)
    await _set(plan, 3, "Mon", strides=True)
    await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Thu=("easy", 3.0)))

    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT inputs FROM plan_edits")
        (inputs,) = await cur.fetchone()
    week3 = inputs["current"]["3"]
    assert week3["Wed"][0]["segments"] == T_SESSION
    assert week3["Mon"][0]["strides"] is True

    messages, _tools = plan_edit_ai.calls[-1]
    prompt = messages[1]["content"]
    assert "tempo 10.0 km Z2 [E 2 km, T 6 km, E 2 km]" in prompt
    assert "easy 5.0 km Z2 + strides (6 x 20 s strides, 50 s recovery)" in prompt


async def test_the_plan_chat_prompt_shows_segments_and_strides(client, chat_ai, plan):  # noqa: F811
    await _set(plan, 3, "Wed", segments=T_SESSION)
    await _set(plan, 3, "Mon", strides=True)
    await client.post("/plan-chat/messages", json={"message": "chào"})
    system = chat_ai.chat_calls[-1][0]["content"]
    # Each segment carries its target pace in the chat prompt.
    assert re.search(r"\[E 2 km @ [^,]+/km, T 6 km @ [^,]+/km, E 2 km @ [^,\]]+/km\]", system)
    assert "6 x 20 s strides, 50 s recovery" in system


def test_the_plan_generation_prompt_asks_for_segments_and_fixes_strides():
    goal = GoalRequest(
        distance="half_marathon", target_time="1:55:00", race_date=date.today() + timedelta(weeks=16), vdot=40.0,
        weekly_km=40, longest_run_km=18, weekly_availability=week_with_days(4),
    )
    system = build_messages(goal)[0]["content"]
    assert "segments" in system and "Warm-up" in system
    assert "6 x 20 s strides, 50 s recovery" in system


async def test_each_workout_carries_the_target_pace_of_its_intensities(client):
    payload = {
        "distance": "half_marathon", "targetTime": "1:55:00", "raceDate": (date.today() + timedelta(weeks=16)).isoformat(),
        "vdot": 40.0, "weeklyKm": 40, "longestRunKm": 18, "weeklyAvailability": week_with_days(4),
    }
    _, plan_body = await _submit_and_fetch_plan(client, payload)
    workouts = [w for week in plan_body["weeks"] if week["detailed"] for w in week["workouts"]]
    tempo = next(w for w in workouts if w["type"] == "tempo")
    assert [p["intensity"] for p in tempo["paceTargets"]] == ["E", "T"]
    assert all(p["pace"].endswith("/km") for p in tempo["paceTargets"])
    rest = next((w for w in workouts if w["type"] == "rest"), None)
    assert rest is None or rest["paceTargets"] == []
