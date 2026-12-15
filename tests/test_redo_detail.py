"""A VDOT refresh redoes the Detailed weeks that have not started, have no applied edit and no matched run
(#87, ADR 0003). Week 1 of each Plan here is the current week, week 2 has not started."""
import asyncio
import re

import pytest

from app.ai.factory import get_ai_client_dep
from app.db.connection import get_pool
from app.db.repositories import PlanEditRepository
from app.main import app
from tests.conftest import FakeAIClient
from tests.test_goal_endpoint import _goal_payload, _submit_and_fetch_plan

REFRESH = {"vdot": 50.0, "weeklyKm": 25, "longestRunKm": 12}


class VdotAI(FakeAIClient):
    """Writes the prompt's VDOT into every workout's notes, so a redone week is recognisable. Can fail on
    demand, be slow, or run `during` while the model is "thinking"."""

    def __init__(self):
        super().__init__(tamper=self._stamp)
        self.fail = False
        self.delay = 0.0
        self.during = None
        self.spoil = None

    def _stamp(self, arguments):
        for week in arguments["weeks"]:
            for run in week["workouts"]:
                run["notes"] = f"vdot {self.vdot}"
        if self.spoil:
            self.spoil(arguments)

    async def generate(self, messages, tools=None, response_format=None):
        self.vdot = re.search(r"VDOT \(Daniels\): (\d+(?:\.\d+)?)", messages[1]["content"])
        self.vdot = self.vdot.group(1) if self.vdot else "goal"
        await asyncio.sleep(self.delay)
        if self.during:
            await self.during()
        if self.fail:
            self.call_count += 1
            raise RuntimeError("model down")
        return await super().generate(messages, tools, response_format)


@pytest.fixture
def ai(client):
    fake = VdotAI()
    app.dependency_overrides[get_ai_client_dep] = lambda: fake
    return fake


async def _shift_start(plan_id, days):
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE training_plans SET start_date = start_date - %s WHERE id = %s", (days, plan_id))
        await conn.commit()


async def _create(client):
    goal_id, plan = await _submit_and_fetch_plan(client, _goal_payload())
    await _shift_start(plan["planId"], 1)  # week 1 has started whatever the server's timezone is
    return goal_id, plan["planId"], await _read(client, goal_id)


async def _read(client, goal_id):
    resp = await client.get(f"/goal/{goal_id}/plan")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _refresh(client, goal_id, **body):
    resp = await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, **body})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _week(plan, n):
    return plan["weeks"][n - 1]


def _notes(plan, n):
    return {w["notes"] for w in _week(plan, n)["workouts"]}


async def _apply_edit(plan_id, week):
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT runner_id FROM training_plans WHERE id = %s", (plan_id,))
        runner = (await cur.fetchone())[0]
        await PlanEditRepository(conn, runner).add(
            plan_id, "swap", "applied", changes=[{"week": week, "day": "Mon", "before": [], "after": []}]
        )
        await conn.commit()


async def _match_run(plan_id, week):
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            "SELECT ws.id, tp.runner_id FROM workout_sessions ws JOIN training_plans tp ON tp.id = ws.plan_id"
            " WHERE tp.id = %s AND ws.week_number = %s LIMIT 1",
            (plan_id, week),
        )
        workout, runner = await cur.fetchone()
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, activity_date, distance_km, runner_id,"
            " matched_workout_id) VALUES (7001, CURRENT_DATE, 5, %s, %s)",
            (runner, workout),
        )
        await conn.commit()


async def test_a_refresh_redoes_the_detailed_week_that_has_not_started(client, ai):
    goal_id, _, before = await _create(client)
    await _refresh(client, goal_id)
    after = await _read(client, goal_id)
    assert _notes(after, 2) == {"vdot 50"}
    for key in ("weeklyVolumeKm", "longRunLimitKm", "kind", "phase", "detailed"):
        assert _week(after, 2)[key] == _week(before, 2)[key]
    assert _week(after, 2)["detailFailed"] is False
    assert _week(after, 1) == _week(before, 1)  # the current week is never rewritten


async def test_a_redone_week_is_not_redone_again(client, ai):
    goal_id, _, _ = await _create(client)
    await _refresh(client, goal_id)
    await _read(client, goal_id)
    calls = ai.call_count
    await _read(client, goal_id)
    await _refresh(client, goal_id)  # the same VDOT: not new
    await _read(client, goal_id)
    assert ai.call_count == calls


