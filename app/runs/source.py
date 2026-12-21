"""The Runner's runs, whatever records them. The coach (prompts, laps, the Rebase's distance run) reads them
through `RunSource`; the ingest and `GET /runs` use the stored runs directly."""
from abc import ABC, abstractmethod
from datetime import date

from app.models.lap import Lap
from app.models.record import RunRecord
from app.models.run import Run


class RunSource(ABC):
    """One Runner's runs. Reads may raise when the source cannot be reached."""

    @abstractmethod
    async def recent(self, limit: int) -> list[Run]:
        """The latest `limit` runs, newest first."""

    @abstractmethod
    async def laps(self, run_id: int) -> list[Lap]:
        """The run's laps as the watch recorded them, in order."""

    @abstractmethod
    async def has_runs(self) -> bool:
        """Whether any run was ever recorded for the Runner, so distance run can be measured."""

    @abstractmethod
    async def km_between(self, first: date, last: date) -> float:
        """Distance run from `first` to `last`, both included."""

    @abstractmethod
    async def runs_between(self, first: date, last: date) -> list[Run]:
        """The runs whose local day is from `first` to `last`, both included, oldest first."""

    @abstractmethod
    async def records(self, run_id: int) -> list[RunRecord]:
        """The run's time and distance records in order; empty for a run stored without any."""
