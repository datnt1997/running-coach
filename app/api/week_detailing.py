"""Lazy week detailing (#80, ADR 0003): skeleton-only weeks near today are written when the Plan is read."""
import logging
from datetime import date
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.week_detail import build_detail_messages, due_weeks, parse_week_details
from app.ai.client import AIClient
from app.ai.tools import TOOLS
from app.api.plan_chat import _recent_activities
from app.db.repositories import (
    ChatMessageRepository, GoalRepository, PlanRepository, ProfileFactRepository, ProfileRepository,
)
from app.models.goal import GoalRequest
from app.strava.client import StravaClient

logger = logging.getLogger(__name__)

RUNNER_MESSAGES = 10  # latest runner chat messages the prompt shows, for reported pain or fatigue


def _goal_request(row: dict) -> GoalRequest:
    secs = int(row["target_time"].total_seconds())
    return GoalRequest.model_validate({
        "distance": row["distance"],
        "targetTime": f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}",
        "raceDate": row["race_date"],
        "weeklyAvailability": row["weekly_availability"],
        "injuryHistory": row["injury_history"],
        "vdot": row["vdot"],
        "weeklyKm": row["weekly_km"],
        "longestRunKm": row["longest_run_km"],
    })


async def detail_weeks(
    db: AsyncConnection, runner_id: UUID, plan: dict, wanted: list[int], ai_client: AIClient,
    strava_client: StravaClient, today: date,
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
        goal_row = await GoalRepository(db, runner_id).get(plan["goal_id"])
        goal = _goal_request(goal_row)
        profile = await ProfileRepository(db, runner_id).get()
        activities = await _recent_activities(db, runner_id, strava_client)
        messages = [m["content"] for m in await ChatMessageRepository(db, runner_id).list_recent(RUNNER_MESSAGES * 2)
                    if m["role"] == "user"][-RUNNER_MESSAGES:]
        facts = await ProfileFactRepository(db, runner_id).list_all()

        response = await ai_client.generate(
            build_detail_messages(goal, weeks, plan["start_date"], today, profile, activities, messages, facts),
            tools=TOOLS,
        )
        if not response.tool_calls:
            raise ValueError("AI did not return a detail_plan_weeks tool call")
        details = parse_week_details(response.tool_calls[0].arguments, weeks, goal.vdot)
        for w in weeks:
            for run in details[w["week_number"]]:
                await repo.insert_workout(
                    plan_id=plan_id, week_number=w["week_number"], phase=w["phase"], day=run.day,
                    workout_type=run.type, distance_km=run.distance_km, pace_zone=run.pace_zone, notes=run.notes,
                    segments=[s.model_dump() for s in run.segments] if run.segments else None, strides=run.strides,
                )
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
    db: AsyncConnection, runner_id: UUID, plan: dict, ai_client: AIClient, strava_client: StravaClient, today: date,
) -> dict:
    """Detail the Plan's due weeks, then return the Plan as it is now. Called when the Plan is read."""
    wanted = due_weeks(plan["weeks"], plan["start_date"], today)
    if not wanted:
        return plan
    await db.rollback()  # end the read's transaction; the weeks are locked in a fresh one
    await detail_weeks(db, runner_id, plan, wanted, ai_client, strava_client, today)
    return await PlanRepository(db, runner_id).get_plan(plan["id"])
