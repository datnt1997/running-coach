"""The Run comment (#123): the run page's Lap table, and the one AI call that writes the comment.

Python decides what the coach is given and what it may judge: the labels asked for, the basis of the pace
label and which warm-up or recovery it may mention. The model never works a figure out itself.
"""
import logging
from datetime import timedelta

from app.agent.laps import (
    MIN_WORK_M, REASON_CODES, LapAnalysis, Part, analyze_laps, laps_text, recorded_lines,
    recorded_parts,
)
from app.agent.pace_check import goal_pace, unknown_paces
from app.agent.prompt import lactate_threshold_text, target_hr_text, zones_line
from app.agent.validation import is_structured
from app.agent.weather import WEATHER_GUIDANCE, weather_text
from app.ai.client import AIClient
from app.ai.tools import comment_run_tool
from app.i18n import language_instruction, pace_warning
from app.models.lap import Lap
from app.models.plan import PlannedWorkout
from app.models.run import Run
from app.segments import extras_text
from app.vdot import format_pace, intensity_pace_texts, training_paces

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are the runner's running coach. You comment on one run of theirs, from its Laps and the figures below.

COMMENT
- Say how the session went and what to take from it. Analytical and direct, no filler, at most about 150 words.
- Markdown is fine; no table, the page already shows the Lap table.
- Quote only figures given below. Paces, targets and heart-rate zones are computed by the app: never derive, \
average or invent one. Write every pace as m:ss/km.

WARM-UP, RECOVERY AND COOL-DOWN
- Never criticise a slow warm-up, recovery or cool-down; walking a recovery is fine.
- You may mention one that the data marks as faster than the fast end of E pace, or a missing warm-up when the \
data says so. Only then.

ADHERENCE, asked only for a run with a Planned workout
- pace_adherence: 'on_target', 'too_fast' or 'too_slow', on the basis given under HOW TO JUDGE PACE.
- hr_adherence: the whole run's average heart rate against the target zone ('on_target', 'above_prescribed', \
'below_prescribed'), or 'unavailable' when either is missing; never guess a zone or a maximum heart rate.
- load_adherence: the whole run's load, volume and intensity ('on_target', 'overreaching', 'underloaded').

Call the comment_run tool."""

ON_REPS = "judge pace_adherence from the reps against their targets only; warm-up, recovery, cool-down and the whole-run average do not count."
ON_WHOLE_RUN = "no fast running was planned: judge pace_adherence on the whole run."
NOT_JUDGED = (
    "fast running was planned but the reps cannot be identified: pace is not judged, so give no rep figures, "
    "call no lap a rep and do not say whether the planned paces were met."
)
NO_TARGET = (
    "fast running was planned and the reps are listed under LAPS, but there is no target pace for them: pace is "
    "not judged, so do not say whether the planned paces were met."
)
NO_REPS = (
    "fast running was planned but no lap stands out as a rep: pace is not judged, so give no rep figures and do "
    "not say whether the planned paces were met."
)
ADHERENCE_CODES = {
    "pace_adherence": ("on_target", "too_fast", "too_slow"),
    "hr_adherence": ("on_target", "above_prescribed", "below_prescribed", "unavailable"),
    "load_adherence": ("on_target", "overreaching", "underloaded"),
}
EASY_PARTS = ("warm-up", "recovery", "cool-down")


class CommentFailed(Exception):
    """The model gave no usable comment; nothing is to be stored."""


def _fast_planned(planned: PlannedWorkout | None) -> bool:
    return planned is not None and is_structured(planned.workout_type, planned.segments)


def pace_basis(planned: PlannedWorkout, analysis: LapAnalysis | None) -> tuple[bool, str]:
    """Whether the pace label is judged, and what the prompt says about it."""
    if not _fast_planned(planned):
        return True, ON_WHOLE_RUN
    if analysis and analysis.status == "ok":
        judged = any(r.target or r.watch_target for r in analysis.reps)
        return (True, ON_REPS) if judged else (False, NO_TARGET)
    return False, NOT_JUDGED if analysis and analysis.status == "no_lap_per_rep" else NO_REPS


def read_laps(laps: list[Lap], planned: PlannedWorkout | None, vdot: float | None) -> LapAnalysis | None:
    """The laps against the day's Planned workout; None for a run without laps."""
    if not laps:
        return None
    paces = training_paces(float(vdot)) if vdot else None
    return analyze_laps(laps, planned.segments if planned else None, paces)


