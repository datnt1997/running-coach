from datetime import date, time, timedelta

from app.models.goal import GoalRequest
from app.vdot import training_paces


class GoalOutOfScopeError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


# Fastest target time we will plan for. A target FASTER than the bound is
# rejected as out of scope.
BOUNDS = {
    "half_marathon": time(1, 44, 0),
    "full_marathon": time(3, 59, 0),
}

MIN_WEEKS_LEAD = 6


def _parse_target_time(target_time: str) -> time:
    """Parse an HH:MM:SS (or H:MM:SS / MM:SS) string into a time."""
    parts = target_time.split(":")
    try:
        ints = [int(p) for p in parts]
    except ValueError as exc:
        raise GoalOutOfScopeError(
            f"Invalid target_time format: {target_time!r}"
        ) from exc

    if len(ints) == 3:
        hours, minutes, seconds = ints
    elif len(ints) == 2:
        hours, minutes, seconds = 0, ints[0], ints[1]
    else:
        raise GoalOutOfScopeError(f"Invalid target_time format: {target_time!r}")

    if not (0 <= minutes < 60 and 0 <= seconds < 60):
        raise GoalOutOfScopeError(f"Invalid target_time value: {target_time!r}")

    return time(hour=hours, minute=minutes, second=seconds)


def validate_goal(goal: GoalRequest, today: date | None = None) -> None:
    """Validate a goal is within coaching scope.

    Raises GoalOutOfScopeError when:
      - the target time is FASTER than the distance bound, or
      - the race date is less than MIN_WEEKS_LEAD weeks away.
    """
    if today is None:
        today = date.today()

    target = _parse_target_time(goal.target_time)
    bound = BOUNDS[goal.distance]

    # Reject if the requested target is faster than the supported bound.
    if target < bound:
        raise GoalOutOfScopeError(
            f"A target time of {goal.target_time} for {goal.distance.replace('_', ' ')} "
            f"is faster than this coach supports (minimum supported time is "
            f"{bound.strftime('%-H:%M:%S')})."
        )

    earliest_race_date = today + timedelta(weeks=MIN_WEEKS_LEAD)
    if goal.race_date < earliest_race_date:
        raise GoalOutOfScopeError(
            f"Race date {goal.race_date.isoformat()} is too soon. A minimum of "
            f"{MIN_WEEKS_LEAD} weeks of lead time is required "
            f"(earliest acceptable race date is {earliest_race_date.isoformat()})."
        )


# ---------------------------------------------------------------------------
# Plan edits (Plan chat). The model proposes, these rules decide; see GLOSSARY.md
# (Weekly availability, Long run, Weekly volume, Missed workout).
# ---------------------------------------------------------------------------

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
QUALITY_TYPES = {
    "tempo", "threshold", "interval", "intervals", "repetition", "repetitions", "reps", "marathon_pace", "marathon",
}
LONG_RUN_SHARE_SMALL_WEEK = 0.30  # weeks under 64 km
LONG_RUN_SHARE = 0.25
# A runner whose longest recent run is already this long may run it again, up to this share of the week (and
# still within the minutes cap). Our choice, not Daniels': his shares assume far larger weeks than a busy runner has.
LONG_RUN_SHARE_EXPERIENCED = 0.35
SMALL_WEEK_KM = 64
LONG_RUN_MAX_MINUTES = 150
# Daniels' half marathon plan (chapter 13): under 25% of any week, or under 120 minutes.
HALF_LONG_RUN_MAX_MINUTES = 120
# The book caps the long run in minutes, not km. We convert at the fast end of E pace plus 20 s/km, about the
# middle of the E range: the slow end understated how far most runners go in 150 minutes. Our choice, not the book's.
LONG_RUN_PACE_OFFSET_SEC = 20
KM_TOLERANCE = 0.05  # rounding slack on km comparisons
AVAILABILITY_CODES = {"slots", "max_km", "quality_not_allowed"}


def is_run(w: dict) -> bool:
    return w["type"].strip().lower() != "rest" and w["distanceKm"] > 0


FAST_INTENSITIES = ("M", "T", "I", "R")


def has_fast_segment(w: dict) -> bool:
    return any(s.get("intensity") in FAST_INTENSITIES for s in w.get("segments") or ())


def is_quality_type(workout_type: str) -> bool:
    return workout_type.strip().lower() in QUALITY_TYPES


