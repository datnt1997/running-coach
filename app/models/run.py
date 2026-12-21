from datetime import date

from pydantic import BaseModel


class Run(BaseModel):
    """One run as recorded, whatever the source (Strava, a FIT file)."""

    id: int  # the source's own id; a stored Activity analysis is found again by it
    day: date  # in the runner's local time
    distance_m: float
    moving_s: int
    average_heartrate: float | None = None
    tagged_workout: bool = False  # the source says the runner marked it as a workout
