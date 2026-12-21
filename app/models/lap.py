from pydantic import BaseModel


class Lap(BaseModel):
    """One lap of a run as the watch recorded it, whatever the source (Strava, a FIT file)."""

    distance_m: float
    moving_s: int
    elapsed_s: int
    average_heartrate: float | None = None
