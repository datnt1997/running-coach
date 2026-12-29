"""Reading the proof of the Runner's long run for the Plan's Long run limits (app/agent/long_run.py)."""
import logging
from datetime import date, timedelta
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.long_run import PROOF_WINDOW_DAYS, clamp_week_limits, proven_longest_km
from app.db.repositories import GoalRepository
from app.runs.source import RunSource

logger = logging.getLogger(__name__)


async def proven_long_run_km(run_source: RunSource, today: date) -> float | None:
    """The longest recent run that still proves the Runner's long run; None when there is none or the runs
    cannot be read (then the Daniels share holds, which is the safe side)."""
    try:
        runs = await run_source.runs_between(today - timedelta(days=PROOF_WINDOW_DAYS - 1), today)
    except Exception:
        logger.warning("Could not read runs to prove the long run; the Daniels share holds", exc_info=True)
        return None
    return proven_longest_km(runs, today)


async def with_current_limits(
    db: AsyncConnection, runner_id: UUID, plan: dict, run_source: RunSource, today: date,
) -> dict:
    """The Plan with its weeks' Long run limits held to today's proof. Reads only; nothing is stored."""
    goal = await GoalRepository(db, runner_id).get(plan["goal_id"])
    if goal is None or not plan.get("weeks"):
        return plan
    proven = await proven_long_run_km(run_source, today)
    return {**plan, "weeks": clamp_week_limits(plan["weeks"], goal["distance"], goal["vdot"], proven)}
