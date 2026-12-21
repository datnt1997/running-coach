"""Skeleton generator (ADR 0003, #77): the Plan at week level, pure Python (no AI, no DB).

One row per Plan week from the start date to the race week: Phase (Daniels I-IV),
Weekly volume, Long run limit and kind. Weekly volume is the anchor the validators use.
"""
import math
from dataclasses import dataclass
from datetime import date, timedelta

from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from app.models.goal import MAX_WORKOUT_KM

RAMP = 1.10  # a week may be at most 10% above the highest load so far
CUTBACK_EVERY = 4  # build, build, build, cutback
CUTBACK_SHARE = 0.80
MIN_START_KM = 10.0  # a runner at (almost) zero starts from short easy runs
PEAK_KM = {"half_marathon": 65.0, "full_marathon": 90.0}
# Share of the peak for each taper week, then the race week.
TAPER_SHARES = {"half_marathon": [0.80, 0.65], "full_marathon": [0.85, 0.70, 0.55]}
RACE_WEEK_SHARE = {"half_marathon": 0.45, "full_marathon": 0.40}


# Daniels' phases I-IV as the names a week carries in workout_sessions and plan_weeks.
PHASE_NAMES = {1: "base", 2: "build", 3: "peak", 4: "taper"}


@dataclass(frozen=True)
class SkeletonWeek:
    week_number: int
    phase: int  # 1..4
    weekly_volume_km: float
    long_run_limit_km: float
    kind: str  # build | cutback | taper | race


def monday_of(day: date) -> date:
    """Plan weeks run Monday to Sunday: a Plan starts on the Monday of the week it is made in."""
    return day - timedelta(days=day.weekday())


def week_start(plan_start: date, week_number: int) -> date:
    """The Monday of a Plan week."""
    return plan_start + timedelta(days=7 * (week_number - 1))


def _down(km: float) -> float:
    return math.floor(km * 10 + 1e-9) / 10


def weekly_capacity_km(weekly_availability: list[dict]) -> float:
    """The most km the runner's Weekly availability can hold: slots times the day's cap."""
    return sum(d["slots"] * (d.get("maxKm") or MAX_WORKOUT_KM) for d in weekly_availability if d["slots"] > 0)


def build_skeleton(
    *,
    distance: str,
    race_date: date,
    vdot: float | None,
    weekly_availability: list[dict],
    weekly_km: float,
    longest_run_km: float,
    today: date,
    kinds: list[str] | None = None,
) -> list[SkeletonWeek]:
    """One row per week up to the race week, never more (a short lead drops taper weeks, the race week stays last).
    `kinds` fixes the weeks' kinds (a Rebase keeps the layout it was given); volumes follow them."""
    total = len(kinds) if kinds else max((race_date - today).days // 7, 0) + 1  # the last week holds the race date
    taper = TAPER_SHARES[distance][: max(total - 1, 0)]  # with very few weeks left, fewer taper weeks: never past the race
    n_build = max(total - len(taper) - 1, 0)

    capacity = weekly_capacity_km(weekly_availability)
    base = max(weekly_km, longest_run_km, MIN_START_KM)
    ceiling = min(capacity, max(PEAK_KM[distance], weekly_km))
    pace = long_run_pace_sec_per_km(vdot)

    volumes: list[tuple[str, float]] = []
    level = min(base, capacity)  # load the runner is adapted to; build weeks grow from it
    for week in range(1, n_build + 1):
        if (kinds[week - 1] == "cutback") if kinds else (week % CUTBACK_EVERY == 0):
            volumes.append(("cutback", _down(level * CUTBACK_SHARE)))
            continue
        level = _down(min(max(level * RAMP, level), ceiling))
        volumes.append(("build", level))
    peak = max([v for _, v in volumes], default=level)
    volumes += [("taper", _down(peak * s)) for s in taper]
    volumes.append(("race", _down(peak * RACE_WEEK_SHARE[distance])))

    rows = []
    for i, (kind, volume) in enumerate(volumes, start=1):
        phase = 4 if kind in ("taper", "race") else min(4, 1 + (i - 1) * 4 // total)
        rows.append(SkeletonWeek(i, phase, volume, long_run_limit_km(volume, pace), kind))
    return rows