def _row(lap: str | None, part: Part, role: str | None = None, rep: int | None = None) -> dict:
    return {
        "lap": lap,
        "role": role,
        "rep": rep,
        "intensity": part.intensity,
        "distanceKm": part.km,
        "movingSeconds": part.moving_s,
        "paceSecPerKm": part.pace,
        "offSecPerKm": part.diff,
        "avgHr": None if part.average_heartrate is None else round(part.average_heartrate),
        "maxHr": None if part.max_heartrate is None else round(part.max_heartrate),
        "cadenceSpm": None if part.cadence_spm is None else round(part.cadence_spm),
    }


def lap_table(laps: list[Lap], analysis: LapAnalysis | None) -> dict:
    """The run page's Lap table. With the reps identified each row is a part with its role; otherwise the
    rows are the laps as the watch recorded them, with no role or target, and `note` says why."""
    if analysis is None:
        return {"identified": False, "note": None, "rows": [], "total": None}
    identified = analysis.status == "ok"
    note = None
    if analysis.status == "no_lap_per_rep":
        note = "one_lap" if len(laps) == 1 else REASON_CODES[analysis.reason]
    rows, first, reps = [], 1, 0
    for part in (analysis.parts if identified else recorded_parts(laps)):
        last = first + part.laps - 1
        number = str(first) if first == last else f"{first}-{last}"
        first = last + 1
        rep = None
        if part.label == "work":
            reps += 1
            rep = reps
        rows.append(_row(number, part, part.label if identified else None, rep))
    return {"identified": identified, "note": note, "rows": rows, "total": _row(None, analysis.total)}


def _may_mention(analysis: LapAnalysis, planned: PlannedWorkout | None, paces: dict[str, int] | None) -> list[str]:
    """What the coach may say about the running around the reps; empty when the reps are not identified."""
    if analysis.status != "ok":
        return []
    out = []
    if analysis.parts[0].label == "work" and (analysis.from_watch or _fast_planned(planned)):
        out.append("- There was no warm-up before the first rep: you may mention it.")
    if paces:
        out += [
            f"- The {p.label} at {format_pace(p.pace)}/km was faster than the fast end of E pace "
            f"({format_pace(paces['easy_fast'])}/km): you may mention it."
            for p in analysis.parts
            if p.label in EASY_PARTS and p.distance_m >= MIN_WORK_M and p.pace < paces["easy_fast"]
        ]
    return out


def _laps_section(laps: list[Lap], analysis: LapAnalysis | None) -> str:
    if analysis is None:
        return "LAPS\nNo laps were recorded for this run."
    if analysis.status == "ok":
        return "LAPS\n" + laps_text(analysis, for_chat=False)
    return "LAPS (as the watch recorded them)\n" + "\n".join(recorded_lines(recorded_parts(laps)))


