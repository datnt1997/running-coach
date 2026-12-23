"""The one way a run file becomes a run of the Runner's, whether it was uploaded or downloaded."""
import logging
from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.analyzer import build_weekly_summary
from app.ai.client import AIClient
from app.api.run_analysis import store_analysis
from app.db.repositories import (
    ActivityAnalysisRepository,
    PlanRepository,
    RunRepository,
    WeeklySummaryRepository,
)
from app.runs.fit import ParsedRun

logger = logging.getLogger(__name__)


@dataclass
class IngestResult:
    run_id: int
    duplicate: bool  # the run was already stored
    matched: bool  # this call matched it to a Planned workout
    added: bool = False  # the run was already stored and this call gave it data it lacked


async def ingest_run(
    conn: AsyncConnection, runner_id: UUID, parsed: ParsedRun, ai_client: AIClient
) -> IngestResult:
    """Store a run, match and analyse it, and write its week's summary. Commits.

    A run is stored once and analysed once. It is committed before the analysis, so when the
    analysis fails (this raises) receiving the run again analyses it. Without a Plan the run is
    only stored: `analyse_waiting` analyses it once there is one.
    """
    run_id, new, added = await RunRepository(conn, runner_id).save(parsed)
    await conn.commit()
    matched = await _analyse(conn, runner_id, run_id, ai_client)
    return IngestResult(run_id, duplicate=not new, matched=matched, added=added)


async def analyse_waiting(conn: AsyncConnection, runner_id: UUID, ai_client: AIClient) -> int:
    """Analyse the runs that were stored before the latest Plan existed and have no analysis.

    Commits run by run. A run that fails is logged and left for the next call. Returns how many
    were matched to a Planned workout.
    """
    waiting = await RunRepository(conn, runner_id).stored_before_the_latest_plan_without_analysis()
    await conn.commit()
    matched = 0
    for run_id in waiting:
        try:
            matched += await _analyse(conn, runner_id, run_id, ai_client)
        except Exception:
            await conn.rollback()
            logger.exception("Could not analyse stored run %s", run_id)
    return matched


async def _analyse(conn: AsyncConnection, runner_id: UUID, run_id: int, ai_client: AIClient) -> bool:
    """Match and analyse a stored run against the latest Plan, unless it already is. Commits.
    True when this call matched it to a Planned workout."""
    runs = RunRepository(conn, runner_id)
    await runs.lock(run_id)  # a second reader of the same run waits, then finds the analysis
    plan_id = await PlanRepository(conn, runner_id).get_latest_plan_id()
    if plan_id is None or await ActivityAnalysisRepository(conn, runner_id).by_run_ids([run_id]):
        await conn.commit()
        return False
    match = await store_analysis(conn, runner_id, plan_id, await runs.get(run_id), ai_client)
    await conn.commit()

    if match.matched and match.workout is not None:
        week = match.workout.week_number
        try:
            summary = await build_weekly_summary(plan_id, week, conn, runner_id, ai_client)
            await WeeklySummaryRepository(conn, runner_id).upsert(plan_id, week, summary)
            await conn.commit()
        except Exception:
            await conn.rollback()
            logger.exception("Weekly summary failed")
    return match.matched