def is_structured(workout_type: str, segments: list[dict] | None) -> bool:
    """Whether fast running was planned: a non-E segment, or a Quality type without segments."""
    return has_fast_segment({"segments": segments}) if segments else is_quality_type(workout_type)


def _is_quality(w: dict) -> bool:
    """A Quality type, or any run with an M, T, I or R segment whatever its `type` says (#67)."""
    return is_quality_type(w["type"]) or has_fast_segment(w)


# Per session, the distance run at one intensity (Daniels, Vietnamese edition: M p.88, T p.92, I p.100-101,
# R p.106, figure 4.1 p.83): a share of Weekly volume and an absolute cap in km. A value equal to the limit passes.
INTENSITY_LIMITS = {"M": (0.20, 29.0), "T": (0.10, None), "I": (0.08, 10.0), "R": (0.05, 8.0)}
I_BOUT_MAX_SECONDS = 300  # one continuous I bout lasts at most 5 minutes (figure 4.1, p.83)
# One second: the I pace is whole seconds per km, so a bout of exactly 5 minutes can compute a hair over 300 s
# in floating point; it is slack for that, not a tolerance on the rule.
I_BOUT_SECONDS_SLACK = 1


def intensity_limit_km(intensity: str, week_km: float) -> float:
    """The most km of `intensity` (M, T, I or R) one session may hold in a week of `week_km` km, unrounded:
    the check compares against this; use `round(..., 1)` to display it."""
    share, cap = INTENSITY_LIMITS[intensity]
    limit = share * week_km
    return min(limit, cap) if cap is not None else limit


def intensity_limits_text(week_km: float) -> str:
    """"M up to 9.0 km, T up to 4.5 km, ...": the limits as the prompts show them."""
    return ", ".join(f"{i} up to {round(intensity_limit_km(i, week_km), 1)} km" for i in INTENSITY_LIMITS)


def longest_i_bout_km(vdot) -> float | None:
    """The longest continuous I bout in km: 5 minutes at the I pace of the VDOT. None without a VDOT."""
    return I_BOUT_MAX_SECONDS / training_paces(float(vdot))["interval"] if vdot else None


def _i_bouts(segments: list[dict]) -> list[float]:
    """Km of each continuous I bout: adjacent I segments count as one."""
    bouts, previous_i = [], False
    for s in segments:
        if s.get("intensity") == "I":
            if previous_i:
                bouts[-1] += s["km"]
            else:
                bouts.append(s["km"])
        previous_i = s.get("intensity") == "I"
    return bouts


def intensity_reasons(w: dict, week_km: float, vdot, *, week: int, day: str) -> list[dict]:
    """Why one run breaks an intensity rule: a Quality type without segments, more M, T, I or R than the
    session limit, an I bout longer than 5 minutes. Empty when it breaks none (or is not a Quality workout and has none)."""
    segments = w.get("segments")
    if not segments:
        if w["type"].strip().lower() in QUALITY_TYPES:
            return [_r("segments_missing", week=week, day=day, type=w["type"])]
        return []
    reasons = []
    for intensity in INTENSITY_LIMITS:
        km = round(sum(s["km"] for s in segments if s.get("intensity") == intensity), 2)
        limit = intensity_limit_km(intensity, week_km)
        if km > limit + KM_TOLERANCE:
            reasons.append(_r(f"limit_{intensity.lower()}", week=week, day=day, km=km, limit=round(limit, 1)))
    if vdot:
        pace = training_paces(float(vdot))["interval"]
        longest = round(I_BOUT_MAX_SECONDS / pace, 1)
        for km in _i_bouts(segments):
            if km * pace > I_BOUT_MAX_SECONDS + I_BOUT_SECONDS_SLACK:
                reasons.append(_r("i_bout", week=week, day=day, km=round(km, 2), limit=longest))
    return reasons


def day_signature(workouts: list[dict]) -> list[tuple]:
    """What a day holds for comparison: its runs' types, distances, pace zones, segments and strides
    (rest and notes ignored). No segments and no strides compare equal to a stored workout without them."""
    return sorted(
        (
            w["type"].strip().lower(), round(w["distanceKm"], 2), (w.get("paceZone") or "").strip(),
            tuple(
                ("rest", s["rest_s"], s.get("mode")) if "rest_s" in s else (s["intensity"], round(s["km"], 2))
                for s in w.get("segments") or ()
            ),
            bool(w.get("strides")),
        )
        for w in workouts if is_run(w)
    )


