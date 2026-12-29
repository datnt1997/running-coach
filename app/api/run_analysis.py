"""The stored result of a run: its Match, and the Adherence when the Runner asked for it."""
import logging
from datetime import timedelta
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.analyzer import AnalysisGenerationError, analyze_activity
from app.agent.matching import MatchResult, match_activity_to_workout
from app.ai.client import AIClient
from app.db.repositories import ActivityAnalysisRepository, PlanRepository, ProfileRepository
from app.hr_zones import profile_zones, zone_for_bpm
from app.models.run import Run

logger = logging.getLogger(__name__)


async def store_analysis(
    conn: AsyncConnection, runner_id: UUID, plan_id: UUID, run: Run, ai_client: AIClient | None = None
) -> MatchResult:
    """Match a run to a planned workout and store the result. A matched run is analysed only when
    an AI client is given (the Runner asked); without one its Adherence stays empty.

    Does not commit. Returns the Match."""
    candidates = await PlanRepository(conn, runner_id).get_workouts_for_date(plan_id, run.day)
    match = match_activity_to_workout(run, candidates)

    avg_pace: timedelta | None = None
    if run.pace_sec_per_km is not None:
        avg_pace = timedelta(seconds=int(run.pace_sec_per_km))

    profile = await ProfileRepository(conn, runner_id).get()
    zones = profile_zones(profile)
    avg_hr_zone = zone_for_bpm(run.average_heartrate, zones)
    pace_adh = hr_adh = load_adh = None

    if ai_client is not None and match.matched and match.workout is not None:
        try:
            result = await analyze_activity(match.workout, run, ai_client, profile)
            pace_adh = result.get("pace_adherence")
            hr_adh = result.get("hr_adherence")
            if zones is None or run.average_heartrate is None or hr_adh == "unavailable":
                hr_adh = None  # no honest comparison: never store a placeholder
            load_adh = result.get("load_adherence")
        except AnalysisGenerationError as exc:
            logger.error("Analysis failed for activity %s: %s", run.id, exc)

    await ActivityAnalysisRepository(conn, runner_id).insert(
        run_id=run.id,
        matched_workout_id=match.workout.id if match.workout else None,
        activity_date=run.day,
        distance_km=run.distance_m / 1000,
        avg_pace_per_km=avg_pace,
        avg_hr_zone=avg_hr_zone,
        avg_hr_bpm=run.average_heartrate,
        pace_adherence=pace_adh,
        hr_adherence=hr_adh,
        load_adherence=load_adh,
        mismatch=match.mismatch,
    )
    return match
