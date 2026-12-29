import logging
from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel
from psycopg import AsyncConnection

from app.agent.planner import PlanGenerationError, generate_plan
from app.agent.validation import GoalOutOfScopeError, validate_goal
from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import GoalRepository, PlanRepository, ProfileRepository
from app.api.ingest import analyse_waiting
from app.api.plans import build_plan_response
from app.api.rebase import VDOT_EPSILON, rebase_if_diverged
from app.api.long_run import proven_long_run_km
from app.api.week_detailing import bring_up_to_date
from app.runs.stored import StoredRunSource
from app.runs.stored import get_run_source
from app.runs.source import RunSource
from app.timezone import runner_today
from app.hr_zones import profile_zones
from app.models.goal import MAX_LONGEST_RUN_KM, MAX_WEEKLY_KM, DayAvailability, GoalRequest, count_training_days
from app.models.plan import PlanResponse, PlanWeek, WorkoutSession

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/goal", status_code=202)
async def create_goal(
    goal: GoalRequest,
    background_tasks: BackgroundTasks,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> dict:
    today = date.today()  # one date for the lead-time check and the skeleton, even across midnight
    try:
        validate_goal(goal, today=today)
    except GoalOutOfScopeError as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "goal_out_of_scope", "message": exc.message},
        )

    goal_id = await GoalRepository(db, runner_id).insert(goal)
    await db.commit()

    background_tasks.add_task(_generate_plan_background, goal_id, goal, ai_client, runner_id, today)
    return {"goalId": str(goal_id), "status": "generating"}


async def _generate_plan_background(
    goal_id: UUID, goal: GoalRequest, ai_client: AIClient, runner_id: UUID, today: date | None = None
) -> None:
    from app.db.connection import get_pool

    pool = get_pool()
    async with pool.connection() as conn:
        try:
            profile = await ProfileRepository(conn, runner_id).get()
            # So the Plan is dated after the model answered: a run received meanwhile is older than it.
            await conn.commit()
            proven = await proven_long_run_km(StoredRunSource(conn, runner_id), today or date.today())
            await conn.commit()
            plan = await generate_plan(goal, client=ai_client, profile=profile, today=today, proven_long_run_km=proven)
            plan_repo = PlanRepository(conn, runner_id)
            plan_id = await plan_repo.insert_plan(
                goal_id=goal_id,
                total_weeks=plan.total_weeks,
                summary=plan.summary,
                start_date=plan.start_date,
                language=plan.language,
            )
            for week in plan.weeks:
                await plan_repo.insert_week(
                    plan_id, week.week_number, week.phase, week.weekly_volume_km, week.long_run_limit_km, week.kind
                )
                for workout in week.workouts:
                    await plan_repo.insert_workout(
                        plan_id=plan_id,
                        week_number=week.week_number,
                        phase=week.phase,
                        day=workout.day,
                        workout_type=workout.type,
                        distance_km=workout.distance_km,
                        pace_zone=workout.pace_zone,
                        notes=workout.notes,
                        segments=[s.model_dump(exclude_none=True) for s in workout.segments] if workout.segments else None,
                        strides=workout.strides,
                    )
                if week.detailed:
                    await plan_repo.mark_detailed(plan_id, week.week_number)
            await GoalRepository(conn, runner_id).update_status(goal_id, "ready")
            await conn.commit()
            await analyse_waiting(conn, runner_id, ai_client)
        except PlanGenerationError as exc:
            logger.error("Plan generation failed for goal %s: %s", goal_id, exc)
            try:
                await GoalRepository(conn, runner_id).update_status(goal_id, "failed")
                await conn.commit()
            except Exception:
                pass
        except Exception as exc:
            logger.error("Unexpected error for goal %s: %s", goal_id, exc, exc_info=True)
            try:
                await GoalRepository(conn, runner_id).update_status(goal_id, "failed")
                await conn.commit()
            except Exception:
                pass