def _with_old_details(before: list[dict], after: list[dict]) -> list[dict]:
    """`after`, where a run the model gave without a pace zone, segments or strides keeps those of the same
    run (type and distance) before. A run given with them, or `strides: false`, is taken as written."""
    def run(w):
        return w["type"].strip().lower(), round(w["distanceKm"], 2)

    def missing(w):
        return not w.get("paceZone") or not w.get("segments") or w.get("strides") is None

    spare = [w for w in before if is_run(w)]
    out = []
    for w in after:
        same = None
        if is_run(w) and missing(w):
            same = next((b for b in spare if run(b) == run(w)), None)
        if same is not None:
            spare.remove(same)
            w = {
                **w,
                "paceZone": w.get("paceZone") or same.get("paceZone"),
                "segments": w.get("segments") or same.get("segments"),
                "strides": same.get("strides") if w.get("strides") is None else w["strides"],
            }
        out.append(w)
    return out


def _total(days: dict[str, list[dict]]) -> float:
    return sum(w["distanceKm"] for ws in days.values() for w in ws if is_run(w))


def _longest(days: dict[str, list[dict]]) -> float:
    """The longest run of the days; the race itself is not a long run, so the Long run limit leaves it out."""
    return max((w["distanceKm"] for ws in days.values() for w in ws if is_run(w) and w["type"].strip().lower() != "race"), default=0.0)


def long_run_pace_sec_per_km(vdot) -> int | None:
    """The pace that turns the 150-minute cap into km: the fast end of E pace plus 20 s/km. None without a VDOT."""
    return training_paces(float(vdot))["easy_fast"] + LONG_RUN_PACE_OFFSET_SEC if vdot else None


def long_run_limit_km(
    week_km: float, long_run_pace_sec_per_km: int | None, distance: str | None = None,
    proven_longest_km: float | None = None,
) -> float:
    """The Long run limit. Half marathon: 25% of the week or 120 minutes at the long run pace. Otherwise 30% of
    the week under 64 km, else 25%, or 150 minutes. A runner whose longest recent run (`proven_longest_km`, read
    from their stored runs, see app/agent/long_run.py) is longer than that share may run it again, up to LONG_RUN_SHARE_EXPERIENCED of the week; the minutes cap
    always holds."""
    half = distance == "half_marathon"
    share = LONG_RUN_SHARE_SMALL_WEEK if week_km < SMALL_WEEK_KM and not half else LONG_RUN_SHARE
    minutes = HALF_LONG_RUN_MAX_MINUTES if half else LONG_RUN_MAX_MINUTES
    limit = share * week_km
    if proven_longest_km:
        limit = max(limit, min(float(proven_longest_km), LONG_RUN_SHARE_EXPERIENCED * week_km))
    if long_run_pace_sec_per_km:
        limit = min(limit, minutes * 60 / long_run_pace_sec_per_km)
    return round(limit, 1)


def week_volume(volumes: dict[int, float], week: int, days: dict[str, list[dict]]) -> float:
    """The week's Weekly volume from `week_anchors`; without one, the total of its Planned workouts."""
    return volumes.get(week, round(_total(days), 2))


def week_anchors(weeks: list[dict], edit_volumes: dict[int, float]) -> tuple[dict[int, float], dict[int, float]]:
    """(Weekly volume, Long run limit) per week from the Plan's `plan_weeks` rows (ADR 0003): the row stays the
    anchor once a week is Detailed. The volume an applied edit recorded (the volume before the first edit) wins
    for its week; the stored Long run limit applies while the week's volume is still the row's, and a NULL one
    (a backfilled week) falls back to the formula on that volume."""
    volumes: dict[int, float] = {}
    limits: dict[int, float] = {}
    for w in weeks:
        row_volume = w.get("weekly_volume_km")
        if row_volume is None:
            continue
        n = w["week_number"]
        volumes[n] = edit_volumes.get(n, row_volume)
        if w.get("long_run_limit_km") is not None and abs(volumes[n] - row_volume) <= 1e-6:
            limits[n] = w["long_run_limit_km"]
    return {**edit_volumes, **volumes}, limits


