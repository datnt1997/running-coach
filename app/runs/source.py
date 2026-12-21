"""The Runner's runs, whatever records them. Everything that reads runs reads them through `RunSource`."""
from abc import ABC, abstractmethod
from datetime import date

from app.models.lap import Lap
from app.models.run import Run


class RunSource(ABC):
    """One Runner's runs. Reads may raise when the source cannot be reached."""

    @abstractmethod
    async def recent(self, limit: int) -> list[Run] | None:
        """The latest `limit` runs, newest first. None when the Runner has no source connected."""

    @abstractmethod
    async def get(self, run_id: int) -> Run:
        """One run's detail."""

    @abstractmethod
    async def laps(self, run_id: int) -> list[Lap]:
        """The run's laps as the watch recorded them, in order."""

    @abstractmethod
    async def has_runs(self) -> bool:
        """Whether any run was ever recorded for the Runner, so distance run can be measured."""

    @abstractmethod
    async def km_between(self, first: date, last: date) -> float:
        """Distance run from `first` to `last`, both included."""
