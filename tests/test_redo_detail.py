"""A VDOT refresh redoes the Detailed weeks that have not started, have no applied edit and no matched run
(#87, ADR 0003). Week 1 of each Plan here is the current week, week 2 has not started."""
import asyncio
import re
from datetime import date, timedelta

import pytest

from app.ai.factory import get_ai_client_dep
from app.db.connection import get_pool
from app.db.repositories import PlanEditRepository
from app.main import app
from tests.conftest import FakeAIClient, store_run, analyse_run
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


async def _cool_down(plan_id):
    """As if the wait after a failed redo had passed."""
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE plan_weeks SET redo_failed_at = redo_failed_at - interval '1 hour' WHERE plan_id = %s", (plan_id,)
        )
        await conn.commit()


async def _create(client):
    goal_id, plan = await _submit_and_fetch_plan(client, _goal_payload())
    await _shift_start(plan["planId"], 1)  # week 1 has started whatever the server's timezone is
    return goal_id, plan["planId"], await _read(client, goal_id)


async def _read(client, goal_id):
    resp = await client.get(f"/goal/{goal_id}/plan")
    assert resp.status_code == 200, resp.text
    return _stored(resp.json())


def _stored(plan):
    """The plan without `paceTargets`: they follow the Goal's VDOT, so a refresh changes them on every week;
    these tests compare what is stored."""
    for week in plan["weeks"]:
        for workout in week["workouts"]:
            workout.pop("paceTargets", None)
    return plan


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
        await analyse_run(conn, runner, date.today(), 5, workout)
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


async def test_a_failed_redo_keeps_the_old_workouts_and_is_retried_later(client, ai):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    ai.fail = True
    after = await _read(client, goal_id)
    assert _week(after, 2)["workouts"] == _week(before, 2)["workouts"]
    assert _week(after, 2)["detailFailed"] is False
    assert (_week(after, 2)["redoPending"], _week(after, 2)["redoFailed"]) == (False, True)
    ai.fail = False
    calls = ai.call_count
    await _read(client, goal_id)
    await _redo(client, plan_id)
    assert ai.call_count == calls  # too soon: no tight retry loop
    await _cool_down(plan_id)
    assert _notes(await _read(client, goal_id), 2) == {"vdot 50"}


@pytest.mark.parametrize("spoil", [
    lambda a: a["weeks"].pop(),
    lambda a: a["weeks"][0]["workouts"][0].pop("distance_km"),
    lambda a: a["weeks"][0]["workouts"][3].update(distance_km=99, segments=[{"intensity": "E", "km": 99}]),
])
async def test_a_malformed_redo_keeps_the_old_workouts(client, ai, spoil):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    ai.spoil = spoil
    assert _week(await _read(client, goal_id), 2)["workouts"] == _week(before, 2)["workouts"]
    ai.spoil = None
    await _cool_down(plan_id)
    assert _notes(await _read(client, goal_id), 2) == {"vdot 50"}


async def test_a_week_that_starts_before_the_redo_succeeds_keeps_its_workouts(client, ai):
    goal_id, plan_id, before = await _create(client)
    await _refresh(client, goal_id)
    ai.fail = True
    await _read(client, goal_id)
    ai.fail = False
    await _shift_start(plan_id, 7)  # week 2 is now the current week
    await _cool_down(plan_id)
    after = await _read(client, goal_id)
    assert _week(after, 2)["workouts"] == _week(before, 2)["workouts"]
    assert (_week(after, 2)["redoPending"], _week(after, 2)["redoFailed"]) == (False, False)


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
        runner = (await (await conn.execute("SELECT runner_id FROM training_plans")).fetchone())[0]
        await store_run(conn, runner, date.today() - timedelta(days=400), 1)
        await conn.commit()
    calls = ai.call_count
    after = await _read(client, goal_id)
    assert after["rebase"]["trigger"] == "adherence"
    assert ai.call_count == calls
    assert [w["workouts"] for w in after["weeks"][:6]] == [w["workouts"] for w in before["weeks"][:6]]


async def _six_detailed_weeks(client):
    """A Plan in its first week with weeks 1-6 Detailed, so weeks 2-6 can be redone."""
    goal_id, plan_id, _ = await _create(client)
    await _shift_start(plan_id, 28)
    await _read(client, goal_id)
    await _read(client, goal_id)
    await _shift_start(plan_id, -28)
    plan = await _read(client, goal_id)
    assert [w["detailed"] for w in plan["weeks"][:7]] == [True] * 6 + [False]
    return goal_id, plan_id, plan


def _pending(plan):
    return [w["weekNumber"] for w in plan["weeks"] if w["redoPending"]]


async def _redo(client, plan_id):
    resp = await client.post(f"/plan/{plan_id}/redo")
    assert resp.status_code == 200, resp.text
    return _stored(resp.json())


async def test_one_refresh_redoes_every_eligible_week(client, ai):
    goal_id, plan_id, _ = await _six_detailed_weeks(client)
    await _refresh(client, goal_id)
    plan = await _read(client, goal_id)
    assert _pending(plan) == [4, 5, 6]  # two per call: the SPA asks again while weeks are pending
    plan = await _redo(client, plan_id)
    assert _pending(plan) == [6]
    plan = await _redo(client, plan_id)
    assert _pending(plan) == []
    assert [_notes(plan, n) for n in range(2, 7)] == [{"vdot 50"}] * 5


async def test_redoing_an_unknown_plan_is_404(client, ai):
    resp = await client.post("/plan/00000000-0000-0000-0000-000000000000/redo")
    assert resp.status_code == 404


async def test_a_week_that_keeps_failing_does_not_starve_the_others(client, ai):
    goal_id, plan_id, before = await _six_detailed_weeks(client)
    await _refresh(client, goal_id)

    def spoil_week_2(arguments):
        for week in arguments["weeks"]:
            if week["week_number"] == 2:
                week["workouts"][0].pop("distance_km")

    ai.spoil = spoil_week_2
    plan = await _read(client, goal_id)  # weeks 2 and 3 fail together
    while _pending(plan):
        plan = await _redo(client, plan_id)
    assert [w["weekNumber"] for w in plan["weeks"] if w["redoFailed"]] == [2, 3]
    assert [_notes(plan, n) for n in (4, 5, 6)] == [{"vdot 50"}] * 3

    await _cool_down(plan_id)  # retried one at a time, so week 3 gets through
    plan = await _read(client, goal_id)
    while _pending(plan):
        plan = await _redo(client, plan_id)
    assert _notes(plan, 3) == {"vdot 50"}
    assert _week(plan, 2)["workouts"] == _week(before, 2)["workouts"]
    assert _week(plan, 2)["redoFailed"] is True


async def test_redoing_does_not_retry_failed_detailing(client, ai):
    goal_id, plan_id, _ = await _create(client)
    await _shift_start(plan_id, 14)  # weeks 3 and 4 are due
    ai.fail = True
    assert _week(await _read(client, goal_id), 3)["detailFailed"] is True
    calls = ai.call_count
    await _redo(client, plan_id)
    assert ai.call_count == calls
