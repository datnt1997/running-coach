"""The `RunSource` over the runs stored from FIT files, the one the app uses; tests override
`get_run_source` through `app.dependency_overrides`."""
from datetime import date
from uuid import UUID

from fastapi import Depends
from psycopg import AsyncConnection

from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import RunRepository
from app.models.lap import Lap
from app.models.record import RunRecord
from app.models.run import Run
from app.runs.source import RunSource


class StoredRunSource(RunSource):
    def __init__(self, db: AsyncConnection, runner_id: UUID):
        self.runs = RunRepository(db, runner_id)

    async def recent(self, limit: int) -> list[Run]:
        return await self.runs.list_recent(limit)

    async def laps(self, run_id: int) -> list[Lap]:
        return await self.runs.laps(run_id)

    async def has_runs(self) -> bool:
        return await self.runs.has_any()

    async def km_between(self, first: date, last: date) -> float:
        return await self.runs.km_between(first, last)

    async def runs_between(self, first: date, last: date) -> list[Run]:
        return await self.runs.list_between(first, last)

    async def records(self, run_id: int) -> list[RunRecord]:
        return await self.runs.records(run_id)


def get_run_source(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> RunSource:
    return StoredRunSource(db, runner_id)
