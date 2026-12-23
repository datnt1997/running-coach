"""The Plan chat's edit step: the request the coach hands over, the edit model's prompt, its proposal.

The chat model never edits the Plan. It ends a reply with [[EDIT: <request>]]; the edit
model (PLAN_EDIT_AI_PROVIDER) turns the request into a propose_plan_edit tool call;
`app.agent.validation.check_plan_edit` decides whether it may be shown to the Runner.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta

from app.agent.validation import (
    WEEKDAYS, intensity_limits_text, long_run_limit_km, longest_i_bout_km, reason_text, week_volume,
)
from app.segments import extras_text, parse_segments, parse_strides, strides_text

_MARKER = re.compile(r"\[\[EDIT:\s*(.*?)\s*\]\]", re.DOTALL)
_UNCLOSED_MARKER = re.compile(r"\[\[EDIT:.*", re.DOTALL)
MAX_REQUEST_CHARS = 500


def split_edit_request(reply: str) -> tuple[str, str | None]:
    """The reply without its [[EDIT: ...]] marker, and the requested change if there is one."""
    found = _MARKER.findall(reply)
    visible = _UNCLOSED_MARKER.sub("", _MARKER.sub("", reply)).strip()
    request = " ".join(found[0].split()) if found else ""
    return visible, (request[:MAX_REQUEST_CHARS] or None)


def workout(type_: str, km, pace_zone=None, notes=None, segments=None, strides=None) -> dict:
    """A workout as the edit code handles it. `segments` None / `strides` None mean "not given" (a proposal
    that leaves them out keeps those of the same run before); a stored workout always has `strides` a bool."""
    return {
        "type": str(type_).strip(),
        "distanceKm": round(float(km or 0), 2),
        "paceZone": pace_zone or None,
        "notes": notes or None,
        "segments": [dict(s) for s in segments] if segments else None,
        "strides": None if strides is None else bool(strides),
    }


def plan_days(rows: list[dict], weeks: list[dict] | None = None) -> dict[int, dict[str, list[dict]]]:
    """A Plan's workout rows as week -> day -> workouts. A skeleton-only week (not `detailed` in `weeks`)
    is present with no days."""
    out: dict[int, dict[str, list[dict]]] = {
        w["week_number"]: {} for w in weeks or [] if not w["detailed"]
    }
    for r in rows:
        out.setdefault(r["week_number"], {}).setdefault(r["day_of_week"], []).append(
            workout(r["workout_type"], r["distance_km"], r["pace_zone"], r["notes"], r.get("segments"), r.get("strides"))
        )
    return out


def plain(value):
    """Tool-call arguments as plain dicts and lists (Gemini returns proto containers)."""
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [plain(v) for v in value]
    if hasattr(value, "items"):
        return {k: plain(v) for k, v in value.items()}
    if hasattr(value, "__iter__") and not isinstance(value, (str, bytes)):
        return [plain(v) for v in value]
    return value


def parse_proposal(arguments: dict) -> dict[int, dict[str, list[dict]]]:
    """The tool call's weeks as week -> day -> workouts. Raises ValueError on malformed input.

    A proposal that only asks for a Goal change may give no weeks; the rules reject it as such.
    """
    weeks = arguments.get("weeks")
    if weeks is None and arguments.get("goal_change"):
        weeks = []
    if not isinstance(weeks, list) or not (weeks or arguments.get("goal_change")):
        raise ValueError("no weeks")
    out: dict[int, dict[str, list[dict]]] = {}
    for week in weeks:
        number = int(week["week_number"])
        if number in out:
            raise ValueError(f"week {number} given twice")
        days: dict[str, list[dict]] = {}
        for w in week.get("workouts") or []:
            if w.get("day") not in WEEKDAYS:
                raise ValueError(f"bad day {w.get('day')!r}")
            km = float(w.get("distance_km") or 0)
            if not 0 <= km <= 100:
                raise ValueError(f"bad distance {km}")
            strides = parse_strides(w.get("strides"))
            days.setdefault(w["day"], []).append(workout(
                w.get("type") or "easy", km, w.get("pace_zone"), w.get("notes"),
                parse_segments(w.get("segments"), km), strides,
            ))
        out[number] = days
    return out


EDIT_SYSTEM_PROMPT = """\
PLAN EDIT TASK. You change a runner's training Plan by calling the propose_plan_edit tool exactly once. \
Propose the change that was requested; never replace it with a different change to fit the rules below. \
Where the request leaves something open (where a missed run's distance goes, which later day a moved workout \
takes), follow them. The app checks your proposal against these hard rules and, if one is broken, refuses it \
and tells the runner why:
- Never change a week before the current one, nor a day that already has a run matched to it. An earlier \
day of the current week with no run matched (tagged "past, no run matched") is a missed day and may change: \
when you move or drop its run, set that day to rest (distance 0) so it no longer counts in the week.
- Weekly availability (below) is a hard limit per weekday: number of runs, longest run, whether Quality \
workouts (tempo, interval, repetition, marathon_pace) are allowed. Break it only if the runner explicitly \
asked to break it once; then name that one day in `override`.
- A week never totals more than its Weekly volume (below). The longest run stays within the Long run limit.
- A missed Quality workout, missed for a practical reason (busy, weather, travel) while the runner feels \
fine: move it to a later day of the same week and set the missed day to rest, so the week keeps the same \
number of Quality workouts and the same total.
- A missed Quality workout, missed because the runner was tired, ill or injured: drop it, never make it up. \
Its distance may go to the week's remaining Easy runs, within the limits above, or let it go.
- A missed Easy run: spread its distance over the week's remaining Easy runs, within the limits above, or let \
it go.
- Returning after time off: on the return days the runner asks to ease, a Quality workout becomes an Easy \
run (type easy, pace zone Z2) of at most the same distance; nothing is moved to later days.
- Never change the race, target time or race date; if that is asked, fill `goal_change` instead.
- Every run has `segments`: how its distance splits by intensity (E, M, T, I, R), in running order, adding up \
to distance_km. Each segment is one continuous bout; the warm-up and the cool-down are E segments, never part \
of a T, I or R segment. A rest between reps given by time is a segment with `rest_s` (seconds) and `mode` (jog, walk or stand): it adds no \
km, so keep it, mode included, as listed unless the request is about it; a recovery given by distance is an E segment. When you change a run's distance, change its segments to \
match and keep the warm-up and cool-down as they are unless the request is about them. A day you do not change \
keeps its segments as listed.
- Intensity limits per session, counting only the distance at that intensity (the warm-up, cool-down and \
jogs are E): M at most 20% of Weekly volume and 29 km, T at most 10% of Weekly volume, I at most 8% of Weekly \
volume and 10 km, R at most 5% of Weekly volume and 8 km. The week lines below give the km. One continuous I \
bout lasts at most 5 minutes (the longest I bout is given below); two I segments next to each other are one \
bout, so put a rest (`rest_s`) or an E jog between repeats. Every changed Quality workout (tempo, interval, repetition, \
marathon_pace) must have segments, and a run with any M, T, I or R segment is a Quality workout whatever its \
type. Propose the change as asked; the app refuses one that breaks these.
- Strides (STRIDES) are a supplementary drill: set `strides` to true on an Easy or Long run to add them, \
false to remove them. You cannot change their number, length or recovery. They are not a segment and do not \
make the run a Quality workout.
- Give every workout of each week you change, unchanged days included. Keep each week's phase.
Write the summary in the runner's language."""
EDIT_SYSTEM_PROMPT = EDIT_SYSTEM_PROMPT.replace("STRIDES", strides_text())


