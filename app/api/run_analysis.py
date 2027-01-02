"""The stored result of a run: its Match, and the Adherence when the Runner asked for a Run comment."""
from datetime import timedelta
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.matching import MatchResult
from app.db.repositories import ActivityAnalysisRepository, ProfileRepository
from app.hr_zones import profile_zones, zone_for_bpm
from app.models.run import Run


async def store_analysis(
    conn: AsyncConnection, runner_id: UUID, run: Run, match: MatchResult, adherence: dict | None = None
) -> None:
    """Store a run's Match, with the Adherence codes when they were judged. Does not commit."""
    avg_pace: timedelta | None = None
    if run.pace_sec_per_km is not None:
        avg_pace = timedelta(seconds=int(run.pace_sec_per_km))

    zones = profile_zones(await ProfileRepository(conn, runner_id).get())
    adherence = adherence or {}
    hr_adh = adherence.get("hr_adherence")
    if zones is None or run.average_heartrate is None or hr_adh == "unavailable":
        hr_adh = None  # no honest comparison: never store a placeholder

    await ActivityAnalysisRepository(conn, runner_id).insert(
        run_id=run.id,
        matched_workout_id=match.workout.id if match.workout else None,
        activity_date=run.day,
        distance_km=run.distance_m / 1000,
        avg_pace_per_km=avg_pace,
        avg_hr_zone=zone_for_bpm(run.average_heartrate, zones),
        avg_hr_bpm=run.average_heartrate,
        pace_adherence=adherence.get("pace_adherence"),
        hr_adherence=hr_adh,
        load_adherence=adherence.get("load_adherence"),
        mismatch=match.mismatch,
    )
