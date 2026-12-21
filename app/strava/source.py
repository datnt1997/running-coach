"""The Strava implementation of `RunSource`."""
from datetime import date
from uuid import UUID

from fastapi import Depends
from psycopg import AsyncConnection

from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import ActivityAnalysisRepository, StravaConnectionRepository
from app.models.lap import Lap
from app.models.run import Run
from app.runs.source import RunSource
from app.strava.client import StravaClient, get_strava_client, get_valid_access_token
from app.strava.models import ActivityDetail, RecentActivity

RUN_TYPES = ("Run", "TrailRun", "VirtualRun")
WORKOUT_TAG = 3  # Strava's `workout_type`, undocumented; reported to be the runner's "workout" tag on a run


def to_run(activity: ActivityDetail | RecentActivity) -> Run:
    return Run(
        id=activity.id,
        day=date.fromisoformat(activity.start_date_local[:10]),
        distance_m=activity.distance,
        moving_s=activity.moving_time,
        average_heartrate=activity.average_heartrate,
        tagged_workout=getattr(activity, "workout_type", None) == WORKOUT_TAG,
    )


class StravaRunSource(RunSource):
    """Runs and laps are read live. A refreshed token is stored on `db`; the caller commits."""

    def __init__(self, db: AsyncConnection, runner_id: UUID, client: StravaClient):
        self.db = db
        self.runner_id = runner_id
        self.client = client

    async def _token(self) -> str:
        return await get_valid_access_token(self.db, self.runner_id, self.client)

    async def recent(self, limit: int) -> list[Run] | None:
        if await StravaConnectionRepository(self.db, self.runner_id).get() is None:
            return None
        # Strava lists every sport, so ask for more than the runs wanted.
        activities = await self.client.list_activities(await self._token(), limit=limit * 2)
        return [to_run(a) for a in activities if a.type in RUN_TYPES][:limit]

    async def get(self, run_id: int) -> Run:
        return to_run(await self.client.get_activity(run_id, await self._token()))

    async def laps(self, run_id: int) -> list[Lap]:
        return await self.client.get_activity_laps(run_id, await self._token())

    # Past distance comes from the stored analyses, the app's own record of the runs it has seen.
    async def has_runs(self) -> bool:
        return await ActivityAnalysisRepository(self.db, self.runner_id).has_any()

    async def km_between(self, first: date, last: date) -> float:
        return await ActivityAnalysisRepository(self.db, self.runner_id).km_between(first, last)


def get_run_source(
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    client: StravaClient = Depends(get_strava_client),
) -> RunSource:
    return StravaRunSource(db, runner_id, client)