def _availability_lines(availability: list[dict]) -> list[str]:
    lines = []
    for d in availability:
        if d["slots"] == 0:
            lines.append(f"- {d['day']}: rest day, no runs")
            continue
        cap = f"at most {d['maxKm']} km each" if d.get("maxKm") is not None else "no distance cap"
        quality = "Quality allowed" if d.get("qualityAllowed", True) else "no Quality workouts"
        lines.append(f"- {d['day']}: up to {d['slots']} run(s), {cap}, {quality}")
    return lines


def build_edit_messages(
    *,
    request: str,
    runner_message: str,
    goal: dict,
    plan: dict,
    days: dict[int, dict[str, list[dict]]],
    today: date,
    locked_days: set[tuple[int, str]],
    weekly_volumes: dict[int, float],
    long_run_pace_sec_per_km: int | None,
    long_run_limits: dict[int, float] | None = None,
) -> list[dict]:
    """Prompt for the edit model: the rules, the editable weeks, and the request."""
    start = plan["start_date"]
    current_week = max(1, (today - start).days // 7 + 1)
    lines = [
        f"TODAY: {today.strftime('%A')} {today.isoformat()} (Plan week {current_week})",
        f"GOAL: {goal['distance']} in {goal['target_time']}, race date {goal['race_date']} (fixed)",
        "WEEKLY AVAILABILITY:",
        *_availability_lines(goal["weekly_availability"]),
    ]
    bout = longest_i_bout_km(goal.get("vdot"))
    if bout:
        lines.append(f"Longest I bout {round(bout, 1)} km (5 minutes at this runner's I pace)")
    lines.append("PLAN WEEKS FROM THE CURRENT ONE (earlier weeks cannot change):")
    for week in range(current_week, plan["total_weeks"] + 1):
        week_days = days.get(week, {})
        volume = week_volume(weekly_volumes, week, week_days)
        limit = (long_run_limits or {}).get(week)
        if limit is None:
            limit = long_run_limit_km(volume, long_run_pace_sec_per_km, goal["distance"])
        lines.append(
            f"Week {week}: Weekly volume {volume} km, Long run limit about {limit} km; "
            f"per-session limits {intensity_limits_text(volume)}"
        )
        for day in WEEKDAYS:
            when = start + timedelta(days=(week - 1) * 7 + WEEKDAYS.index(day))
            tags = []
            if (week, day) in locked_days:
                tags.append("run matched, cannot change")
            elif when < today and any(w["type"].lower() != "rest" and w["distanceKm"] > 0 for w in week_days.get(day, [])):
                tags.append("past, no run matched")
            runs = ", ".join(
                f"{w['type']} {w['distanceKm']} km" + (f" {w['paceZone']}" if w["paceZone"] else "")
                + extras_text(w.get("segments"), w.get("strides"))
                for w in week_days.get(day, [])
            ) or "nothing"
            tag = f" ({'; '.join(tags)})" if tags else ""
            lines.append(f"  {day} {when.isoformat()}: {runs}{tag}")
    lines += ["", f"THE RUNNER SAID: {runner_message}", f"REQUESTED CHANGE: {request}"]
    return [{"role": "system", "content": EDIT_SYSTEM_PROMPT}, {"role": "user", "content": "\n".join(lines)}]


def recent_edits_block(edits: list[dict]) -> str | None:
    """Plan chat prompt block: the latest edit proposals and what became of them."""
    if not edits:
        return None
    lines = ["RECENT PLAN EDITS (newest first; the app's decisions, relay refusals honestly)"]
    for e in edits:
        text = f"- {e['status']}: {e['request']}"
        if e.get("summary"):
            text += f" ({e['summary']})"
        if e.get("reasons"):
            text += "; refused because " + "; ".join(reason_text(r) for r in e["reasons"])
        if e.get("override"):
            text += f"; one-off availability override on week {e['override']['week']} {e['override']['day']}"
        lines.append(text)
    return "\n".join(lines)
