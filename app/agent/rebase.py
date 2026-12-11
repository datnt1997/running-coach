"""Rebase (#83, ADR 0003): recompute the skeleton-only weeks when the VDOT is refreshed or the runner's
actual km drift from the Weekly volume. Pure Python; Detailed weeks, kinds, phases, the race date and the
Goal are never touched."""
from datetime import date, timedelta

from app.agent.skeleton import RAMP, SkeletonWeek, build_skeleton, weekly_capacity_km
from app.agent.validation import KM_TOLERANCE

ADHERENCE_LOW = 0.75  # starting values from the ADR; tune from real Plans
ADHERENCE_HIGH = 1.15
ADHERENCE_WEEKS = 2


def _week_start(plan_start: date, week_number: int) -> date:
    return plan_start + timedelta(days=7 * (week_number - 1))


def completed_detailed_weeks(weeks: list[dict], plan_start: date, today: date) -> list[dict]:
    """The last two Detailed weeks (with a Weekly volume) that ended before today; [] when there are fewer."""
    done = [
        w for w in weeks
        if w["detailed"] and w.get("weekly_volume_km") and _week_start(plan_start, w["week_number"]) + timedelta(days=6) < today
    ]
    done.sort(key=lambda w: w["week_number"])
    return done[-ADHERENCE_WEEKS:] if len(done) >= ADHERENCE_WEEKS else []


def adherence_diverged(weeks: list[dict], actual_km: float) -> tuple[bool, float]:
    """(whether the weeks' actual km are below 75% or above 115% of their Weekly volume together, the ratio)."""
    ratio = actual_km / sum(w["weekly_volume_km"] for w in weeks)
    return ratio < ADHERENCE_LOW or ratio > ADHERENCE_HIGH, ratio


def rebase_weeks(
    *, distance: str, race_date: date, vdot: float | None, weekly_availability: list[dict], weekly_km: float,
    longest_run_km: float, weeks: list[dict], plan_start: date,
) -> list[SkeletonWeek]:
    """New volume and Long run limit for each skeleton-only week, ramping from `weekly_km`, in the weeks' own
    kinds (so cutbacks, taper and the race week stay where they are). `phase` is not meaningful here."""
    remaining = [w for w in weeks if not w["detailed"]]
    if not remaining:
        return []
    first = remaining[0]["week_number"]
    kinds = [w["kind"] for w in weeks if w["week_number"] >= first]
    built = build_skeleton(
        distance=distance, race_date=race_date, vdot=vdot, weekly_availability=weekly_availability,
        weekly_km=weekly_km, longest_run_km=longest_run_km, today=_week_start(plan_start, first), kinds=kinds,
    )
    wanted = {w["week_number"] for w in remaining}
    return [
        SkeletonWeek(b.week_number + first - 1, b.phase, b.weekly_volume_km, b.long_run_limit_km, b.kind)
        for b in built if b.week_number + first - 1 in wanted
    ]


def rebase_reasons(
    new: list[SkeletonWeek], weekly_availability: list[dict], weeks: list[dict], *, weekly_km: float,
    longest_run_km: float,
) -> list[dict]:
    """Why a Rebase is refused, as {code, params}: a week over what the Weekly availability can hold
    (`over_capacity`), or a build week more than 10% above the highest load so far (`ramp`)."""
    capacity = weekly_capacity_km(weekly_availability)
    seen = max([weekly_km, *(w["weekly_volume_km"] for w in weeks if w["detailed"] and w.get("weekly_volume_km"))])
    reasons = []
    for w in new:
        if w.weekly_volume_km > capacity + KM_TOLERANCE:
            reasons.append({"code": "over_capacity", "params": {"week": w.week_number, "km": w.weekly_volume_km, "limit": capacity}})
        if w.kind in ("build", "cutback") and w.weekly_volume_km > seen * RAMP + KM_TOLERANCE:
            reasons.append({"code": "ramp", "params": {"week": w.week_number, "km": w.weekly_volume_km, "limit": round(seen * RAMP, 1)}})
        seen = max(seen, w.weekly_volume_km)
    return reasons
