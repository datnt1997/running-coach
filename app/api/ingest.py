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

# Paused: no screen shows the Weekly summary. #127 brings it back behind a button.
WEEKLY_SUMMARY_ENABLED = False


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
        await _write_summary(conn, runner_id, plan_id, match.workout.week_number, ai_client)
    return match.matched


async def _write_summary(conn: AsyncConnection, runner_id: UUID, plan_id: UUID, week: int, ai_client: AIClient) -> None:
    """The week's summary after a matched run. A failure is logged and never fails the run."""
    if not WEEKLY_SUMMARY_ENABLED:
        return
    try:
        summary = await build_weekly_summary(plan_id, week, conn, runner_id, ai_client)
        await WeeklySummaryRepository(conn, runner_id).upsert(plan_id, week, summary)
        await conn.commit()
    except Exception:
        await conn.rollback()
        logger.exception("Weekly summary failed")


class AnalyseRefused(Exception):
    """A stored run cannot be analysed now; `code` says why (the API answers 409 with it)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class AnalysisFailed(Exception):
    """The model gave no analysis; nothing was stored."""


async def analyse_stored_run(conn: AsyncConnection, runner_id: UUID, run_id: int, ai_client: AIClient) -> None:
    """Analyse one stored run on request (#110). Commits.

    A run is analysed when it has no analysis, when it was stored unmatched, or when its analysis came out empty;
    the old row is replaced. Raises LookupError for a run that is not the Runner's, AnalyseRefused (`no_plan`,
    `no_matching_workout`, `already_analysed`) and AnalysisFailed; in each case the run is left as it was.
    A run on a day with no Planned workout is refused: the analysis compares the run with its workout.
    """
    runs = RunRepository(conn, runner_id)
    run = await runs.get(run_id)
    if run is None:
        raise LookupError
    await runs.lock(run_id)  # a second request for the same run waits, then finds the analysis
    plans, analyses = PlanRepository(conn, runner_id), ActivityAnalysisRepository(conn, runner_id)
    plan_id = await plans.get_latest_plan_id()
    if plan_id is None:
        raise AnalyseRefused("no_plan")
    existing = (await analyses.by_run_ids([run_id])).get(run_id)
    if existing and existing["matched_workout_id"] is not None and existing["pace_adherence"] is not None:
        raise AnalyseRefused("already_analysed")
    if not await plans.get_workouts_for_date(plan_id, run.day):
        raise AnalyseRefused("no_matching_workout")
    if existing:
        await analyses.delete_for_run(run_id)
    try:
        match = await store_analysis(conn, runner_id, plan_id, run, ai_client)
        stored = (await analyses.by_run_ids([run_id])).get(run_id)
        if stored is None or stored["pace_adherence"] is None:  # store_analysis logs a failed analysis and goes on
            raise AnalysisFailed
    except Exception:
        await conn.rollback()
        raise
    await conn.commit()
    if match.workout is not None:
        await _write_summary(conn, runner_id, plan_id, match.workout.week_number, ai_client)