@router.get("/goals")
async def list_goals(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    rows = await GoalRepository(db, runner_id).list_all()
    goals = []
    for row in rows:
        tt = row["target_time"]
        total_secs = int(tt.total_seconds())
        h, remainder = divmod(total_secs, 3600)
        m, s = divmod(remainder, 60)
        goals.append({
            "goalId": str(row["id"]),
            "distance": row["distance"],
            "targetTime": f"{h}:{m:02d}:{s:02d}",
            "raceDate": row["race_date"].isoformat(),
            "vdot": row["vdot"],
            "weeklyAvailability": row["weekly_availability"],
            "daysPerWeek": count_training_days(
                [DayAvailability.model_validate(d) for d in row["weekly_availability"]]
            ),
            "planStatus": row["plan_status"],
            "createdAt": row["created_at"].isoformat(),
        })
    return {"goals": goals}


@router.get("/goal/{goal_id}/plan")
async def get_goal_plan(
    goal_id: UUID,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> JSONResponse:
    goal_row = await GoalRepository(db, runner_id).get(goal_id)
    if goal_row is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "goal_not_found", "message": "Goal not found"},
        )

    status = goal_row["plan_status"]

    if status == "generating":
        return JSONResponse(
            status_code=202,
            content={"goalId": str(goal_id), "status": "generating"},
        )

    if status == "failed":
        return JSONResponse(
            status_code=200,
            content={
                "goalId": str(goal_id),
                "status": "failed",
                "error": "plan_generation_failed",
            },
        )

    # status == "ready"
    plan = await PlanRepository(db, runner_id).get_plan_by_goal_id(goal_id)
    if plan is None:
        raise HTTPException(status_code=500, detail="Plan marked ready but not found in DB")
    plan = await bring_up_to_date(db, runner_id, plan, ai_client, run_source, today)

    zones = profile_zones(await ProfileRepository(db, runner_id).get())
    response_data = build_plan_response(plan, zones).model_dump(mode="json", by_alias=True)
    response_data["status"] = "ready"
    return JSONResponse(status_code=200, content=response_data)


class FitnessRefresh(BaseModel):
    """What the fitness chat reports when the runner refreshes their fitness (same limits as the Goal)."""
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    vdot: float = Field(..., ge=15, le=90)
    weekly_km: float = Field(..., ge=0, le=MAX_WEEKLY_KM)
    longest_run_km: float = Field(..., ge=0, le=MAX_LONGEST_RUN_KM)

    @model_validator(mode="after")
    def _longest_run_fits_in_the_week(self):
        if self.longest_run_km > self.weekly_km:
            raise ValueError("longestRunKm cannot be more than weeklyKm")
        return self


@router.put("/goal/{goal_id}/vdot")
async def refresh_goal_vdot(
    goal_id: UUID,
    body: FitnessRefresh,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> dict:
    """Runner-initiated VDOT refresh (the fitness chat's result): update the Goal's VDOT and current load, then
    rebase the Plan's skeleton-only weeks. A new VDOT also asks for the Detailed weeks that have not started to
    be redone on the next read of the Plan. The Goal's race, distance and time never change."""
    goals = GoalRepository(db, runner_id)
    before = await goals.get(goal_id)
    if not await goals.update_fitness(goal_id, body.vdot, body.weekly_km, body.longest_run_km):
        raise HTTPException(status_code=404, detail={"error": "goal_not_found", "message": "Goal not found"})
    plans = PlanRepository(db, runner_id)
    plan = await plans.get_plan_by_goal_id(goal_id)
    if plan is not None and (before["vdot"] is None or abs(body.vdot - before["vdot"]) > VDOT_EPSILON):
        await plans.request_redo(plan["id"], today)
    await db.commit()
    rebased = False
    if plan is not None:
        known = (plan["rebase_notice"] or {}).get("id")
        after = (await rebase_if_diverged(db, runner_id, plan, run_source, today))["rebase_notice"]
        rebased = after is not None and after["id"] != known
    return {"goalId": str(goal_id), "vdot": body.vdot, "rebased": rebased}


@router.delete("/goal/{goal_id}")
async def delete_goal(
    goal_id: UUID,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
) -> dict:
    deleted = await GoalRepository(db, runner_id).delete(goal_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={"error": "goal_not_found", "message": "Goal not found"},
        )
    await db.commit()
    return {"deleted": True}
