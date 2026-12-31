"""One stored run with its day's Planned workout and Laps: its page and its Run comment (#123)."""
from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.matching import MatchResult, match_activity_to_workout
from app.agent.run_comment import write_comment
from app.ai.client import AIClient
from app.api.ingest import write_summary
from app.api.run_analysis import store_analysis
from app.db.repositories import ActivityAnalysisRepository, PlanRepository, ProfileRepository, RunRepository
from app.models.lap import Lap
from app.models.run import Run


@dataclass
class RunContext:
    run: Run
    laps: list[Lap]
    analysis: dict | None  # the stored Match and Adherence
    match: MatchResult  # against the day's Planned workout; unmatched when the day has none
    plan: dict | None  # the latest Plan, with its Goal's VDOT, distance and target time

    @property
    def vdot(self) -> float | None:
        """The latest Goal's, which the target paces come from."""
        return float(self.plan["vdot"]) if self.plan and self.plan["vdot"] else None


async def load_run(conn: AsyncConnection, runner_id: UUID, run_id: int) -> RunContext:
    """Raises LookupError for a run that is not the Runner's."""
    runs = RunRepository(conn, runner_id)
    run = await runs.get(run_id)
    if run is None:
        raise LookupError
    plans = PlanRepository(conn, runner_id)
    plan_id = await plans.get_latest_plan_id()
    analysis = (await ActivityAnalysisRepository(conn, runner_id).by_run_ids([run_id])).get(run_id)
    stored_id = analysis["matched_workout_id"] if analysis else None
    candidates = []
    # Labels already judged belong to the workout they were judged against, even under a newer Plan.
    if plan_id and not (stored_id and analysis["pace_adherence"]):
        candidates = await plans.get_workouts_for_date(plan_id, run.day)
    if not candidates and stored_id:
        candidates = [await plans.get_workout(stored_id)]
    plan = await plans.get_plan(plan_id) if plan_id else None
    return RunContext(
        run, await runs.laps(run_id), analysis, match_activity_to_workout(run, candidates), plan,
    )


async def comment_on_run(conn: AsyncConnection, runner_id: UUID, run_id: int, ai_client: AIClient) -> None:
    """Write the run's comment, and its Adherence when the day has a Planned workout, replacing the earlier
    ones. Commits. Raises LookupError for a run that is not the Runner's; any other failure leaves the run,
    its comment and its Adherence as they were."""
    runs = RunRepository(conn, runner_id)
    await runs.lock(run_id)  # a second request for the same run waits its turn
    context = await load_run(conn, runner_id, run_id)
    profile = await ProfileRepository(conn, runner_id).get()
    planned = context.match.workout
    try:
        comment, adherence = await write_comment(
            ai_client, context.run, context.laps, planned, profile, context.vdot, context.plan,
        )
        await runs.set_comment(run_id, comment)
        if planned is not None:
            await ActivityAnalysisRepository(conn, runner_id).delete_for_run(run_id)
            await store_analysis(conn, runner_id, context.run, context.match, adherence)
    except Exception:
        await conn.rollback()
        raise
    await conn.commit()
    if planned is not None and context.plan:
        await write_summary(conn, runner_id, context.plan["id"], planned.week_number, ai_client)
