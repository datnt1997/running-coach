"""Every table is owned by one Runner; another Runner never sees or touches it."""
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest_asyncio
from httpx import ASGITransport

from app.db.connection import get_pool
from app.main import app
from tests.availability import week_with_days
from tests.conftest import _seed_plan, comment_on_only_run, make_runner, sign_in, upload_todays_run

FRIEND = "friend@example.com"


@pytest_asyncio.fixture
async def friend_client(commenting_client):
    """A second signed-in Runner (own cookie jar) on the same app and database."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        await sign_in(ac, FRIEND)
        yield ac


async def _count(table, runner_id):
    async with get_pool().connection() as conn:
        cur = await conn.execute(f"SELECT count(*) FROM {table} WHERE runner_id = %s", (runner_id,))
        return (await cur.fetchone())[0]


async def test_goals_and_plans_are_invisible_to_another_runner(client, friend_client, seeded_plan):
    goal_id, plan_id = str(seeded_plan["goal_id"]), str(seeded_plan["plan_id"])

    assert [g["goalId"] for g in (await client.get("/goals")).json()["goals"]] == [goal_id]
    assert (await friend_client.get("/goals")).json() == {"goals": []}

    assert (await client.get(f"/plan/{plan_id}")).status_code == 200
    assert (await friend_client.get(f"/plan/{plan_id}")).status_code == 404
    assert (await friend_client.get(f"/goal/{goal_id}/plan")).status_code == 404


async def test_another_runner_cannot_delete_a_goal(client, friend_client, seeded_plan):
    goal_id = str(seeded_plan["goal_id"])
    assert (await friend_client.delete(f"/goal/{goal_id}")).status_code == 404
    assert len((await client.get("/goals")).json()["goals"]) == 1
    assert (await client.delete(f"/goal/{goal_id}")).status_code == 200


async def test_a_new_goal_belongs_to_its_creator_only(client, friend_client):
    resp = await friend_client.post("/goal", json={
        "distance": "half_marathon", "targetTime": "1:55:00",
        "raceDate": (date.today() + timedelta(weeks=16)).isoformat(), "vdot": 40.0,
        "weeklyKm": 40, "longestRunKm": 18, "weeklyAvailability": week_with_days(4),
    })
    assert resp.status_code == 202
    goal_id = resp.json()["goalId"]

    assert len((await friend_client.get("/goals")).json()["goals"]) == 1
    assert (await client.get("/goals")).json() == {"goals": []}
    assert (await client.get(f"/goal/{goal_id}/plan")).status_code == 404
    assert (await friend_client.get(f"/goal/{goal_id}/plan")).json()["status"] == "ready"


async def test_activities_and_summaries_are_invisible_to_another_runner(
    commenting_client, friend_client, seeded_plan, weekly_summary_on
):
    await upload_todays_run(commenting_client)
    await comment_on_only_run(commenting_client)

    assert len((await commenting_client.get("/activities")).json()["activities"]) == 1
    assert (await commenting_client.get("/weekly-summary")).status_code == 200

    assert (await friend_client.get("/activities")).json() == {"activities": []}
    assert (await friend_client.get("/weekly-summary")).status_code == 404


async def test_a_run_is_matched_and_summarised_for_its_own_runner_only(
    commenting_client, friend_client, seeded_plan, runner_id, weekly_summary_on
):
    friend_id = await make_runner(FRIEND)
    await _seed_plan(friend_id)

    await upload_todays_run(friend_client)
    await comment_on_only_run(friend_client)

    assert await _count("activity_analyses", friend_id) == 1
    assert await _count("weekly_summaries", friend_id) == 1
    assert await _count("activity_analyses", runner_id) == 0
    assert await _count("weekly_summaries", runner_id) == 0
    assert len((await friend_client.get("/activities")).json()["activities"]) == 1
    assert (await commenting_client.get("/activities")).json() == {"activities": []}


async def test_a_foreign_plan_id_leaks_nothing_through_any_repository(commenting_client, friend_client, seeded_plan):
    from app.db.repositories import (
        ActivityAnalysisRepository, PlanRepository, WeeklySummaryRepository,
    )
    import pytest

    await upload_todays_run(commenting_client)
    plan_id = seeded_plan["plan_id"]
    friend = await make_runner(FRIEND)
    activity_date = date.today()

    assert (await friend_client.get(f"/plan/{plan_id}")).status_code == 404
    async with get_pool().connection() as conn:
        plans = PlanRepository(conn, friend)
        assert await plans.get_plan(plan_id) is None
        assert await plans.get_workouts_for_date(plan_id, activity_date) == []
        assert await ActivityAnalysisRepository(conn, friend).list_for_week(plan_id, 1) == []
        summaries = WeeklySummaryRepository(conn, friend)
        assert await summaries.get_by_week(plan_id, 1) is None
        with pytest.raises(LookupError):
            await summaries.upsert(plan_id, 1, "intruder")


async def test_plan_rebases_are_invisible_to_another_runner(friend_client, seeded_plan, runner_id):
    from app.db.repositories import PlanRepository
    import pytest

    plan_id = seeded_plan["plan_id"]
    friend = await make_runner(FRIEND)
    async with get_pool().connection() as conn:
        await PlanRepository(conn, runner_id).log_rebase(plan_id, "vdot", "applied", None, {"changes": {"3": {}}})
        await conn.commit()
        assert await _count("plan_rebases", runner_id) == 1
        theirs = PlanRepository(conn, friend)
        assert await theirs.get_rebase_notice(plan_id) is None
        assert await theirs.dismiss_rebase_notices(plan_id) == 0
        assert await theirs.last_adherence_week(plan_id) == 0
        with pytest.raises(LookupError):
            await theirs.log_rebase(plan_id, "vdot", "applied", None, {})
        await conn.rollback()
    assert await _count("plan_rebases", friend) == 0
    assert (await friend_client.post(f"/plan/{plan_id}/rebase/dismiss")).status_code == 404
    assert (await friend_client.post(f"/plan/{plan_id}/redo")).status_code == 404


async def test_uploaded_runs_are_private_to_their_runner(commenting_client, friend_client, runner_id):
    from tests.fit_files import fit_file

    data = fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), records=[(0, 0), (60, 200)])
    await commenting_client.post("/runs/upload", content=data)

    assert (await friend_client.get("/runs")).json() == {"runs": []}
    # The same file from another Runner is their own run, not a duplicate of the first.
    assert (await friend_client.post("/runs/upload", content=data)).json()["duplicate"] is False
    assert await _count("runs", runner_id) == 1
    async with get_pool().connection() as conn:
        from app.db.repositories import RunRepository

        (mine,) = await RunRepository(conn, runner_id).list_recent(10)
        theirs = RunRepository(conn, await make_runner(FRIEND))
        assert await theirs.get(mine.id) is None
        assert await theirs.laps(mine.id) == []
        assert await theirs.records(mine.id) == []


async def test_garmin_pull_state_is_private_to_its_runner(runner_id):
    from app.db.connection import get_pool
    from app.db.repositories import GarminSyncRepository

    async with get_pool().connection() as conn:
        mine = GarminSyncRepository(conn, runner_id)
        theirs = GarminSyncRepository(conn, await make_runner(FRIEND))
        assert await mine.claim(600)
        await mine.finish("key_rejected", 600)
        await mine.take(101)

        assert await theirs.state() == (None, None)
        assert await theirs.attempted([101]) == {}
        assert await theirs.claim(600)  # my wait does not hold them back


async def test_another_runners_run_cannot_be_opened_or_commented(commenting_client, friend_client, runner_id):
    from tests.fit_files import fit_file

    await commenting_client.post("/runs/upload", content=fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), records=[(0, 0), (60, 200)]))
    (mine,) = (await commenting_client.get("/runs")).json()["runs"]
    assert (await friend_client.get(f"/runs/{mine['id']}")).status_code == 404
    assert (await friend_client.post(f"/runs/{mine['id']}/comment")).status_code == 404
