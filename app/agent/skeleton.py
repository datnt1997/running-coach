"""Skeleton generator (ADR 0003, #77): the Plan at week level, pure Python (no AI, no DB).

One row per Plan week from the start date to the race week: Phase (Daniels I-IV),
Weekly volume, Long run limit and kind. Weekly volume is the anchor the validators use.
"""
import math
from dataclasses import dataclass
from datetime import date, timedelta

from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from app.models.goal import MAX_WORKOUT_KM

RAMP = 1.10  # up to the recent peak volume, a build week may be 10% above the one before
# Above it (Daniels): build weeks at one volume before it rises.
HOLD_WEEKS = {"half_marathon": 4, "full_marathon": 3}
STEP_KM_PER_RUN = 1.6
MAX_STEP_KM = 16.0
CUTBACK_EVERY = {"full_marathon": 4}  # build, build, build, cutback; none for a half marathon
CUTBACK_SHARE = 0.80
PHASE_I_SKIP_KM = 48.0  # Daniels: from here, on 5+ days a week, phase I can be skipped
PHASE_I_SKIP_DAYS = 5
MIN_START_KM = 10.0  # a runner at (almost) zero starts from short easy runs
PEAK_KM = {"half_marathon": 65.0, "full_marathon": 90.0}
# Share of the peak for each taper week, then the race week.
# A half marathon tapers in the race week only.
TAPER_SHARES = {"half_marathon": [], "full_marathon": [0.85, 0.70, 0.55]}
RACE_WEEK_SHARE = {"half_marathon": 0.45, "full_marathon": 0.40}
# The race week holds its share of the peak in other runs, plus the race itself.
RACE_KM = {"half_marathon": 21.1, "full_marathon": 42.2}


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


def holdable_volume_km(
    target_km: float, weekly_availability: list[dict], pace: int | None, distance: str,
    proven_long_run_km: float | None = None,
) -> float:
    """The largest volume at or below `target_km` the Weekly availability can really hold: each run is at
    most the day's cap and the Long run limit of that volume (a week's runs cannot all be longer than it)."""
    def holds(volume: float) -> bool:
        limit = long_run_limit_km(volume, pace, distance, proven_long_run_km)
        runs = sum(d["slots"] * min(d.get("maxKm") or MAX_WORKOUT_KM, limit) for d in weekly_availability if d["slots"] > 0)
        return runs + 1e-9 >= volume
    volume = _down(target_km)
    while volume > 0 and not holds(volume):
        volume = _down(volume - 0.1)
    return max(volume, 0.0)


def phase_lengths(n_weeks: int, qualified: bool) -> list[int]:
    """Build weeks of Daniels' phases I, II and III. A runner already at 48 km a week on 5+ days skips phase I;
    otherwise phase I is the shortest (Fig. 6.2 shortens it first), then II, and III keeps the most."""
    first = 0 if qualified else n_weeks // 4
    rest = n_weeks - first
    return [first, rest // 2, rest - rest // 2]


def volume_step_km(weekly_availability: list[dict]) -> float:
    """Daniels' increase above familiar volume: 1.6 km per run in the week, at most 16 km."""
    return min(STEP_KM_PER_RUN * sum(d["slots"] for d in weekly_availability), MAX_STEP_KM)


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
    recent_peak_km: float | None = None,
    proven_long_run_km: float | None = None,
) -> list[SkeletonWeek]:
    """One row per week up to the race week, never more (a short lead drops taper weeks, the race week stays last).
    `kinds` fixes the weeks' kinds (a Rebase keeps the layout it was given); volumes follow them."""
    total = len(kinds) if kinds else max((race_date - today).days // 7, 0) + 1  # the last week holds the race date
    taper = TAPER_SHARES[distance][: max(total - 1, 0)]  # with very few weeks left, fewer taper weeks: never past the race
    n_build = max(total - len(taper) - 1, 0)

    capacity = weekly_capacity_km(weekly_availability)
    base = max(weekly_km, longest_run_km, MIN_START_KM)
    pace = long_run_pace_sec_per_km(vdot)
    ceiling = holdable_volume_km(min(capacity, max(PEAK_KM[distance], weekly_km)), weekly_availability, pace, distance, proven_long_run_km)

    volumes: list[tuple[str, float]] = []
    usual = max(recent_peak_km or 0, weekly_km)  # volume the runner has handled lately
    step = volume_step_km(weekly_availability)
    level = min(base, ceiling)  # week 1 runs the current load
    held = 0  # build weeks already run at this level
    for week in range(1, n_build + 1):
        if (kinds[week - 1] == "cutback") if kinds else (week % CUTBACK_EVERY.get(distance, total + 1) == 0):
            volumes.append(("cutback", _down(level * CUTBACK_SHARE)))
            continue
        if held and level < usual:
            level, held = _down(min(level * RAMP, usual, ceiling)), 0
        elif held >= HOLD_WEEKS[distance]:
            level, held = _down(min(level + step, ceiling)), 0
        held += 1
        volumes.append(("build", level))
    peak = max([v for _, v in volumes], default=level)
    volumes += [("taper", _down(peak * s)) for s in taper]
    race_week_other_km = _down(peak * RACE_WEEK_SHARE[distance])
    volumes.append(("race", _down(race_week_other_km + RACE_KM[distance])))

    run_days = sum(1 for d in weekly_availability if d["slots"] > 0)
    lengths = phase_lengths(n_build, qualified=weekly_km >= PHASE_I_SKIP_KM and run_days >= PHASE_I_SKIP_DAYS)
    build_phases = [p for p, n in zip((1, 2, 3), lengths) for _ in range(n)]
    rows = []
    for i, (kind, volume) in enumerate(volumes, start=1):
        phase = 4 if kind in ("taper", "race") else build_phases[i - 1]
        # the race itself is not a long run: the limit of the race week is that of the runs around it
        basis = volume - RACE_KM[distance] if kind == "race" else volume
        rows.append(SkeletonWeek(i, phase, volume, long_run_limit_km(basis, pace, distance, proven_long_run_km), kind))
    return rows
