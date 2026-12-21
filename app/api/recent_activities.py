"""The runner's latest runs for prompts: shared by the Plan chat and lazy week detailing."""
import logging
from uuid import UUID

from psycopg import AsyncConnection

from app.db.repositories import ActivityAnalysisRepository
from app.runs.source import RunSource

logger = logging.getLogger(__name__)

RECENT_ACTIVITIES = 10  # latest Activities listed in a prompt


async def recent_activities(db: AsyncConnection, runner_id: UUID, source: RunSource) -> list[dict]:
    """The latest runs from the run source, so runs we never analysed count too.

    Each carries our stored analysis (Match, Adherence) of that run when there is one. Stored
    analyses are never listed on their own: some come from Strava data, which must not reach a model.
    """
    try:
        runs = await source.recent(RECENT_ACTIVITIES)
    except Exception:
        logger.warning("Could not read recent runs", exc_info=True)
        return []
    if runs is None:
        return []
    analyses = await ActivityAnalysisRepository(db, runner_id).by_run_ids([r.id for r in runs])
    out = []
    for r in runs:
        analysis = analyses.get(r.id) or {}
        km = r.distance_m / 1000
        out.append({
            "run_id": r.id,  # laps are read by it
            "tagged_workout": r.tagged_workout,  # the runner's own tag, not the planned type below
            "activity_date": r.day,
            "distance_km": km,
            "pace_sec_per_km": round(r.moving_s / km) if km > 0 else None,
            "avg_hr_bpm": r.average_heartrate,
            "workout_type": analysis.get("workout_type"),
            "planned_distance_km": analysis.get("planned_distance_km"),
            "mismatch": analysis.get("mismatch", False),
            "pace_adherence": analysis.get("pace_adherence"),
            "hr_adherence": analysis.get("hr_adherence"),
            "load_adherence": analysis.get("load_adherence"),
        })
    return out
