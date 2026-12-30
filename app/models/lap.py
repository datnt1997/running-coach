from pydantic import BaseModel


class Lap(BaseModel):
    """One lap of a run as the watch recorded it, whatever the source (today a FIT file)."""

    distance_m: float
    moving_s: int
    elapsed_s: int
    average_heartrate: float | None = None
    max_heartrate: float | None = None
    average_cadence_spm: float | None = None  # steps per minute, both feet
    # From the watch's workout; all None for a lap run outside one.
    intensity: str | None = None  # the FIT lap intensity: warmup, active, rest, recovery, cooldown...
    workout_step: int | None = None
    target_fast: int | None = None  # the step's pace target, seconds per km
    target_slow: int | None = None
