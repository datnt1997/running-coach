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
    # Target pace of each intensity the run uses, as [{intensity, pace}] from the Goal's VDOT; empty for a rest day.
    pace_targets: list[dict] = []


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


class PlannedWorkout(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    id: UUID
    date: date
    workout_type: str
    distance_km: float
    pace_zone: str
    week_number: int
    phase: str
