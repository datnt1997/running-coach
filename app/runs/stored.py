"""The `RunSource` over the runs stored from FIT files."""
from datetime import date
from uuid import UUID

from fastapi import Depends
from psycopg import AsyncConnection

from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import RunRepository
from app.models.lap import Lap
from app.models.run import Run
from app.runs.source import RunSource


class StoredRunSource(RunSource):
    def __init__(self, db: AsyncConnection, runner_id: UUID):
        self.runs = RunRepository(db, runner_id)

    async def recent(self, limit: int) -> list[Run] | None:
        return await self.runs.list_recent(limit)

    async def get(self, run_id: int) -> Run:
        run = await self.runs.get(run_id)
        if run is None:
            raise LookupError(f"No run {run_id}")
        return run

    async def laps(self, run_id: int) -> list[Lap]:
        return await self.runs.laps(run_id)

    async def has_runs(self) -> bool:
        return await self.runs.has_any()

    async def km_between(self, first: date, last: date) -> float:
        return await self.runs.km_between(first, last)


def get_run_source(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> RunSource:
    return StoredRunSource(db, runner_id)
