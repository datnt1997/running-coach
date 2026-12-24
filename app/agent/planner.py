import logging
from datetime import date

from app.agent.prompt import build_messages
from app.agent.skeleton import PHASE_NAMES, SkeletonWeek, build_skeleton, monday_of
from app.agent.validation import intensity_reasons, reason_text
from app.ai.client import AIClient
from app.ai.factory import get_ai_client
from app.ai.tools import TOOLS
from app.i18n import get_language
from app.models.goal import GoalRequest
from app.models.plan import PlanResponse, PlanWeek, WorkoutSession
from app.segments import parse_segments, parse_strides


logger = logging.getLogger(__name__)


class PlanGenerationError(Exception):
    """Raised when the AI client returns malformed or unusable plan output."""


DETAIL_WEEKS = 2  # weeks the Goal call writes; the rest stay skeleton-only until they are near (ADR 0003)
VOLUME_TOLERANCE = 0.10  # a detailed week may differ this much from its skeleton Weekly volume


def parse_detailed_weeks(arguments: dict, wanted: list[int]) -> dict[int, list[WorkoutSession]]:
    """The workouts of each week the detail_plan_weeks call wrote, exactly the `wanted` weeks.
    Raises KeyError, TypeError or ValueError on malformed output."""
    detailed: dict[int, list[WorkoutSession]] = {}
    for week in arguments["weeks"]:
        number = int(week["week_number"])
        if number not in wanted or number in detailed:
            raise ValueError(f"week {number} was not asked for")
        detailed[number] = [
            WorkoutSession(
                day=w["day"],
                type=w["type"],
                distance_km=float(w["distance_km"]),
                pace_zone=w["pace_zone"],
                notes=w.get("notes"),
                segments=parse_segments(w.get("segments"), float(w["distance_km"])),
                strides=bool(parse_strides(w.get("strides"))),
            )
            for w in week["workouts"]
        ]
    if sorted(detailed) != sorted(wanted):
        raise ValueError(f"expected weeks {sorted(wanted)}, got {sorted(detailed)}")
    return detailed


def _parse_detail_arguments(arguments: dict, skeleton: list[SkeletonWeek], goal: GoalRequest, start: date) -> PlanResponse:
    """The whole Plan: every skeleton week, with workouts for the weeks the AI detailed."""
    try:
        detailed = parse_detailed_weeks(arguments, [w.week_number for w in skeleton[:DETAIL_WEEKS]])

        weeks = [
            PlanWeek(
                week_number=s.week_number,
                phase=PHASE_NAMES[s.phase],
                workouts=detailed.get(s.week_number, []),
                detailed=s.week_number in detailed,
                weekly_volume_km=s.weekly_volume_km,
                long_run_limit_km=s.long_run_limit_km,
                kind=s.kind,
            )
            for s in skeleton
        ]
        phase_breakdown: dict[str, int] = {}
        for w in weeks:
            phase_breakdown[w.phase] = phase_breakdown.get(w.phase, 0) + 1

        return PlanResponse(
            # plan_id / goal_id are assigned after persistence; placeholders here.
            plan_id="",
            goal_id="",
            summary=arguments["summary"],
            start_date=start,
            language=get_language(),
            total_weeks=len(weeks),
            phase_breakdown=phase_breakdown,
            weeks=weeks,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanGenerationError(
            f"AI returned malformed training plan: {exc}"
        ) from exc


def log_volume_breaches(plan: PlanResponse) -> None:
    """Log each detailed week whose runs do not add up to its skeleton Weekly volume (within tolerance)."""
    for week in plan.weeks:
        if not week.detailed or not week.weekly_volume_km:
            continue
        total = sum(w.distance_km for w in week.workouts if w.type.strip().lower() != "rest")
        if abs(total - week.weekly_volume_km) > VOLUME_TOLERANCE * week.weekly_volume_km:
            logger.warning(
                "Detailed week %s is off its skeleton volume: %.1f km written, %.1f km planned",
                week.week_number, total, week.weekly_volume_km,
            )


def log_intensity_breaches(plan: PlanResponse, vdot: float | None) -> None:
    """Log each way a generated Plan breaks an intensity rule (#67). Only logged for now, never refused, to see
    how often it happens. Weekly volume is the week's total as generated."""
    breaches = []
    for week in plan.weeks:
        runs = [w for w in week.workouts if w.type.strip().lower() != "rest" and w.distance_km > 0]
        volume = round(sum(w.distance_km for w in runs), 2)
        for w in runs:
            segments = [s.model_dump(exclude_none=True) if hasattr(s, "model_dump") else dict(s) for s in w.segments or ()]
            run = {"type": w.type, "segments": segments or None}
            breaches += intensity_reasons(run, volume, vdot, week=week.week_number, day=w.day)
    for b in breaches:
        logger.warning("Generated Plan fails the intensity check: %s (%s)", b["code"], reason_text(b))


async def generate_plan(
    goal: GoalRequest,
    client: AIClient | None = None,
    profile: dict | None = None,
    today: date | None = None,
    proven_long_run_km: float | None = None,
) -> PlanResponse:
    """Build the Plan for a validated goal: the skeleton in Python (every week), then one small AI call that
    details the first DETAIL_WEEKS weeks. Raises PlanGenerationError on malformed output. An explicit
    ``client`` may be supplied (e.g. by the API layer / tests); otherwise the configured provider client is
    created via the factory.
    """
    if client is None:
        client = get_ai_client()
    today = today or date.today()
    start = monday_of(today)
    skeleton = build_skeleton(
        distance=goal.distance,
        race_date=goal.race_date,
        vdot=goal.vdot,
        weekly_availability=[d.model_dump(by_alias=True) for d in goal.weekly_availability],
        weekly_km=goal.weekly_km,
        longest_run_km=goal.longest_run_km,
        today=start,
        recent_peak_km=goal.recent_peak_weekly_km,
        proven_long_run_km=proven_long_run_km,
    )
    if skeleton and skeleton[0].weekly_volume_km + 0.05 < goal.weekly_km:
        logger.warning(
            "Skeleton starts at %.1f km, below the current %.1f km: the Weekly availability cannot hold more",
            skeleton[0].weekly_volume_km, goal.weekly_km,
        )
    messages = build_messages(goal, today=today, profile=profile, skeleton=skeleton, detail_weeks=DETAIL_WEEKS)

    response = await client.generate(messages, tools=TOOLS)

    if not response.tool_calls:
        raise PlanGenerationError(
            "AI did not return a detail_plan_weeks tool call."
        )

    plan = _parse_detail_arguments(response.tool_calls[0].arguments, skeleton, goal, start)
    log_intensity_breaches(plan, goal.vdot)
    log_volume_breaches(plan)
    return plan
