"""Week progress (#95): computed on every read from the stored runs; calls neither Garmin nor the AI."""
import asyncio
from datetime import date, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends
from psycopg import AsyncConnection

from app.agent.plan_edits import plan_days
from app.agent.validation import week_anchors, week_volume
from app.agent.week_progress import RecordedRun, week_on, week_progress
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import GoalRepository, PlanEditRepository, PlanRepository
from app.runs.source import RunSource
from app.runs.stored import get_run_source
from app.timezone import runner_today

router = APIRouter()


@router.get("/week-progress")
async def get_week_progress(
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> dict:
    """`progress` is null without a Plan, before it starts and after it ends."""
    plans = PlanRepository(db, runner_id)
    plan_id = await plans.get_latest_plan_id()
    plan = await plans.get_plan(plan_id) if plan_id else None
    week = week_on(plan["start_date"], plan["total_weeks"], today) if plan else None
    if week is None:
        return {"progress": None}
    edit_volumes = (await PlanEditRepository(db, runner_id).plan_history(plan_id))[0]
    days = plan_days(plan["workouts"]).get(week, {})
    volume = week_volume(week_anchors(plan["weeks"], edit_volumes)[0], week, days)
    first = plan["start_date"] + timedelta(weeks=week - 1)
    runs = [
        RecordedRun(run, await run_source.records(run.id))
        for run in await run_source.runs_between(first, first + timedelta(days=6))
    ]
    goal = await GoalRepository(db, runner_id).get(plan["goal_id"])
    # In a thread: cutting long runs' records into stretches takes long enough to hold up other requests.
    progress = await asyncio.to_thread(
        week_progress, week_number=week, volume_km=volume, workouts=[w for day in days.values() for w in day],
        vdot=float(goal["vdot"]), runs=runs, has_runs=await run_source.has_runs(),
    )
    return {"progress": progress}
