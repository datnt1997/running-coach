"""Lazy week detailing (#80, ADR 0003): the prompt and the checks for writing skeleton-only weeks near the day.

The tool, its parsing (`parse_detailed_weeks`) and the system prompt are the ones the Goal call uses (#79).
"""
from datetime import date, datetime, timedelta, timezone

from app.agent.plan_chat import _activities_block
from app.agent.planner import log_intensity_breaches, log_volume_breaches, parse_detailed_weeks
from app.agent.skeleton import week_start
from app.agent.prompt import SYSTEM_PROMPT, _availability_lines, zones_line
from app.agent.validation import KM_TOLERANCE
from app.hr_zones import profile_zones
from app.i18n import get_language, language_instruction
from app.models.goal import GoalRequest
from app.models.plan import PlanResponse, PlanWeek, WorkoutSession
from app.vdot import format_pace, training_paces

DETAIL_AHEAD_DAYS = 7  # the current week and the next one: a week is due once it starts within this many days
MAX_WEEKS_PER_CALL = 2  # a catch-up never asks for more: one bad call can fail at most this many weeks


RETRY_BACKOFF = timedelta(minutes=5)  # a failed week is not asked for again sooner than this (a read, not the runner's retry)


def is_due(week: dict, plan_start: date, today: date) -> bool:
    return not week["detailed"] and week_start(plan_start, week["week_number"]) <= today + timedelta(days=DETAIL_AHEAD_DAYS)


def due_weeks(weeks: list[dict], plan_start: date, today: date, now: datetime | None = None) -> list[int]:
    """Skeleton-only weeks that are the current week, the next one, or already past.

    Weeks that have not failed go first, the earliest `MAX_WEEKS_PER_CALL` of them; the rest stay due for the next
    read. Only when none is left is a failed week retried, one at a time and once its last failure is
    `RETRY_BACKOFF` old, so a week that always fails cannot keep a good one from being written.
    """
    now = now or datetime.now(timezone.utc)
    due = [w for w in weeks if is_due(w, plan_start, today)]
    fresh = sorted(w["week_number"] for w in due if not w.get("detail_failed"))
    if fresh:
        return fresh[:MAX_WEEKS_PER_CALL]
    retry = sorted(
        w["week_number"] for w in due
        if w.get("detail_failed_at") is None or now - w["detail_failed_at"] >= RETRY_BACKOFF
    )
    return retry[:1]


def redo_eligible(
    weeks: list[int], plan_start: date, today: date, edited: set[int], matched: set[int],
) -> list[int]:
    """Which of these Detailed weeks a VDOT refresh may still rewrite (#87): not started on `today` (so never
    the current week), no applied chat edit, no matched Activity."""
    return [n for n in weeks if week_start(plan_start, n) > today and n not in edited and n not in matched]


def redo_batch(weeks: list[dict]) -> list[dict]:
    """The weeks of one redo call. Weeks not yet tried go first, `MAX_WEEKS_PER_CALL` at a time; then the one that
    failed longest ago, alone, so a week that keeps failing cannot take another down with it."""
    fresh = [w for w in weeks if w["redo_failed_at"] is None]
    if fresh:
        return fresh[:MAX_WEEKS_PER_CALL]
    return sorted(weeks, key=lambda w: w["redo_failed_at"])[:1]


def _line(week: dict, plan_start: date) -> str:
    return (
        f"- Week {week['week_number']} (starts {week_start(plan_start, week['week_number']).isoformat()}, "
        f"{week['phase']}, {week['kind']}): weekly volume {week['weekly_volume_km']:g} km"
        + (f", long run limit {week['long_run_limit_km']:g} km" if week["long_run_limit_km"] is not None else "")
    )


def build_detail_messages(
    goal: GoalRequest,
    weeks: list[dict],
    plan_start: date,
    today: date,
    profile: dict | None,
    activities: list[dict],
    runner_messages: list[str],
    facts: list[dict],
) -> list[dict]:
    paces = training_paces(goal.vdot)
    zones = profile_zones(profile)
    reported = "\n".join(f"- {m}" for m in runner_messages) or "- Nothing."
    remembered = "\n".join(f"- {f['text']}" for f in facts) or "- Nothing yet."
    user = (
        "Write the workouts of skeleton-only weeks of this athlete's plan, close to the day, from what the athlete "
        "has actually run and their current fitness.\n"
        f"- Today: {today.isoformat()}\n"
        f"- Distance: {goal.distance.replace('_', ' ').title()}\n"
        f"- Target finish time: {goal.target_time}\n"
        f"- Race date: {goal.race_date.isoformat()}\n"
        f"- Current VDOT (Daniels): {goal.vdot:g}. Calibrate everything from it, not from earlier weeks\n"
        "- Training paces per km: "
        f"easy {format_pace(paces['easy_fast'])}-{format_pace(paces['easy_slow'])}, "
        f"marathon {format_pace(paces['marathon'])}, "
        f"threshold {format_pace(paces['threshold'])}, "
        f"interval {format_pace(paces['interval'])}\n"
        f"{zones_line(profile)}"
        "- Weekly availability (hard limits, per weekday):\n"
        f"{_availability_lines(goal)}\n"
        f"- Injury history: {goal.injury_history or 'none reported'}\n\n"
        "Weeks to detail now:\n"
        + "\n".join(_line(w, plan_start) for w in weeks)
        + "\n\n"
        + _activities_block(activities, zones)
        + "\n\nWHAT THE RUNNER REPORTED IN CHAT (latest messages, oldest first; look for pain, injury, "
        "illness or fatigue and cut volume and intensity within the week's limits if present)\n"
        + reported
        + "\n\nWHAT YOU REMEMBER ABOUT THE RUNNER (confirmed facts)\n"
        + remembered
        + "\n\nIf the recent runs show the athlete missing or overshooting the plan, write the weeks the athlete can "
        "actually do. Never change a week's Weekly volume, break its Long run limit or the weekly availability. "
        "The summary can be one short sentence."
    )
    return [
        {"role": "system", "content": f"{SYSTEM_PROMPT}\n{language_instruction()}"},
        {"role": "user", "content": user},
    ]


def parse_week_details(arguments: dict, weeks: list[dict], vdot: float | None) -> dict[int, list[WorkoutSession]]:
    """The workouts for exactly these skeleton weeks. Raises ValueError for malformed output or a run longer
    than its week's Long run limit. Intensity and volume breaches are only logged, as for the Goal's call."""
    try:
        detailed = parse_detailed_weeks(arguments, [w["week_number"] for w in weeks])
    except (KeyError, TypeError) as exc:
        raise ValueError(f"malformed week detail: {exc}") from exc
    plan_weeks = []
    for w in weeks:
        runs = detailed[w["week_number"]]
        limit = w["long_run_limit_km"]
        for run in runs:
            if limit is not None and run.type.strip().lower() != "rest" and run.distance_km > limit + KM_TOLERANCE:
                raise ValueError(
                    f"week {w['week_number']} {run.day}: {run.distance_km:g} km is over the Long run limit {limit:g} km"
                )
        plan_weeks.append(PlanWeek(
            week_number=w["week_number"], phase=w["phase"], workouts=runs, detailed=True,
            weekly_volume_km=w["weekly_volume_km"], long_run_limit_km=limit, kind=w["kind"],
        ))
    plan = PlanResponse(
        plan_id="", goal_id="", summary="", start_date=date.today(), language=get_language(),
        total_weeks=len(plan_weeks), phase_breakdown={}, weeks=plan_weeks,
    )
    log_intensity_breaches(plan, vdot)
    log_volume_breaches(plan)
    return detailed
