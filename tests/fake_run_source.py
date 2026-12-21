"""A run source holding its runs in memory, for tests of everything that reads runs."""
from datetime import date

from app.main import app
from app.models.lap import Lap
from app.models.record import RunRecord
from app.models.run import Run
from app.runs.stored import get_run_source
from app.runs.source import RunSource


class FakeRunSource(RunSource):
    """`runs` newest first; `laps` and `records` by run id. `fail_laps` / `fail_recent` make those reads raise."""

    def __init__(self, runs: list[Run] | None = None, laps: dict[int, list[Lap]] | None = None,
                 fail_laps: bool = False, fail_recent: bool = False,
                 records: dict[int, list[RunRecord]] | None = None):
        self.runs = runs or []
        self.lap_data = laps or {}
        self.record_data = records or {}
        self.fail_laps = fail_laps
        self.fail_recent = fail_recent
        self.lap_calls: list[int] = []

    async def recent(self, limit: int) -> list[Run]:
        if self.fail_recent:
            raise RuntimeError("source unreachable")
        return self.runs[:limit]

    async def laps(self, run_id: int) -> list[Lap]:
        self.lap_calls.append(run_id)
        if self.fail_laps:
            raise RuntimeError("laps unavailable")
        return self.lap_data.get(run_id, [])

    async def has_runs(self) -> bool:
        return bool(self.runs)

    async def km_between(self, first: date, last: date) -> float:
        return sum(r.distance_m for r in self.runs if first <= r.day <= last) / 1000

    async def runs_between(self, first: date, last: date) -> list[Run]:
        return [r for r in reversed(self.runs) if first <= r.day <= last]

    async def records(self, run_id: int) -> list[RunRecord]:
        return self.record_data.get(run_id, [])


def use_run_source(source: RunSource) -> RunSource:
    """Serve `source` to the app; the client fixtures clear the override afterwards."""
    app.dependency_overrides[get_run_source] = lambda: source
    return source
