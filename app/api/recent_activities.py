"""The runner's latest runs for prompts: shared by the Plan chat and lazy week detailing."""
import logging
from datetime import date
from uuid import UUID

from psycopg import AsyncConnection

from app.api.strava import RUN_TYPES
from app.db.repositories import ActivityAnalysisRepository, StravaConnectionRepository
from app.strava.client import StravaClient, get_valid_access_token

logger = logging.getLogger(__name__)

RECENT_ACTIVITIES = 10  # latest Activities listed in a prompt


async def recent_activities(db: AsyncConnection, runner_id: UUID, strava_client: StravaClient) -> list[dict]:
    """The latest runs, read live from Strava so runs from before the webhook count too.

    Each carries our stored analysis (Match, Adherence) when there is one. Without a Strava
    connection, or when Strava cannot be reached, fall back to the stored analyses.
    """
    stored = await ActivityAnalysisRepository(db, runner_id).list_recent(RECENT_ACTIVITIES)
    if await StravaConnectionRepository(db, runner_id).get() is None:
        return stored
    try:
        token = await get_valid_access_token(db, runner_id, strava_client)
        recent = await strava_client.list_activities(token, limit=RECENT_ACTIVITIES * 2)
    except Exception:
        logger.warning("Could not read live Strava activities; using stored analyses", exc_info=True)
        return stored
    runs = [a for a in recent if a.type in RUN_TYPES][:RECENT_ACTIVITIES]
    analyses = await ActivityAnalysisRepository(db, runner_id).by_strava_ids([a.id for a in runs])
    out = []
    for a in runs:
        analysis = analyses.get(a.id) or {}
        km = a.distance / 1000
        out.append({
            "strava_id": a.id,  # only live rows have one; laps are read by it
            "strava_tag": a.workout_type,  # Strava's own run tag, not the planned type below
            "activity_date": date.fromisoformat(a.start_date_local[:10]),
            "distance_km": km,
            "pace_sec_per_km": round(a.moving_time / km) if km > 0 else None,
            "avg_hr_bpm": a.average_heartrate,
            "workout_type": analysis.get("workout_type"),
            "planned_distance_km": analysis.get("planned_distance_km"),
            "mismatch": analysis.get("mismatch", False),
            "pace_adherence": analysis.get("pace_adherence"),
            "hr_adherence": analysis.get("hr_adherence"),
            "load_adherence": analysis.get("load_adherence"),
        })
    return out
