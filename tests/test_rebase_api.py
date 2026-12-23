"""Rebase of the remaining skeleton weeks through the API (#83, ADR 0003)."""
from datetime import timedelta

import pytest
from psycopg.types.json import Jsonb

from app.ai.factory import get_ai_client_dep
from app.db.connection import get_pool
from app.main import app
from app.models.run import Run
from tests.availability import week_with_days
from tests.conftest import FakeAIClient, store_run
from tests.fake_run_source import FakeRunSource, use_run_source
from tests.test_goal_endpoint import _goal_payload, _submit_and_fetch_plan

REFRESH = {"vdot": 50.0, "weeklyKm": 25, "longestRunKm": 12}


@pytest.fixture
def ai(client):
    fake = FakeAIClient()
    app.dependency_overrides[get_ai_client_dep] = lambda: fake
    return fake


async def _create(client, **goal):
    goal_id, plan = await _submit_and_fetch_plan(client, _goal_payload(**goal))
    return goal_id, plan


async def _read(client, goal_id):
    resp = await client.get(f"/goal/{goal_id}/plan")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _shift_start(plan_id, days):
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE training_plans SET start_date = start_date - %s WHERE id = %s", (days, plan_id))
        await conn.commit()


async def _rebase_rows():
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT trigger, status, through_week FROM plan_rebases ORDER BY created_at")
        return await cur.fetchall()


def _volumes(plan):
    return {w["weekNumber"]: w["weeklyVolumeKm"] for w in plan["weeks"]}


def _days(plan):
    # Without the paces, which follow the Goal's VDOT and so change on a refresh while the workouts do not.
    return {
        w["weekNumber"]: [{k: v for k, v in x.items() if k != "targetPaces"} for x in w["workouts"]]
        for w in plan["weeks"]
        if w["detailed"]
    }


async def test_a_vdot_refresh_rebases_only_the_skeleton_only_weeks(client, ai):
    goal_id, plan = await _create(client)
    before = await _read(client, goal_id)
    resp = await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    assert resp.status_code == 200, resp.text
    after = await _read(client, goal_id)
    assert _days(after) == _days(before)  # Detailed weeks and their days: untouched
    for n in (1, 2):
        assert _volumes(after)[n] == _volumes(before)[n]
    skeleton = [w["weekNumber"] for w in before["weeks"] if not w["detailed"]]
    assert any(_volumes(after)[n] != _volumes(before)[n] for n in skeleton)
    assert [(w["kind"], w["phase"]) for w in after["weeks"]] == [(w["kind"], w["phase"]) for w in before["weeks"]]
    assert after["weeks"][-1]["kind"] == "race"
    assert await _rebase_rows() == [("vdot", "applied", None)]
    assert after["rebase"]["trigger"] == "vdot" and after["rebase"]["weeks"] == skeleton


async def test_a_refresh_never_changes_the_race_or_the_goal_time(client, ai):
    goal_id, _ = await _create(client)
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT race_date, target_time, distance FROM user_goals")
        goal_before = await cur.fetchone()
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT race_date, target_time, distance, vdot FROM user_goals")
        race, target, distance, vdot = await cur.fetchone()
    assert (race, target, distance) == goal_before
    assert vdot == pytest.approx(50.0)


async def test_a_refresh_to_the_same_vdot_rebases_nothing(client, ai):
    goal_id, _ = await _create(client)
    before = await _read(client, goal_id)
    resp = await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, "vdot": 40.0})
    assert resp.status_code == 200
    after = await _read(client, goal_id)
    assert _volumes(after) == _volumes(before) and after["rebase"] is None
    assert await _rebase_rows() == []


async def test_the_same_refresh_twice_rebases_once(client, ai):
    goal_id, _ = await _create(client)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    await _read(client, goal_id)
    assert len(await _rebase_rows()) == 1


async def test_detailed_weeks_stay_when_more_weeks_are_detailed_before_the_refresh(client, ai):
    goal_id, plan = await _create(client)
    await _shift_start(plan["planId"], 30)
    await _read(client, goal_id)  # weeks 3-4 detailed (two per read)
    before = await _read(client, goal_id)  # weeks 1-6 detailed
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    after = await _read(client, goal_id)
    assert _days(after) == _days(before)
    assert all(_volumes(after)[n] == _volumes(before)[n] for n in range(1, 7))
    assert after["rebase"]["weeks"] == list(range(7, len(after["weeks"]) + 1))


async def test_a_refresh_for_an_unknown_or_foreign_goal_is_404(client, ai):
    from tests.conftest import make_runner
    goal_id, _ = await _create(client)
    assert (await client.put("/goal/00000000-0000-0000-0000-000000000000/vdot", json=REFRESH)).status_code == 404
    other = await make_runner("other@example.com")
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE user_goals SET runner_id = %s", (other,))
        await conn.commit()
    assert (await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)).status_code == 404


