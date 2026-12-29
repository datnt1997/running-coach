"""plan_weeks (#78): skeleton-only weeks next to detailed ones, through every reader."""
from datetime import date
from pathlib import Path

from app.agent.plan_edits import plan_days
from app.api.plan_edits import _rule_inputs, edit_snapshot
from app.db.connection import get_pool
from app.db.repositories import GoalRepository, PlanRepository


async def _mixed_plan(runner_id, seeded):
    """The seeded Plan (4 weeks, only week 1 has workouts): week 1 detailed, weeks 2-4 skeleton-only."""
    async with get_pool().connection() as conn:
        repo = PlanRepository(conn, runner_id)
        plan_id = seeded["plan_id"]
        await repo.insert_week(plan_id, 1, "base", 30, 9, "build")
        await repo.mark_detailed(plan_id, 1)
        await repo.insert_week(plan_id, 2, "base", 33, 10, "build")
        await repo.insert_week(plan_id, 3, "base", 26, 8, "cutback")
        await repo.insert_week(plan_id, 4, "taper", 20, 6, "race")
        await conn.commit()
    return plan_id


async def test_repository_reads_weeks_and_marks_one_detailed(runner_id, seeded_plan):
    plan_id = await _mixed_plan(runner_id, seeded_plan)
    async with get_pool().connection() as conn:
        repo = PlanRepository(conn, runner_id)
        weeks = await repo.get_weeks(plan_id)
        assert [(w["week_number"], w["detailed"]) for w in weeks] == [(1, True), (2, False), (3, False), (4, False)]
        assert weeks[1]["weekly_volume_km"] == 33 and weeks[1]["long_run_limit_km"] == 10
        assert weeks[2]["kind"] == "cutback"
        await repo.mark_detailed(plan_id, 2)
        await repo.mark_detailed(plan_id, 2)  # idempotent
        await conn.commit()
        assert [w["detailed"] for w in await repo.get_weeks(plan_id)] == [True, True, False, False]


async def test_plan_api_flags_skeleton_only_weeks(client, runner_id, seeded_plan):
    plan_id = await _mixed_plan(runner_id, seeded_plan)
    body = (await client.get(f"/plan/{plan_id}")).json()
    assert [(w["weekNumber"], w["detailed"], len(w["workouts"])) for w in body["weeks"]] == [
        (1, True, 1), (2, False, 0), (3, False, 0), (4, False, 0)]
    assert body["weeks"][1]["weeklyVolumeKm"] == 33
    assert body["weeks"][3]["phase"] == "taper"
    assert body["phaseBreakdown"] == {"base": 3, "taper": 1}


async def test_plan_without_week_rows_reads_as_all_detailed(client, seeded_plan):
    body = (await client.get(f"/plan/{seeded_plan['plan_id']}")).json()
    assert [(w["weekNumber"], w["detailed"]) for w in body["weeks"]] == [(1, True)]


async def test_plan_days_and_edit_snapshot_cover_skeleton_weeks(runner_id, seeded_plan):
    plan_id = await _mixed_plan(runner_id, seeded_plan)
    async with get_pool().connection() as conn:
        plan = await PlanRepository(conn, runner_id).get_plan(plan_id)
        goal = await GoalRepository(conn, runner_id).get(plan["goal_id"])
        inputs = await _rule_inputs(conn, runner_id, plan, goal, date.today())
    days = plan_days(plan["workouts"], plan["weeks"])
    assert set(days) == {1, 2, 3, 4} and days[2] == {} and days[1]
    assert inputs["skeleton_weeks"] == [2, 3, 4]
    snap = edit_snapshot(inputs, date.today(), "req", "msg")
    assert snap["skeleton_weeks"] == [2, 3, 4]
    assert snap["current"]["3"] == {}


async def test_edit_log_works_on_a_plan_with_skeleton_weeks(client, runner_id, seeded_plan):
    await _mixed_plan(runner_id, seeded_plan)
    assert (await client.get("/plan-edits")).json() == {"edits": []}


async def test_backfill_marks_existing_weeks_detailed(db_pool, runner_id, seeded_plan):
    sql = next(Path("app/db/migrations").glob("021_*.sql")).read_text()
    backfill = sql.split("-- backfill", 1)[1]
    async with get_pool().connection() as conn:
        await conn.execute(backfill.split("\n", 1)[1])
        cur = await conn.execute(
            "SELECT week_number, weekly_volume_km, kind, detailed_at IS NOT NULL FROM plan_weeks WHERE plan_id = %s",
            (seeded_plan["plan_id"],))
        assert [tuple(r) for r in await cur.fetchall()] == [(1, 8, "build", True)]