def build_comment_messages(
    run: Run, laps: list[Lap], planned: PlannedWorkout | None, profile: dict | None, vdot: float | None,
    analysis: LapAnalysis | None, how_to_judge_pace: str | None,
) -> list[dict]:
    """`analysis` is `read_laps` of these laps; `how_to_judge_pace` is None without a Planned workout."""
    paces = training_paces(vdot) if vdot else None
    blocks = []
    if planned is None:
        blocks.append(
            "PLANNED WORKOUT\nNone that day: comment on the run as it was; there is no Adherence to judge."
        )
    else:
        blocks.append("\n".join(filter(None, [
            "PLANNED WORKOUT THAT DAY",
            f"- {planned.workout_type} {planned.distance_km:g} km, pace zone {planned.pace_zone}"
            f"{extras_text(planned.segments, planned.strides, intensity_pace_texts(paces))}",
            f"- {target_hr_text(planned.workout_type, profile)}",
            lactate_threshold_text(profile).strip(),
        ])))
    figures = [
        "THE RUN",
        f"- Date: {run.day.isoformat()}",
        f"- Distance: {run.distance_m / 1000:.2f} km",
        f"- Moving time: {timedelta(seconds=run.moving_s)}",
        f"- Average pace: {'unknown' if run.pace_sec_per_km is None else format_pace(round(run.pace_sec_per_km)) + '/km'}",
        f"- Average heart rate: {f'{run.average_heartrate:.0f} bpm' if run.average_heartrate else 'not recorded'}",
    ]
    if paces:
        figures.append(f"- E pace: {format_pace(paces['easy_fast'])}-{format_pace(paces['easy_slow'])}/km")
    figures.append(zones_line(profile).strip())
    if run.weather:
        figures += [f"- Weather: {weather_text(run.weather)}", WEATHER_GUIDANCE]
    blocks.append("\n".join(figures))
    blocks.append(_laps_section(laps, analysis))
    if analysis:
        mentions = _may_mention(analysis, planned, paces)
        if mentions:
            blocks.append("\n".join(["AROUND THE REPS", *mentions]))
    if how_to_judge_pace:
        blocks.append(f"HOW TO JUDGE PACE\n- {how_to_judge_pace}")
    elif analysis and analysis.status == "no_lap_per_rep":
        blocks.append("The laps do not show reps: give no rep figures and call no lap a rep.")
    return [
        {"role": "system", "content": f"{SYSTEM_PROMPT}\n{language_instruction()}"},
        {"role": "user", "content": "\n\n".join(blocks)},
    ]


async def _ask(client: AIClient, messages: list[dict], tool: dict) -> tuple[str, dict]:
    """One model call: the comment and the labels asked for. Raises CommentFailed on a malformed answer."""
    response = await client.generate(messages, tools=[tool])
    if not response.tool_calls:
        raise CommentFailed("no tool call")
    arguments = response.tool_calls[0].arguments
    comment = arguments.get("comment")
    if not isinstance(comment, str) or not comment.strip():
        raise CommentFailed("no comment")
    labels = {name: arguments.get(name) for name in tool["parameters"]["properties"] if name != "comment"}
    if any(value not in ADHERENCE_CODES[name] for name, value in labels.items()):
        raise CommentFailed(f"bad labels {labels}")
    return comment.strip(), labels


async def write_comment(
    client: AIClient, run: Run, laps: list[Lap], planned: PlannedWorkout | None,
    profile: dict | None, vdot: float | None, goal: dict | None,
) -> tuple[str, dict]:
    """The comment on a run and, with a Planned workout, its Adherence codes (pace "unavailable" when it is not
    judged). A pace the model was not given costs one correction call; if it stays, the comment says so."""
    analysis = read_laps(laps, planned, vdot)
    judged, how_to_judge_pace = (False, None) if planned is None else pace_basis(planned, analysis)
    messages = build_comment_messages(run, laps, planned, profile, vdot, analysis, how_to_judge_pace)
    asked = []
    if planned is not None:
        asked = [name for name in ADHERENCE_CODES if judged or name != "pace_adherence"]
    tool = comment_run_tool({name: ADHERENCE_CODES[name] for name in asked})
    comment, labels = await _ask(client, messages, tool)

    given = [m["content"] for m in messages] + [goal_pace(goal) or ""]
    bad = unknown_paces(comment, given)
    if bad:
        logger.warning("Run comment states paces it was not given: %s", bad)
        correction = messages + [
            {"role": "assistant", "content": comment},
            {"role": "user", "content": (
                "APP CHECK (not from the runner): your comment states pace(s) "
                + ", ".join(f"{p}/km" for p in bad)
                + " that appear nowhere in the data you were given. Call comment_run again, quoting only listed "
                "paces. Do not mention this check."
            )},
        ]
        try:
            comment, labels = await _ask(client, correction, tool)
        except Exception:
            logger.exception("Run comment pace correction failed")
        bad = unknown_paces(comment, given)
        if bad:
            comment = f"{comment}\n\n{pace_warning(bad)}"
    if planned is not None and "pace_adherence" not in labels:
        labels["pace_adherence"] = "unavailable"
    return comment, labels