async def test_a_refresh_with_an_impossible_value_is_422(client, ai):
    goal_id, _ = await _create(client)
    assert (await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, "vdot": 5})).status_code == 422
    assert (await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, "longestRunKm": 30})).status_code == 422


async def test_the_notice_can_be_dismissed(client, ai):
    goal_id, plan = await _create(client)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    assert (await _read(client, goal_id))["rebase"] is not None
    resp = await client.post(f"/plan/{plan['planId']}/rebase/dismiss")
    assert resp.status_code == 200
    assert (await _read(client, goal_id))["rebase"] is None
    assert (await client.get(f"/plan/{plan['planId']}")).json()["rebase"] is None


async def test_a_refused_rebase_changes_nothing_and_is_logged(client, ai, monkeypatch):
    import app.api.rebase as rebase_api
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **k: [{"code": "ramp", "params": {}}])
    goal_id, _ = await _create(client)
    before = await _read(client, goal_id)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    after = await _read(client, goal_id)
    assert _volumes(after) == _volumes(before) and after["rebase"] is None
    assert await _rebase_rows() == [("vdot", "refused", None)]


async def _skeleton_vdot():
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT skeleton_vdot FROM training_plans")
        return (await cur.fetchone())[0]


async def test_a_refused_rebase_is_logged_once_per_cause_and_retried_when_an_input_changes(client, ai, monkeypatch):
    import app.api.rebase as rebase_api
    reasons = [{"code": "ramp", "params": {}}]
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **k: list(reasons))
    goal_id, _ = await _create(client)
    built_on = await _skeleton_vdot()
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    for _ in range(3):
        await _read(client, goal_id)
    assert await _skeleton_vdot() == built_on  # not advanced: a changed input tries again
    assert await _rebase_rows() == [("vdot", "refused", None)]  # one log row, not one per read

    reasons[:] = [{"code": "over_capacity", "params": {}}]  # a different cause is logged again
    await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, "vdot": 51.0})  # a new refresh: new inputs
    await _read(client, goal_id)
    assert await _rebase_rows() == [("vdot", "refused", None)] * 2

    reasons[:] = []  # the cause is gone and an input changed: the retry applies
    await client.put(f"/goal/{goal_id}/vdot", json={**REFRESH, "vdot": 52.0})
    after = await _read(client, goal_id)
    assert await _skeleton_vdot() == pytest.approx(52.0)
    assert after["rebase"]["trigger"] == "vdot"
    assert await _rebase_rows() == [("vdot", "refused", None)] * 2 + [("vdot", "applied", None)]


@pytest.fixture
def locks(monkeypatch):
    """Counts how often a read takes the Plan's row lock (the cost of a re-evaluation)."""
    from app.db.repositories import PlanRepository
    calls = []
    real = PlanRepository.lock_plan

    async def counting(self, plan_id):
        calls.append(plan_id)
        return await real(self, plan_id)

    monkeypatch.setattr(PlanRepository, "lock_plan", counting)
    return calls


async def test_a_refused_rebase_on_the_same_inputs_is_not_rebuilt_or_locked_again(client, ai, monkeypatch, locks):
    import app.api.rebase as rebase_api
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **k: [{"code": "ramp", "params": {}}])
    goal_id, _ = await _create(client)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    await _read(client, goal_id)
    locked = len(locks)
    builds = []
    real = rebase_api.rebase_weeks
    monkeypatch.setattr(rebase_api, "rebase_weeks", lambda *a, **k: builds.append(1) or real(*a, **k))
    for _ in range(3):
        await _read(client, goal_id)
    assert len(locks) == locked and builds == []


async def test_a_changed_weekly_availability_evaluates_a_refused_rebase_again(client, ai, monkeypatch, locks):
    import app.api.rebase as rebase_api
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **k: [{"code": "over_capacity", "params": {}}])
    goal_id, _ = await _create(client)
    await client.put(f"/goal/{goal_id}/vdot", json=REFRESH)
    await _read(client, goal_id)
    locked = len(locks)
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE user_goals SET weekly_availability = %s", (Jsonb(week_with_days(5)),))
        await conn.commit()
    await _read(client, goal_id)
    assert len(locks) > locked
    locked = len(locks)
    await _read(client, goal_id)  # and the new verdict is cached in turn
    assert len(locks) == locked


async def _run_in_week(plan_id, week_number, km):
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT start_date FROM training_plans WHERE id = %s", (plan_id,))
        start = (await cur.fetchone())[0]
        cur = await conn.execute("SELECT runner_id FROM training_plans WHERE id = %s", (plan_id,))
        runner = (await cur.fetchone())[0]
        await store_run(conn, runner, start + timedelta(days=7 * (week_number - 1) + 2), km)
        await conn.commit()