def _r(code: str, **params) -> dict:
    return {"code": code, "params": params}


def _goal_change_reason(goal: dict, change: dict | None) -> dict | None:
    if not change:
        return None
    differs = False
    if change.get("distance") and change["distance"] != goal["distance"]:
        differs = True
    if change.get("race_date") and str(change["race_date"]) != goal["race_date"].isoformat():
        differs = True
    if change.get("target_time"):
        try:
            wanted = _parse_target_time(str(change["target_time"]))
            seconds = wanted.hour * 3600 + wanted.minute * 60 + wanted.second
        except GoalOutOfScopeError:
            seconds = -1
        current = goal["target_time"]
        current = current.total_seconds() if isinstance(current, timedelta) else current
        differs = differs or seconds != current
    return _r("goal_change") if differs else None


def check_plan_edit(
    *,
    start_date: date,
    total_weeks: int,
    current: dict[int, dict[str, list[dict]]],
    proposed: dict[int, dict[str, list[dict]]],
    goal: dict,
    today: date,
    locked_days: set[tuple[int, str]] = frozenset(),
    weekly_volumes: dict[int, float] | None = None,
    override: dict | None = None,
    override_weeks_used: set[int] = frozenset(),
    goal_change: dict | None = None,
    long_run_pace_sec_per_km: int | None = None,
    skeleton_weeks: set[int] = frozenset(),
    long_run_limits: dict[int, float] | None = None,
) -> dict:
    """Check a proposed Plan edit against the rules. Python, not the model, decides.

    `current` and `proposed` map week -> day -> workouts ({type, distanceKm, ...}); a
    proposed week replaces the whole week. Returns {changes, reasons, override}: the
    changed days with before and after, why the edit is refused (empty when it may be
    proposed), and the availability limits the one-off override breaks, if any.
    """
    goal_reason = _goal_change_reason(goal, goal_change)
    if goal_reason:
        return {"changes": [], "reasons": [goal_reason], "override": None}

    weekly_volumes = weekly_volumes or {}
    availability = {d["day"]: d for d in goal["weekly_availability"]}
    changes, reasons, availability_breaks = [], [], {}
    current_week = (today - start_date).days // 7 + 1  # earlier days of this week may still change
    for week in sorted(proposed):
        if not 1 <= week <= total_weeks:
            reasons.append(_r("unknown_week", week=week))
            continue
        before_days = current.get(week, {})
        after_days = {d: _with_old_details(before_days.get(d, []), ws) for d, ws in proposed[week].items()}
        volume = week_volume(weekly_volumes, week, before_days)
        changed_days = [
            d for d in WEEKDAYS
            if day_signature(before_days.get(d, [])) != day_signature(after_days.get(d, []))
        ]
        if not changed_days:
            continue
        if week in skeleton_weeks:  # a week without workouts is detailed first, never edited (#81)
            reasons.append(_r("week_not_detailed", week=week))
            continue
        for day in changed_days:
            changes.append({"week": week, "day": day, "before": before_days.get(day, []), "after": after_days.get(day, [])})
            if week < current_week:
                reasons.append(_r("past_week", week=week, day=day))
                continue
            if (week, day) in locked_days:
                reasons.append(_r("matched_day", week=week, day=day))
                continue
            limits = availability.get(day, {"slots": 0, "maxKm": None, "qualityAllowed": False})
            runs = [w for w in after_days.get(day, []) if is_run(w)]
            broken = []
            if len(runs) > limits["slots"]:
                broken.append(_r("slots", week=week, day=day, count=len(runs), slots=limits["slots"]))
            cap = limits.get("maxKm")
            for w in runs:
                if cap is not None and w["distanceKm"] > cap + KM_TOLERANCE:
                    broken.append(_r("max_km", week=week, day=day, km=w["distanceKm"], max=cap))
                if _is_quality(w) and not limits.get("qualityAllowed", True):
                    broken.append(_r("quality_not_allowed", week=week, day=day, type=w["type"]))
            if broken:
                availability_breaks[(week, day)] = broken
            # A run the edit leaves as it was keeps what it had and is not checked again (#67).
            old_runs = [day_signature([b]) for b in before_days.get(day, []) if is_run(b)]
            for w in runs:
                if day_signature([w]) in old_runs:
                    old_runs.remove(day_signature([w]))
                    continue
                reasons.extend(intensity_reasons(w, volume, goal.get("vdot"), week=week, day=day))

        quality_before = sum(_is_quality(w) for ws in before_days.values() for w in ws if is_run(w))
        quality_after = sum(_is_quality(w) for ws in after_days.values() for w in ws if is_run(w))
        if quality_after > quality_before:
            reasons.append(_r("quality_added", week=week))
        total_after = round(_total(after_days), 2)
        # A week may be written up to 10% over its volume (only logged), so an edit is refused only when it adds
        # load above the volume: the total after must exceed both the volume and the total before.
        if total_after > volume + KM_TOLERANCE and total_after > round(_total(before_days), 2) + KM_TOLERANCE:
            reasons.append(_r("load_cap", week=week, km=total_after, volume=volume))
        long_after, long_before = _longest(after_days), _longest(before_days)
        limit = (long_run_limits or {}).get(week)  # the week's stored limit, else the formula; the edit prompt shows it
        if limit is None:
            limit = long_run_limit_km(volume, long_run_pace_sec_per_km, goal.get("distance"))
        if long_after > limit + KM_TOLERANCE and long_after > long_before + KM_TOLERANCE:
            reasons.append(_r("long_run", week=week, km=long_after, limit=limit))

    used_override = None
    if override:
        key = (override.get("week_number"), override.get("day"))
        if key in availability_breaks:
            if key[0] in override_weeks_used:
                reasons.append(_r("override_used", week=key[0]))
            else:
                used_override = {"week": key[0], "day": key[1], "limits": availability_breaks.pop(key)}
    for broken in availability_breaks.values():
        reasons.extend(broken)
    if not changes and not reasons:
        reasons.append(_r("no_change"))
    return {"changes": changes, "reasons": reasons, "override": used_override}


