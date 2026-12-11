"""POST /goal builds the skeleton and details weeks 1 and 2 only (#79, ADR 0003)."""
import logging

import pytest

from app.db.connection import get_pool
from tests.test_goal_endpoint import _goal_payload, _submit_and_fetch_plan


async def test_the_plan_has_every_week_but_only_weeks_1_and_2_have_workouts(client):
    _, plan = await _submit_and_fetch_plan(client, _goal_payload())
    weeks = plan["weeks"]
    assert plan["totalWeeks"] == len(weeks) == 17
    assert [w["weekNumber"] for w in weeks] == list(range(1, 18))
    assert [bool(w["workouts"]) for w in weeks] == [True, True] + [False] * 15
    assert [w["detailed"] for w in weeks] == [True, True] + [False] * 15
    assert all(w["weeklyVolumeKm"] and w["longRunLimitKm"] for w in weeks)
    assert weeks[-1]["kind"] == "race"


async def test_plan_weeks_rows_are_stored_and_only_two_are_marked_detailed(client):
    goal_id, _ = await _submit_and_fetch_plan(client, _goal_payload())
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            "SELECT week_number, detailed_at IS NOT NULL FROM plan_weeks pw JOIN training_plans tp"
            " ON tp.id = pw.plan_id WHERE tp.goal_id = %s ORDER BY week_number", (goal_id,))
        rows = await cur.fetchall()
    assert [r[0] for r in rows] == list(range(1, 18))
    assert [r[1] for r in rows] == [True, True] + [False] * 15


async def test_one_small_call_asks_for_the_skeleton_weeks_and_their_limits(client, fake_ai_client):
    await _submit_and_fetch_plan(client, _goal_payload())
    assert fake_ai_client.call_count == 1
    assert [t["name"] for t in fake_ai_client.last_tools] == ["detail_plan_weeks"]
    user = fake_ai_client.last_messages[1]["content"]
    section = user.split("Weeks to detail now:", 1)[1].split("\n\n", 1)[0]
    assert section.count("- Week ") == 2
    assert "long run limit" in section and "- Week 3" not in section


async def _goal_status(client, goal_id):
    return (await client.get(f"/goal/{goal_id}/plan")).json()["status"]


@pytest.mark.parametrize("tamper", [
    lambda a: a.pop("weeks"),
    lambda a: a["weeks"].pop(),  # week 2 missing
    lambda a: a["weeks"].append({"week_number": 3, "workouts": []}),  # a week that was not asked for
    lambda a: a["weeks"][0]["workouts"][0].pop("distance_km"),
    lambda a: a["weeks"][0]["workouts"][0].update(segments=[{"intensity": "E", "km": 0.5}]),
], ids=["no_weeks", "missing_week", "extra_week", "no_distance", "bad_segments"])
async def test_malformed_output_marks_the_goal_failed_and_stores_no_plan(client, fake_ai_client, tamper):
    fake_ai_client._tamper = tamper
    resp = await client.post("/goal", json=_goal_payload())
    assert resp.status_code == 202
    goal_id = resp.json()["goalId"]
    assert await _goal_status(client, goal_id) == "failed"
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM plan_weeks")
        assert (await cur.fetchone())[0] == 0


async def test_a_detailed_week_off_the_skeleton_volume_is_logged(client, fake_ai_client, caplog):
    def inflate(arguments):
        arguments["weeks"][1]["workouts"][3]["distance_km"] += 15
        arguments["weeks"][1]["workouts"][3]["segments"][0]["km"] += 15

    fake_ai_client._tamper = inflate
    with caplog.at_level(logging.WARNING):
        _, plan = await _submit_and_fetch_plan(client, _goal_payload())
    assert plan["weeks"][1]["workouts"]  # saved, not refused
    messages = [r.getMessage() for r in caplog.records if "skeleton volume" in r.getMessage()]
    assert len(messages) == 1 and "week 2" in messages[0]


async def test_detailed_weeks_that_match_the_skeleton_log_no_volume_breach(client, caplog):
    with caplog.at_level(logging.WARNING):
        await _submit_and_fetch_plan(client, _goal_payload())
    assert not [r for r in caplog.records if "skeleton volume" in r.getMessage()]
