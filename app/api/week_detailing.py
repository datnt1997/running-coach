"""Lazy week detailing (#80, ADR 0003): skeleton-only weeks near today are written when the Plan is read."""
import logging
from datetime import date
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.long_run import clamp_week_limits
from app.api.long_run import proven_long_run_km, with_current_limits
from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from app.agent.week_detail import (
    build_detail_messages, due_weeks, parse_week_details, redo_batch, redo_eligible,
)
from app.ai.client import AIClient
from app.ai.tools import TOOLS
from app.api.rebase import rebase_if_diverged
from app.api.recent_activities import recent_activities
from app.db.repositories import (
    ChatMessageRepository, GoalRepository, PlanRepository, ProfileFactRepository, ProfileRepository,
)
from app.models.goal import goal_request_from_row
from app.models.plan import WorkoutSession
from app.runs.source import RunSource

logger = logging.getLogger(__name__)

RUNNER_MESSAGES = 10  # latest runner chat messages the prompt shows, for reported pain or fatigue


async def _generate_details(
    db: AsyncConnection, runner_id: UUID, plan: dict, weeks: list[dict], ai_client: AIClient,
    run_source: RunSource, today: date,
) -> dict[int, list[WorkoutSession]]:
    """One AI call for the workouts of `weeks`. Raises on an AI error or malformed output."""
    goal_row = await GoalRepository(db, runner_id).get(plan["goal_id"])
    goal = goal_request_from_row(goal_row)
    profile = await ProfileRepository(db, runner_id).get()
    activities = await recent_activities(db, runner_id, run_source)
    messages = await ChatMessageRepository(db, runner_id).list_recent_runner(RUNNER_MESSAGES)
    facts = await ProfileFactRepository(db, runner_id).list_all()
    for w in weeks:  # a backfilled week has no stored Long run limit: the formula on its volume holds
        if w["long_run_limit_km"] is None:
            w["long_run_limit_km"] = long_run_limit_km(w["weekly_volume_km"], long_run_pace_sec_per_km(goal.vdot), goal.distance)
    # held to what the Runner's runs prove today, so a Runner on a break is not given the raised limit
    weeks = clamp_week_limits(weeks, goal.distance, goal.vdot, await proven_long_run_km(run_source, today))

    response = await ai_client.generate(
        build_detail_messages(goal, weeks, plan["start_date"], today, profile, activities, messages, facts),
        tools=TOOLS,
    )
    if not response.tool_calls:
        raise ValueError("AI did not return a detail_plan_weeks tool call")
    return parse_week_details(response.tool_calls[0].arguments, weeks, goal.vdot)


async def _insert(repo: PlanRepository, plan_id: UUID, week: dict, runs: list[WorkoutSession]) -> None:
    for run in runs:
        await repo.insert_workout(
            plan_id=plan_id, week_number=week["week_number"], phase=week["phase"], day=run.day,
            workout_type=run.type, distance_km=run.distance_km, pace_zone=run.pace_zone, notes=run.notes,
            segments=[s.model_dump(exclude_none=True) for s in run.segments] if run.segments else None, strides=run.strides,
        )


