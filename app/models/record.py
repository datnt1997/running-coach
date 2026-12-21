from pydantic import BaseModel


class RunRecord(BaseModel):
    """Where a run stood at one moment, as the watch recorded it."""

    time_s: int  # moving time since the start: paused time is left out
    distance_m: float  # covered since the start
