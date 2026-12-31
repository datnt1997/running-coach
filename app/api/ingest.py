"""The one way a run file becomes a run of the Runner's, whether it was uploaded or downloaded."""
import logging
from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.analyzer import build_weekly_summary
from app.agent.matching import match_activity_to_workout
from app.ai.client import AIClient
from app.api.run_analysis import store_analysis
from app.db.repositories import (
    ActivityAnalysisRepository,
    PlanRepository,
    RunRepository,
    WeeklySummaryRepository,
)
from app.runs.fit import ParsedRun
from app.weather.client import WeatherClient

logger = logging.getLogger(__name__)

# Paused: no screen shows the Weekly summary. #127 brings it back behind a button.
WEEKLY_SUMMARY_ENABLED = False


@dataclass
class IngestResult:
    run_id: int
    duplicate: bool  # the run was already stored
    matched: bool  # this call matched it to a Planned workout
    added: bool = False  # the run was already stored and this call gave it data it lacked


async def ingest_run(
    conn: AsyncConnection, runner_id: UUID, parsed: ParsedRun, weather: WeatherClient | None = None
) -> IngestResult:
    """Store a run, its Match and its weather. Commits. No AI call: the Runner asks for the comment.

    A run is stored once and matched once. It is committed before the Match, so when matching
    fails (this raises) receiving the run again matches it. Without a Plan the run is only
    stored: `match_waiting` matches it once there is one.
    """
    run_id, new, added = await RunRepository(conn, runner_id).save(parsed)
    await conn.commit()
    matched = await _match(conn, runner_id, run_id)
    if weather is not None and await _add_weather(conn, runner_id, run_id, parsed, weather):
        added = added or not new
    return IngestResult(run_id, duplicate=not new, matched=matched, added=added)


async def _add_weather(
    conn: AsyncConnection, runner_id: UUID, run_id: int, parsed: ParsedRun, client: WeatherClient
) -> bool:
    """Give a stored run the weather it lacks. Commits. Whether this call did. It comes last and a
    failure is only logged, so a slow or failed call costs the run nothing."""
    if parsed.start_position is None:
        return False
    try:
        runs = RunRepository(conn, runner_id)
        run = await runs.get(run_id)
        await conn.commit()  # no transaction stays open during the call
        if run.weather is not None:
            return False
        weather = await client.fetch(parsed.start_position, parsed.started_at, parsed.ended_at)
        if weather is None:
            return False
        stored = await runs.set_weather(run_id, weather)
        await conn.commit()
        return stored
    except Exception as exc:  # no traceback: an HTTP error quotes the position
        await conn.rollback()
        logger.warning("Could not add the weather to run %s: %s", run_id, type(exc).__name__)
        return False


async def match_waiting(conn: AsyncConnection, runner_id: UUID) -> int:
    """Match the runs that were stored before the latest Plan existed and have no Match stored.

    Commits run by run. A run that fails is logged and left for the next call. Returns how many
    were matched to a Planned workout.
    """
    waiting = await RunRepository(conn, runner_id).stored_before_the_latest_plan_without_analysis()
    await conn.commit()
    matched = 0
    for run_id in waiting:
        try:
            matched += await _match(conn, runner_id, run_id)
        except Exception:
            await conn.rollback()
            logger.exception("Could not match stored run %s", run_id)
    return matched


async def _match(conn: AsyncConnection, runner_id: UUID, run_id: int) -> bool:
    """Match a stored run against the latest Plan, unless that is done already. Commits.
    True when this call matched it to a Planned workout."""
    runs = RunRepository(conn, runner_id)
    await runs.lock(run_id)  # a second reader of the same run waits, then finds the Match
    plan_id = await PlanRepository(conn, runner_id).get_latest_plan_id()
    if plan_id is None or await ActivityAnalysisRepository(conn, runner_id).by_run_ids([run_id]):
        await conn.commit()
        return False
    run = await runs.get(run_id)
    match = match_activity_to_workout(run, await PlanRepository(conn, runner_id).get_workouts_for_date(plan_id, run.day))
    await store_analysis(conn, runner_id, run, match)
    await conn.commit()
    return match.matched


async def write_summary(conn: AsyncConnection, runner_id: UUID, plan_id: UUID, week: int, ai_client: AIClient) -> None:
    """The week's summary after an analysed run. A failure is logged and never fails the analysis."""
    if not WEEKLY_SUMMARY_ENABLED:
        return
    try:
        summary = await build_weekly_summary(plan_id, week, conn, runner_id, ai_client)
        await WeeklySummaryRepository(conn, runner_id).upsert(plan_id, week, summary)
        await conn.commit()
    except Exception:
        await conn.rollback()
        logger.exception("Weekly summary failed")
