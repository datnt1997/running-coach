import logging
from datetime import date

from app.agent.prompt import build_messages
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


def _parse_plan_arguments(arguments: dict, goal: GoalRequest) -> PlanResponse:
    try:
        weeks_raw = arguments["weeks"]
        weeks: list[PlanWeek] = []
        for week in weeks_raw:
            workouts = [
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
            weeks.append(
                PlanWeek(
                    week_number=int(week["week_number"]),
                    phase=week["phase"],
                    workouts=workouts,
                )
            )

        phase_breakdown = {k: int(v) for k, v in arguments["phase_breakdown"].items()}

        return PlanResponse(
            # plan_id / goal_id / start_date are assigned after persistence; placeholders here.
            plan_id="",
            goal_id="",
            summary=arguments["summary"],
            start_date=date.today(),
            language=get_language(),
            total_weeks=int(arguments["total_weeks"]),
            phase_breakdown=phase_breakdown,
            weeks=weeks,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanGenerationError(
            f"AI returned malformed training plan: {exc}"
        ) from exc


def log_intensity_breaches(plan: PlanResponse, vdot: float | None) -> list[dict]:
    """Log each way a generated Plan breaks an intensity limit (#67). Only logged for now, never refused, to see
    how often it happens. Weekly volume is the week's total as generated."""
    breaches = []
    for week in plan.weeks:
        runs = [w for w in week.workouts if w.type.strip().lower() != "rest" and w.distance_km > 0]
        volume = round(sum(w.distance_km for w in runs), 2)
        for w in runs:
            segments = [s.model_dump() if hasattr(s, "model_dump") else dict(s) for s in w.segments or ()]
            run = {"type": w.type, "segments": segments or None}
            breaches += intensity_reasons(run, volume, vdot, week=week.week_number, day=w.day)
    for b in breaches:
        logger.warning("Generated Plan breaks an intensity limit: %s (%s)", b["code"], reason_text(b))
    return breaches


async def generate_plan(
    goal: GoalRequest, client: AIClient | None = None, profile: dict | None = None
) -> PlanResponse:
    """Generate a training plan for a validated goal via the configured AI client.

    Calls the AI client exactly once and parses the structured tool output into
    a PlanResponse. Raises PlanGenerationError on malformed output. An explicit
    ``client`` may be supplied (e.g. by the API layer / tests); otherwise the
    configured provider client is created via the factory.
    """
    if client is None:
        client = get_ai_client()
    messages = build_messages(goal, profile=profile)

    response = await client.generate(messages, tools=TOOLS)

    if not response.tool_calls:
        raise PlanGenerationError(
            "AI did not return a generate_training_plan tool call."
        )

    plan = _parse_plan_arguments(response.tool_calls[0].arguments, goal)
    log_intensity_breaches(plan, goal.vdot)
    return plan
