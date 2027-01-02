from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_serializer
from pydantic.alias_generators import to_camel


class Segment(BaseModel):
    # Either a bout (intensity and km) or a timed rest between reps (rest_s only, #111).
    intensity: str | None = None
    km: float | None = None
    rest_s: int | None = None
    mode: str | None = None  # how a timed rest is spent: jog, walk or stand

    @model_serializer(mode="wrap")
    def _without_unset_fields(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class WorkoutSession(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    day: str
    type: str
    distance_km: float
    pace_zone: str
    notes: str | None = None
    # How the distance splits by intensity (E, M, T, I, R); None for a workout stored without segments.
    segments: list[Segment] | None = None
    # The run includes strides (6 x 20 s, 50 s recovery: fixed in code, app/segments.py).
    strides: bool = False
    # Heart-rate target {minZone, maxZone, min, max}; None when the runner's profile
    # has no zones or the workout type has no heart-rate target.
    target_zone: dict | None = None
    # The pace to run each intensity of the workout at, from the Goal's current VDOT: [{"intensity": "T",
    # "pace": "5:04/km"}], quality intensities first, an easy run its E range. None without a VDOT or segments.
    target_paces: list[dict] | None = None


class PlanWeek(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    week_number: int
    phase: str
    workouts: list[WorkoutSession]
    # False for a skeleton-only week: planned volume, no workouts written yet.
    detailed: bool = True
    # True when lazy detailing of this skeleton-only week failed; the SPA offers a retry.
    detail_failed: bool = False
    # A VDOT refresh still has to redo this Detailed week (#87): now, or later because the last try failed.
    redo_pending: bool = False
    redo_failed: bool = False
    weekly_volume_km: float | None = None
    long_run_limit_km: float | None = None
    kind: str | None = None
    # The race week only: the race distance its Weekly volume includes.
    race_km: float | None = None


class PlanRebase(BaseModel):
    """A rebase of the skeleton-only weeks the runner has not been told about yet (#83)."""
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: str
    trigger: str  # vdot | adherence
    weeks: list[int]  # the weeks whose Weekly volume or Long run limit changed
    created_at: datetime


class PlanResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    plan_id: str
    goal_id: str
    summary: str
    start_date: date
    language: str
    total_weeks: int
    phase_breakdown: dict[str, int]
    weeks: list[PlanWeek]
    # False when the runner's profile lacks the values the heart-rate zones need.
    zones_available: bool = False
    rebase: PlanRebase | None = None
    # The Goal's current VDOT, which the workouts' paces come from, and the VDOT its race distance and target
    # time ask for (Daniels-Gilbert): for the runner to check against the book. None when they cannot be given.
    vdot: float | None = None
    target_vdot: float | None = None
    target_time: str | None = None  # the Goal's target time, h:mm:ss, which target_vdot is worked out from


class PlannedWorkout(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: UUID
    date: date
    workout_type: str
    distance_km: float
    pace_zone: str
    week_number: int
    phase: str
    segments: list[dict] | None = None
    strides: bool = False