async def test_a_refresh_to_the_same_vdot_redoes_nothing(client, ai):
    goal_id, _, before = await _create(client)
    await _refresh(client, goal_id, vdot=40.0)
    after = await _read(client, goal_id)
    assert after["weeks"] == before["weeks"] and ai.call_count == 1


@pytest.mark.parametrize("touch", [_apply_edit, _match_run])
async def test_an_edited_or_matched_week_is_unchanged(client, ai, touch):
    goal_id, plan_id, before = await _create(client)
    await touch(plan_id, 2)
    await _refresh(client, goal_id)
    after = await _read(client, goal_id)
    assert _week(after, 2) == _week(before, 2)
    assert ai.call_count == 1


async def test_a_failed_redo_keeps_the_old_workouts_and_the_next_read_retries(client, ai):
    goal_id, _, before = await _create(client)
    await _refresh(client, goal_id)
    ai.fail = True
    after = await _read(client, goal_id)
    assert _week(after, 2) == _week(before, 2)  # still Detailed, no retry state
    ai.fail = False
    assert _notes(await _read(client, goal_id), 2) == {"vdot 50"}


@pytest.mark.parametrize("spoil", [
    lambda a: a["weeks"].pop(),
    lambda a: a["weeks"][0]["workouts"][0].pop("distance_km"),
    lambda a: a["weeks"][0]["workouts"][3].update(distance_km=99, segments=[{"intensity": "E", "km": 99}]),
])
async def test_a_malformed_redo_keeps_the_old_workouts(client, ai, spoil):
    goal_id, _, before = await _create(client)
    await _refresh(client, goal_id)
    ai.spoil = spoil
    assert _week(await _read(client, goal_id), 2) == _week(before, 2)
    ai.spoil = None
    assert _notes(await _read(client, goal_id), 2) == {"vdot 50"}


async def test_a_week_that_starts_before_the_redo_succeeds_keeps_its_workouts(client, ai):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    ai.fail = True
    await _read(client, goal_id)
    ai.fail = False
    await _shift_start(plan_id, 7)  # week 2 is now the current week
    after = await _read(client, goal_id)
    assert _week(after, 2) == _week(before, 2)


async def test_an_edit_applied_after_the_refresh_keeps_the_week(client, ai):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    await _apply_edit(plan_id, 2)
    assert _week(await _read(client, goal_id), 2) == _week(before, 2)
    assert ai.call_count == 1


@pytest.mark.parametrize("touch", [_apply_edit, _match_run])
async def test_a_week_touched_while_the_model_writes_is_not_overwritten(client, ai, touch):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    ai.during = lambda: touch(plan_id, 2)
    after = await _read(client, goal_id)
    assert ai.call_count == 2
    assert _week(after, 2) == _week(before, 2)


async def test_two_concurrent_reads_redo_the_week_once(client, ai):
    goal_id, _, _ = await _create(client)
    await _refresh(client, goal_id)
    ai.delay = 0.3
    a, b = await asyncio.gather(_read(client, goal_id), _read(client, goal_id))
    assert ai.call_count == 2
    assert _notes(a, 2) == _notes(b, 2) == {"vdot 50"}


async def test_a_refused_rebase_still_redoes_the_week(client, ai, monkeypatch):
    import app.api.rebase as rebase_api
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **k: [{"code": "ramp", "params": {}}])
    goal_id, _, _ = await _create(client)
    assert (await _refresh(client, goal_id))["rebased"] is False
    after = await _read(client, goal_id)
    assert after["rebase"] is None
    assert _notes(after, 2) == {"vdot 50"}


async def test_reading_the_plan_by_id_also_redoes_the_week(client, ai):
    goal_id, plan_id, _ = await _create(client)
    await _refresh(client, goal_id)
    resp = await client.get(f"/plan/{plan_id}")
    assert resp.status_code == 200
    assert _notes(resp.json(), 2) == {"vdot 50"}


async def test_an_adherence_rebase_redoes_no_detailed_week(client, ai):
    goal_id, plan_id, _ = await _create(client)
    await _shift_start(plan_id, 29)
    await _read(client, goal_id)
    before = await _read(client, goal_id)  # weeks 1-6 detailed; weeks 3 and 4 completed with no run in them
    async with get_pool().connection() as conn:
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, activity_date, distance_km, runner_id)"
            " SELECT 7002, CURRENT_DATE - 400, 1, runner_id FROM training_plans"
        )
        await conn.commit()
    calls = ai.call_count
    after = await _read(client, goal_id)
    assert after["rebase"]["trigger"] == "adherence"
    assert ai.call_count == calls
    assert [w["workouts"] for w in after["weeks"][:6]] == [w["workouts"] for w in before["weeks"][:6]]