_REASON_TEXT = {
    "goal_change": "the race, target time and race date cannot change in the Plan; that starts a new Goal",
    "unknown_week": "week {week} is not in the Plan",
    "past_week": "week {week} is a past week, and past weeks are never changed",
    "week_not_detailed": "week {week} is not detailed yet (only its volume and Long run limit are planned); it cannot be edited until its workouts are written",
    "matched_day": "week {week} {day} already has a run matched to it",
    "slots": "week {week} {day} would hold {count} runs; Weekly availability allows {slots}",
    "max_km": "week {week} {day} would be {km} km; Weekly availability allows at most {max} km that day",
    "quality_not_allowed": "week {week} {day} does not allow Quality workouts ({type})",
    "quality_added": "week {week} would gain a Quality workout; a missed one may only move within its week, never be added on top",
    "load_cap": "week {week} would total {km} km, above its Weekly volume of {volume} km",
    "segments_missing": "week {week} {day} {type} has no segments; every Quality workout must say how its distance splits by intensity",
    "limit_m": "week {week} {day} would hold {km} km at M pace; a session may hold at most {limit} km (20% of Weekly volume, 29 km)",
    "limit_t": "week {week} {day} would hold {km} km at T pace; a session may hold at most {limit} km (10% of Weekly volume)",
    "limit_i": "week {week} {day} would hold {km} km at I pace; a session may hold at most {limit} km (8% of Weekly volume, 10 km)",
    "limit_r": "week {week} {day} would hold {km} km at R pace; a session may hold at most {limit} km (5% of Weekly volume, 8 km)",
    "i_bout": "week {week} {day} has a continuous I bout of {km} km; one bout lasts at most 5 minutes, {limit} km at this runner's I pace",
    "long_run": "the longest run in week {week} would be {km} km, above the Long run limit of {limit} km",
    "override_used": "week {week} has already used its one-off availability override",
    "no_change": "the proposal changes nothing",
    "no_proposal": "the edit model did not produce a usable proposal",
    "stale": "the Plan changed since this was proposed",
    # No longer produced (the rule is now per week), but stored rejections still carry it.
    "past_day": "week {week} {day} was in the past",
}


def reason_text(reason: dict) -> str:
    """English text of a rejection reason, for prompts and logs (the UI translates the code)."""
    template = _REASON_TEXT.get(reason.get("code"))
    if template is None:  # a code from an older or newer version: show it, never fail the whole list
        return str(reason.get("code"))
    try:
        return template.format(**(reason.get("params") or {}))
    except (KeyError, IndexError, ValueError):
        return template