async def _week_four_weeks_in(client, ai, share_of_plan, **goal):
    """Plan 30 days in with weeks 1-6 detailed; the runner ran `share_of_plan` of weeks 3 and 4 in total."""
    goal_id, plan = await _create(client, **goal)
    await _shift_start(plan["planId"], 30)
    await _read(client, goal_id)  # weeks 3-4 (two per read)
    detailed = await _read(client, goal_id)  # weeks 5-6
    planned = _volumes(detailed)[3] + _volumes(detailed)[4]
    await _run_in_week(plan["planId"], 3, round(planned * share_of_plan / 2, 2))
    await _run_in_week(plan["planId"], 4, round(planned * share_of_plan / 2, 2))
    return goal_id, plan, detailed


async def test_adherence_below_75_percent_rebases_the_skeleton_weeks(client, ai):
    goal_id, plan, before = await _week_four_weeks_in(client, ai, 0.70)
    after = await _read(client, goal_id)
    assert await _rebase_rows() == [("adherence", "applied", 4)]
    assert all(_volumes(after)[n] == _volumes(before)[n] for n in range(1, 7))
    assert any(_volumes(after)[n] < _volumes(before)[n] for n in range(7, len(after["weeks"])))
    assert after["rebase"]["trigger"] == "adherence"


async def test_adherence_above_115_percent_rebases_too(client, ai):
    goal_id, _, before = await _week_four_weeks_in(client, ai, 1.30, weeklyKm=20, longestRunKm=10)
    after = await _read(client, goal_id)
    assert [r[0] for r in await _rebase_rows()] == ["adherence"]
    assert any(_volumes(after)[n] != _volumes(before)[n] for n in range(7, len(after["weeks"])))


async def test_the_actual_km_are_the_run_sources(client, ai):
    goal_id, plan = await _create(client)
    await _shift_start(plan["planId"], 30)
    await _read(client, goal_id)
    before = await _read(client, goal_id)
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT start_date FROM training_plans WHERE id = %s", (plan["planId"],))
        start = (await cur.fetchone())[0]
    share = 0.70 * (_volumes(before)[3] + _volumes(before)[4]) / 2
    use_run_source(FakeRunSource([
        Run(id=n, day=start + timedelta(days=7 * (week - 1) + 2), distance_m=share * 1000, moving_s=3600)
        for n, week in enumerate((4, 3))
    ]))

    after = await _read(client, goal_id)

    assert await _rebase_rows() == [("adherence", "applied", 4)]
    assert after["rebase"]["trigger"] == "adherence"


@pytest.mark.parametrize("share", [0.80, 1.00, 1.10])
async def test_adherence_inside_the_band_does_not_rebase(client, ai, share):
    goal_id, _, before = await _week_four_weeks_in(client, ai, share)
    after = await _read(client, goal_id)
    assert await _rebase_rows() == []
    assert _volumes(after) == _volumes(before) and after["rebase"] is None


async def test_one_bad_week_does_not_trigger(client, ai):
    goal_id, plan = await _create(client)
    await _shift_start(plan["planId"], 30)
    await _read(client, goal_id)
    detailed = await _read(client, goal_id)
    await _run_in_week(plan["planId"], 3, 0.5)  # week 3 nearly empty, week 4 on target
    await _run_in_week(plan["planId"], 4, _volumes(detailed)[4] * 1.2 + _volumes(detailed)[3] * 0.5)
    await _read(client, goal_id)
    assert await _rebase_rows() == []


async def test_the_adherence_rebase_does_not_repeat_until_a_newer_week_completes(client, ai):
    goal_id, plan, _ = await _week_four_weeks_in(client, ai, 0.70)
    await _read(client, goal_id)
    await _read(client, goal_id)
    assert len(await _rebase_rows()) == 1


async def test_an_adherence_trigger_that_changes_no_week_is_recorded_without_a_notice(client, ai, monkeypatch):
    from types import SimpleNamespace
    import app.api.rebase as rebase_api
    goal_id, plan, _ = await _week_four_weeks_in(client, ai, 0.70)
    monkeypatch.setattr(rebase_api, "rebase_weeks", lambda **kw: [
        SimpleNamespace(week_number=w["week_number"], weekly_volume_km=w["weekly_volume_km"],
                        long_run_limit_km=w["long_run_limit_km"]) for w in kw["weeks"]])
    monkeypatch.setattr(rebase_api, "rebase_reasons", lambda *a, **kw: [])
    after = await _read(client, goal_id)
    assert after["rebase"] is None
    assert await _rebase_rows() == [("adherence", "applied", 4)]
    await _read(client, goal_id)
    assert len(await _rebase_rows()) == 1  # not evaluated again until a newer week completes
