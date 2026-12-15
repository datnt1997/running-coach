"""Lazy week detailing when the Plan is read (#80, ADR 0003)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.ai.factory import get_ai_client_dep
from app.api.strava import get_strava_client
from app.db.connection import get_pool
from app.db.repositories import ChatMessageRepository, ProfileFactRepository, StravaConnectionRepository
from app.main import app
from tests.conftest import FakeAIClient, FakeStravaClient
from tests.test_goal_endpoint import _goal_payload, _submit_and_fetch_plan


class ScriptedAI(FakeAIClient):
    """The fake detailing client that can be slow or fail on demand."""

    def __init__(self, delay: float = 0.0):
        super().__init__()
        self.delay = delay
        self.fail = False

    async def generate(self, messages, tools=None, response_format=None):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            self.call_count += 1
            raise RuntimeError("model down")
        return await super().generate(messages, tools, response_format)


@pytest.fixture
def ai(client):
    scripted = ScriptedAI()
    app.dependency_overrides[get_ai_client_dep] = lambda: scripted
    return scripted


async def _create(client, ai):
    goal_id, plan = await _submit_and_fetch_plan(client, _goal_payload())
    assert ai.call_count == 1
    return goal_id, plan


async def _shift_start(plan_id, days):
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE training_plans SET start_date = start_date - %s WHERE id = %s", (days, plan_id))
        await conn.commit()


async def _read(client, goal_id):
    resp = await client.get(f"/goal/{goal_id}/plan")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _detailed(plan):
    return [w["weekNumber"] for w in plan["weeks"] if w["detailed"]]


async def test_reading_on_the_first_day_details_nothing_new(client, ai):
    goal_id, _ = await _create(client, ai)
    plan = await _read(client, goal_id)
    assert _detailed(plan) == [1, 2]
    assert ai.call_count == 1


async def test_a_read_details_at_most_the_two_earliest_due_weeks_per_call(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)  # day 30: weeks 3 to 6 are due (week 7 starts on day 42)
    plan = await _read(client, goal_id)
    assert _detailed(plan) == [1, 2, 3, 4]
    assert ai.call_count == 2
    week3 = plan["weeks"][2]
    assert week3["workouts"] and week3["weeklyVolumeKm"] and not week3["detailFailed"]
    plan = await _read(client, goal_id)  # the rest stayed due and is caught up by the next read
    assert _detailed(plan) == [1, 2, 3, 4, 5, 6]
    assert ai.call_count == 3
    assert plan["weeks"][6]["detailed"] is False


async def test_a_failed_call_marks_only_its_own_two_weeks_failed(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    plan = await _read(client, goal_id)
    assert [w["weekNumber"] for w in plan["weeks"] if w["detailFailed"]] == [3, 4]
    assert plan["weeks"][4]["detailFailed"] is False  # week 5 was never asked for


async def test_a_second_read_does_not_detail_again(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    await _read(client, goal_id)
    await _read(client, goal_id)
    await _read(client, goal_id)
    assert ai.call_count == 3  # the Goal's call, then weeks 3-4, then weeks 5-6; the third read has nothing due


async def test_plan_by_id_also_details(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    resp = await client.get(f"/plan/{plan['planId']}")
    assert resp.status_code == 200
    assert _detailed(resp.json()) == [1, 2, 3, 4]


async def test_two_concurrent_reads_detail_the_week_once(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.delay = 0.3
    a, b = await asyncio.gather(_read(client, goal_id), _read(client, goal_id))
    assert ai.call_count == 2  # the goal's call plus exactly one detailing call
    assert _detailed(a) == _detailed(b) == [1, 2, 3, 4]
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT week_number, count(*) FROM workout_sessions GROUP BY week_number")
        counts = dict(await cur.fetchall())
    assert counts[3] == 4


async def test_a_failed_detailing_leaves_the_week_skeleton_and_the_next_read_retries(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    plan = await _read(client, goal_id)  # the read itself still works
    assert _detailed(plan) == [1, 2]
    week3 = plan["weeks"][2]
    assert week3["detailed"] is False and week3["detailFailed"] is True and week3["workouts"] == []
    assert week3["weeklyVolumeKm"]
    ai.fail = False
    await _fail_age(plan["planId"], 3, 6)
    await _fail_age(plan["planId"], 4, 6)
    plan = await _read(client, goal_id)  # weeks that have not failed first (5-6)
    assert _detailed(plan) == [1, 2, 5, 6]
    plan = await _read(client, goal_id)  # then the failed ones, one at a time
    assert _detailed(plan) == [1, 2, 3, 5, 6]
    assert plan["weeks"][2]["detailFailed"] is False
    assert ai.call_count == 4  # goal, failed, weeks 5-6, week 3


@pytest.mark.parametrize("tamper", [
    lambda a: a["weeks"].pop(),
    lambda a: a["weeks"][0]["workouts"][0].pop("distance_km"),
    lambda a: a["weeks"][0]["workouts"][0].update(distance_km=60.0, segments=[{"intensity": "E", "km": 60.0}]),
], ids=["missing_week", "malformed_run", "over_long_run_limit"])
async def test_unusable_output_leaves_weeks_skeleton_with_no_partial_rows(client, ai, tamper):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai._tamper = tamper
    plan = await _read(client, goal_id)
    assert _detailed(plan) == [1, 2]
    assert plan["weeks"][2]["detailFailed"] is True
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM workout_sessions WHERE week_number > 2")
        assert (await cur.fetchone())[0] == 0


async def test_retry_endpoint_details_a_failed_week(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    await _read(client, goal_id)
    ai.fail = False
    resp = await client.post(f"/plan/{plan['planId']}/weeks/3/detail")
    assert resp.status_code == 200, resp.text
    week3 = resp.json()["weeks"][2]
    assert week3["detailed"] is True and week3["detailFailed"] is False and week3["workouts"]


async def test_retry_endpoint_answers_502_and_keeps_the_week_failed_when_the_model_fails(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    resp = await client.post(f"/plan/{plan['planId']}/weeks/3/detail")
    assert resp.status_code == 502
    after = await _read(client, goal_id)
    assert after["weeks"][2]["detailed"] is False and after["weeks"][2]["detailFailed"] is True


async def test_retry_endpoint_on_a_detailed_week_changes_nothing(client, ai):
    _, plan = await _create(client, ai)
    resp = await client.post(f"/plan/{plan['planId']}/weeks/1/detail")
    assert resp.status_code == 200
    assert ai.call_count == 1


async def test_retry_endpoint_unknown_week_or_plan_is_404(client, ai):
    _, plan = await _create(client, ai)
    assert (await client.post(f"/plan/{plan['planId']}/weeks/99/detail")).status_code == 404
    other = "00000000-0000-0000-0000-000000000000"
    assert (await client.post(f"/plan/{other}/weeks/3/detail")).status_code == 404


async def test_another_runners_plan_cannot_be_detailed(client, ai):
    from tests.conftest import make_runner
    _, plan = await _create(client, ai)
    other = await make_runner("other@example.com")
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE training_plans SET runner_id = %s WHERE id = %s", (other, plan["planId"]))
        await conn.commit()
    assert (await client.post(f"/plan/{plan['planId']}/weeks/3/detail")).status_code == 404


async def test_the_prompt_has_actuals_the_current_vdot_and_reported_pain(client, ai, runner_id):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    app.dependency_overrides[get_strava_client] = lambda: FakeStravaClient()
    async with get_pool().connection() as conn:
        await StravaConnectionRepository(conn, runner_id).upsert(
            1, "tok", "ref", datetime.now(timezone.utc) + timedelta(days=1))
        await conn.execute("UPDATE user_goals SET vdot = 47.5 WHERE id = %s", (goal_id,))
        await ChatMessageRepository(conn, runner_id).add("user", "My left knee hurts after long runs")
        await ProfileFactRepository(conn, runner_id).add("Works night shifts")
        await conn.commit()
    await _read(client, goal_id)
    messages = ai.last_messages
    user = messages[1]["content"]
    assert "47.5" in user  # the Goal's current VDOT, not the one from creation
    assert "10.0 km" in user and "RECENT ACTIVITIES" in user and "150 bpm" in user  # the run from Strava
    assert "left knee hurts" in user and "Works night shifts" in user
    section = user.split("Weeks to detail now:", 1)[1].split("\n\n", 1)[0]
    assert section.count("- Week ") == 2  # weeks 3 and 4, the two earliest due
    assert "detail_plan_weeks" in [t["name"] for t in ai.last_tools]


async def _fail_age(plan_id, week, minutes):
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE plan_weeks SET detail_failed_at = now() - %s * interval '1 minute'"
            " WHERE plan_id = %s AND week_number = %s", (minutes, plan_id, week),
        )
        await conn.commit()


async def test_a_week_that_always_fails_does_not_keep_later_weeks_from_being_detailed(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)  # weeks 3 to 6 due
    ai._tamper = lambda a: a["weeks"][0]["workouts"][0].update(distance_km=60.0, segments=[{"intensity": "E", "km": 60.0}])
    plan = await _read(client, goal_id)
    assert _detailed(plan) == [1, 2]  # weeks 3-4 failed
    ai._tamper = None
    plan = await _read(client, goal_id)  # inside the backoff: weeks 5-6 go, 3-4 wait
    assert _detailed(plan) == [1, 2, 5, 6]
    assert [w["weekNumber"] for w in plan["weeks"] if w["detailFailed"]] == [3, 4]


async def test_failed_weeks_are_retried_one_at_a_time_after_five_minutes(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    await _read(client, goal_id)  # weeks 3-4 failed
    ai.fail = False
    calls = ai.call_count
    await _fail_age(plan["planId"], 3, 4)
    await _fail_age(plan["planId"], 4, 4)
    plan = await _read(client, goal_id)  # 3-4 inside the backoff; weeks 5-6 are detailed
    assert _detailed(plan) == [1, 2, 5, 6] and ai.call_count == calls + 1
    await _fail_age(plan["planId"], 3, 6)
    await _fail_age(plan["planId"], 4, 6)
    plan = await _read(client, goal_id)  # backoff over: one failed week per read
    assert _detailed(plan) == [1, 2, 3, 5, 6] and ai.call_count == calls + 2


async def test_the_manual_retry_ignores_the_backoff(client, ai):
    goal_id, plan = await _create(client, ai)
    await _shift_start(plan["planId"], 30)
    ai.fail = True
    await _read(client, goal_id)
    ai.fail = False
    resp = await client.post(f"/plan/{plan['planId']}/weeks/3/detail")  # failed a moment ago
    assert resp.status_code == 200 and resp.json()["weeks"][2]["detailed"] is True


async def test_retry_endpoint_refuses_a_week_that_is_neither_due_nor_failed(client, ai):
    _, plan = await _create(client, ai)
    resp = await client.post(f"/plan/{plan['planId']}/weeks/9/detail")
    assert resp.status_code == 409
    assert ai.call_count == 1