async def redo_weeks(
    db: AsyncConnection, runner_id: UUID, plan: dict, ai_client: AIClient, run_source: RunSource, today: date,
) -> dict:
    """Rewrite one batch of the Detailed weeks a VDOT refresh asked to redo (#87), then return the Plan as it
    is now.

    One AI call per request (`redo_batch`); the weeks left are still `redo_pending`. A week that may no longer
    change drops its request. A failure is logged, keeps the old workouts and puts the batch aside for
    `REDO_RETRY_AFTER_SECONDS`. Never raises.
    """
    if not any(w["redo_pending"] for w in plan["weeks"]):
        return plan
    repo = PlanRepository(db, runner_id)
    plan_id = plan["id"]

    async def eligible(numbers: list[int]) -> list[int]:
        matched = {week for week, _ in await repo.matched_days(plan_id)}
        return redo_eligible(numbers, plan["start_date"], today, await repo.edited_weeks(plan_id), matched)

    try:
        await db.rollback()  # end the read's transaction; the weeks are locked in a fresh one
        locked = await repo.lock_redo_weeks(plan_id)
        allowed = await eligible([w["week_number"] for w in locked])
        to_clear = [w["week_number"] for w in locked if w["week_number"] not in allowed]
        weeks = redo_batch([w for w in locked if w["week_number"] in allowed])
        if weeks:
            numbers = [w["week_number"] for w in weeks]
            try:
                async with db.transaction():  # a savepoint: a failure is recorded with the weeks still locked
                    details = await _generate_details(db, runner_id, plan, weeks, ai_client, run_source, today)
                    # An edit or a run may have landed while the model was writing: check again under the
                    # Plan's lock, which an edit confirm also takes.
                    await repo.lock_plan(plan_id)
                    still = await eligible(numbers)
                    for w in weeks:
                        if w["week_number"] in still and await repo.delete_week_workouts(plan_id, w["week_number"]):
                            await _insert(repo, plan_id, w, details[w["week_number"]])
                to_clear += numbers
            except Exception:
                logger.error(
                    "Redoing weeks %s of plan %s failed; their workouts are kept", numbers, plan_id, exc_info=True
                )
                await repo.mark_redo_failed(plan_id, numbers)
        await repo.clear_redo(plan_id, to_clear)
        await db.commit()
    except Exception:
        logger.error("Redoing weeks of plan %s failed; their workouts are kept", plan_id, exc_info=True)
        await db.rollback()
    return await repo.get_plan(plan_id)


async def detail_weeks(
    db: AsyncConnection, runner_id: UUID, plan: dict, wanted: list[int], ai_client: AIClient,
    run_source: RunSource, today: date,
) -> bool:
    """Write the skeleton-only weeks among `wanted` in one AI call; True when they are now detailed.

    The weeks are locked first, so a concurrent read waits and then finds them detailed (the call happens once).
    A failure is logged, marks the weeks failed and leaves them skeleton-only; it never raises.
    """
    repo = PlanRepository(db, runner_id)
    plan_id = plan["id"]
    weeks: list[dict] = []
    try:
        weeks = await repo.lock_skeleton_weeks(plan_id, wanted)
        if not weeks:
            await db.rollback()
            return True
        details = await _generate_details(db, runner_id, plan, weeks, ai_client, run_source, today)
        for w in weeks:
            await _insert(repo, plan_id, w, details[w["week_number"]])
            await repo.mark_detailed(plan_id, w["week_number"])
        await db.commit()
        return True
    except Exception:
        logger.error(
            "Detailing weeks %s of plan %s failed; they stay skeleton-only", wanted, plan_id, exc_info=True
        )
        try:
            await db.rollback()
            await repo.mark_detail_failed(plan_id, [w["week_number"] for w in weeks] or wanted)
            await db.commit()
        except Exception:
            logger.error("Could not record the detailing failure of plan %s", plan_id, exc_info=True)
        return False


async def detail_due_weeks(
    db: AsyncConnection, runner_id: UUID, plan: dict, ai_client: AIClient, run_source: RunSource, today: date,
) -> dict:
    """Detail the Plan's due weeks, then return the Plan as it is now. Called when the Plan is read."""
    wanted = due_weeks(plan["weeks"], plan["start_date"], today)
    if not wanted:
        return plan
    await db.rollback()  # end the read's transaction; the weeks are locked in a fresh one
    await detail_weeks(db, runner_id, plan, wanted, ai_client, run_source, today)
    return await PlanRepository(db, runner_id).get_plan(plan["id"])


async def bring_up_to_date(
    db: AsyncConnection, runner_id: UUID, plan: dict, ai_client: AIClient, run_source: RunSource, today: date,
) -> dict:
    """What a read of the Plan does before showing it: rebase, detail the due weeks, redo the weeks a VDOT
    refresh asked for. Returns the Plan as it is now."""
    plan = await rebase_if_diverged(db, runner_id, plan, run_source, today)
    plan = await detail_due_weeks(db, runner_id, plan, ai_client, run_source, today)
    plan = await redo_weeks(db, runner_id, plan, ai_client, run_source, today)
    return await with_current_limits(db, runner_id, plan, run_source, today)
