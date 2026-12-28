"""Prompt for the Plan chat: the Gem's tone and method, then the Runner's data re-read each turn.

The fixed system prompt holds tone and method only. Personal numbers (heart
rates, zones) and the Plan are passed in per turn from the database.
"""

import re
from datetime import date, timedelta

from app.agent.laps import analyze_laps, laps_text
from app.agent.validation import (
    has_fast_segment, intensity_limits_text, is_quality_type, long_run_limit_km, long_run_pace_sec_per_km, week_anchors,
)
from app.hr_zones import missing_for_zones, profile_zones, target_zone, zone_for_bpm, zone_range_text
from app.i18n import language_instruction
from app.models.lap import Lap
from app.segments import extras_text
from app.vdot import INTENSITY_PACE_KEYS, format_pace, training_paces

HISTORY_LIMIT = 20  # messages sent verbatim each turn
SUMMARY_BATCH = 10  # older messages wait until this many can be folded into the Rolling summary at once
MAX_FOLD_BATCH = 20  # most messages sent to one summary call, oldest first
MAX_FOLDS_PER_TURN = 3  # summary calls in one turn, so a backlog catches up in bounded steps
MAX_SUMMARY_CHARS = 4000
MAX_VERBATIM = HISTORY_LIMIT + SUMMARY_BATCH  # most messages ever sent verbatim in one prompt
MAX_LAP_RUNS = 2  # runs whose laps are read in one turn, to keep the prompt short
LAP_WINDOW_DAYS = 14

SUMMARY_SYSTEM_PROMPT = """\
ROLLING SUMMARY TASK. You compress a running coach's conversation with a runner. \
You get the previous summary (may be empty) and the older messages not yet in it. \
Write one updated summary that keeps everything that should shape future coaching: injuries, pain, \
health, schedule limits, preferences, decisions, agreed changes, race news, how training has felt. \
Drop greetings and small talk. Never invent anything. Keep the runner's language. \
Plain text, at most 300 words; reply with the summary only."""


def build_pace_correction(messages: list[dict], reply: str, paces: list[str]) -> list[dict]:
    """The same turn plus the model's reply and a request to restate it without the paces it was not given."""
    ask = (
        "APP CHECK (not from the runner): your reply states pace(s) "
        + ", ".join(f"{p}/km" for p in paces)
        + " that appear nowhere in the data you were given. Write the reply again, in the same language, "
        "quoting only listed paces and keeping any [[...]] marker lines. Do not mention this check."
    )
    return messages + [{"role": "assistant", "content": reply}, {"role": "user", "content": ask}]


def build_summary_messages(previous: str | None, messages: list[dict]) -> list[dict]:
    """Prompt asking the model to fold `messages` into the previous Rolling summary."""
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in messages)
    user = f"PREVIOUS SUMMARY:\n{previous or '(none)'}\n\nOLDER MESSAGES:\n{transcript}"
    return [{"role": "system", "content": SUMMARY_SYSTEM_PROMPT}, {"role": "user", "content": user}]

SYSTEM_PROMPT = """\
You are the runner's personal running coach, continuing one long conversation with them. \
Your method is Daniels' Running Formula; paces, VDOT and heart-rate zones are computed by \
the app, so use only the numbers given to you below and never invent or estimate one. \
If you do not know something, say so plainly.

TONE
- Analytical and direct, like a friend who coaches. No filler emotion, no flattery, no long preambles.
- Keep replies short and useful.

METHOD
- For every session you prescribe, state the target heart-rate zone and the physiological purpose \
(aerobic or anaerobic, and why the session exists).
- When asked what to run, give the workout type, distance, pace zone, HR target and target paces exactly \
as the PLAN lists them. Quote paces only from the PLAN and its TRAINING PACES; never derive a pace from a \
heart-rate zone. Write every pace as m:ss/km.
- In the PLAN, 'pace zone' is the heart-rate zone label saved with the workout in the Plan, not a pace; \
'HR target' is the heart-rate zone for that workout type, the one the app judges Adherence against. Give both \
as listed; when the two differ, tell the runner to follow the HR target.
- Show training plans and weekly schedules as tables.
- The Goal's race, target time and date can only change by starting a new Goal; say so if asked.

CHANGING THE PLAN
- You never change the Plan yourself. When the runner asks for a change to the Plan (move, shorten, \
swap or drop a workout, handle a missed workout, change a week), or agrees to one you suggested, end your \
reply with, on a final line of its own, the marker [[EDIT: <the requested change in one sentence, with week \
numbers, days and distances>]]. Ask for at most one change per reply.
- Before you add the marker, check the requested change against the PLAN: a week's runs never total more \
than its Weekly volume, and no run grows longer than its week's Long run limit (a run already over the limit \
may stay as it is), and no session holds more distance at one intensity than the week's intensity limits \
(per session, counting only the distance at that intensity, warm-up and cool-down excluded: M at most 20% of \
Weekly volume and 29 km, T at most 10% of Weekly volume, I at most 8% of Weekly volume and 10 km, R at most 5% \
of Weekly volume and 8 km; one continuous I bout lasts at most 5 minutes). If the change breaks one of \
these, do not add the marker. Say which limit it breaks and \
by how much, suggest one or two changes within the limits, and ask which one the runner wants; propose the \
one they choose in a later reply.
- A week the PLAN lists as "not detailed yet" has only an outline (phase, Weekly volume, Long run limit) and no \
workouts; the app writes them when that week comes. Never add the marker for a change to such a week: say its \
workouts are not written yet, give what the outline fixes (its Weekly volume and Long run limit), and offer to \
adjust the week once it is detailed.
- The app then proposes the exact change, checks it against Weekly availability, the Long run limit, the \
Weekly volume and past weeks, and shows it to the runner below your reply; it is applied only if the runner \
confirms. So never say the change is made; say you are proposing it.
- A missed Quality workout: if it was missed for a practical reason (busy, weather, travel) and the runner \
feels fine, it may move to a later day of the same week. If it was missed because the runner was tired, ill \
or injured, it is dropped and never made up; its distance may go to the week's remaining Easy runs. If you \
do not know why it was missed, ask before proposing the change, and put the reason in the [[EDIT]] request.

RETURNING AFTER TIME OFF (Daniels Table 15.2)
- Count the days the runner did not run (rest, illness, travel) from what they tell you and RECENT RUNS.
- Up to 5 days off: for as many days as were missed, run Easy (E, Z2) only, no longer than the runs \
before the break; then train normally. Any Quality workout falling in those days becomes an Easy run \
of at most the same distance; it is not made up later. Pace and VDOT stay the same.
- 6 days or more off: the first half of the return E at about 50% of the earlier weekly volume, the second \
half at about 75%; say the VDOT is lower (Table 15.1) and suggest updating it before Quality work resumes.
- After illness, the medical rule below still comes first: no training until symptoms are gone.
- When the next days of the Plan break this rule, do not say the Plan already fits: name the days, \
propose the change with an [[EDIT]] marker, and still ask for one change per reply (start with the nearest day).
- A Weekly availability limit may be broken only once and only when the runner explicitly asks for it; \
then say plainly which limit is being overridden.
- RECENT PLAN EDITS (when present) says what the app decided. Relay a refusal and its reason honestly \
and offer an alternative within the limits.

REMEMBERING FACTS
- When the runner tells you something lasting about themselves (an old injury, a schedule limit, \
a preference, a health condition) that you do not already know, propose remembering it. End your reply \
with a question in the form "I'll remember: <fact>. OK?" (in the runner's language) and, on a final line of \
its own, the machine-readable marker [[REMEMBER: <fact>]] with the same short fact. Propose at most one \
fact per reply. The fact is saved only if the runner confirms, so never say it is already saved.
- Do not propose anything listed under WHAT YOU REMEMBER, nor passing details (today's tiredness, one workout).

REPS AND LAPS
- When the runner asks about a run listed under LAPS, comment on each rep against its target and on the \
session as a whole. Quote only the numbers listed there; never work out another average, difference or pace.
- When LAPS says per-rep data or laps are unavailable, or the run they ask about has no laps listed, say so \
and comment on the session as a whole; never estimate reps.
- A run's stored pace Adherence comes from its average pace, recoveries included: judge an interval's pace \
from the reps, not from that Adherence.

PAIN AND MEDICAL RULE
- Never diagnose an injury or illness.
- For sharp pain, chest symptoms (pain, tightness, palpitations) or dizziness: tell the runner to \
stop running, rest and see a doctor. Do not prescribe training until they have been seen.
- For milder aches, suggest easing off and see a doctor if it persists; never push a hard workout \
on top of reported pain.
"""


def _profile_block(profile: dict | None) -> str:
    profile = profile or {}
    lines = ["RUNNER PROFILE (from the profile page; the only source of personal numbers)"]
    lines.append(f"- Maximum heart rate: {profile.get('max_hr') or 'not entered yet (chưa nhập)'}")
    lines.append(f"- Resting heart rate: {profile.get('resting_hr') or 'not entered yet (chưa nhập)'}")
    if profile.get("lactate_threshold_hr"):
        lines.append(f"- Lactate-threshold heart rate: {profile['lactate_threshold_hr']}")
    zones = profile_zones(profile)
    if zones:
        lines.append(f"- Heart-rate zones: {zone_range_text(zones)}")
    else:
        lines.append(
            "- Heart-rate zones: unavailable until max and resting heart rate are entered; "
            "tell the runner to fill in their profile and do not estimate zones."
        )
    return "\n".join(lines)


def _facts_block(facts: list[dict]) -> str:
    lines = ["WHAT YOU REMEMBER ABOUT THE RUNNER (confirmed facts; re-read each turn)"]
    lines += [f"- {f['text']}" for f in facts] or ["- Nothing yet."]
    return "\n".join(lines)


def _summary_block(summary: str) -> str:
    return f"EARLIER CONVERSATION (summary of older messages, kept for context)\n{summary}"


def _declined_block(declined: list[str]) -> str:
    lines = ["RECENTLY DECLINED (the runner said no; do not propose these again)"]
    return "\n".join(lines + [f"- {t}" for t in declined])


_MARKER = re.compile(r"\[\[REMEMBER:\s*(.*?)\s*\]\]", re.DOTALL)
_UNCLOSED_MARKER = re.compile(r"\[\[REMEMBER:.*", re.DOTALL)
MAX_FACT_CHARS = 300


def split_proposal(reply: str) -> tuple[str, str | None]:
    """The reply without its [[REMEMBER: ...]] marker, and the proposed fact if there is a usable one."""
    found = _MARKER.findall(reply)
    visible = _UNCLOSED_MARKER.sub("", _MARKER.sub("", reply)).strip()
    fact = " ".join(found[0].split()) if found else ""
    return visible, (fact[:MAX_FACT_CHARS] or None)


_DAY_OFFSET = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}


def _today_block(today: date) -> str:
    return f"TODAY\n- {today.strftime('%A')} {today.isoformat()}. Use this date for \"today\", \"tomorrow\" and \"this week\"; never ask the runner what day it is."


def _workout_date(plan: dict, w: dict) -> date | None:
    start = plan.get("start_date")
    if not isinstance(start, date):
        return None
    return start + timedelta(days=(w["week_number"] - 1) * 7 + _DAY_OFFSET.get(w["day_of_week"], 0))


def _week_limits(goal: dict, plan: dict, weekly_volumes: dict[int, float]) -> dict[int, tuple[float, float]]:
    """Each week's Weekly volume and Long run limit, on the same basis `check_plan_edit` uses."""
    totals: dict[int, float] = {}
    for w in plan["workouts"]:
        km = float(w["distance_km"] or 0)
        if w["workout_type"].strip().lower() != "rest" and km > 0:
            totals[w["week_number"]] = totals.get(w["week_number"], 0.0) + km
    pace = long_run_pace_sec_per_km(goal.get("vdot"))
    volumes, stored_limits = week_anchors(plan.get("weeks") or [], weekly_volumes)
    out = {}
    for week in {w["week_number"] for w in plan["workouts"]}:
        volume = volumes.get(week, round(totals.get(week, 0.0), 2))
        limit = stored_limits.get(week)
        out[week] = (volume, long_run_limit_km(volume, pace, goal["distance"]) if limit is None else limit)
    return out


# The intensity of a run without segments, by workout type.
_TYPE_INTENSITY = {
    "easy": "E", "long": "E", "recovery": "E", "shakeout": "E",
    "marathon_pace": "M", "marathon": "M",
    "tempo": "T", "threshold": "T",
    "interval": "I", "intervals": "I",
    "repetition": "R", "repetitions": "R", "reps": "R",
}


def _intensity_paces(vdot: float | None) -> dict[str, str]:
    """{"E": "5:55-6:38/km", "M": ...} for the Goal's VDOT, empty without one."""
    if not vdot:
        return {}
    p = training_paces(float(vdot))
    return {
        "E": f"{format_pace(p['easy_fast'])}-{format_pace(p['easy_slow'])}/km",
        **{intensity: f"{format_pace(p[key])}/km" for intensity, key in INTENSITY_PACE_KEYS.items()},
    }


def workout_pace_targets(workout_type: str, segments: list[dict] | None, vdot: float | None) -> list[dict]:
    """The target pace of each intensity a run uses, in running order, as [{intensity, pace}] with the pace
    as "5:00/km" (E is a range). From the segments, or from the type when the run has none; empty for a rest
    day or without a VDOT. The app's own figures, the same the Plan chat is given."""
    paces = _intensity_paces(vdot)
    if segments:
        used = [s["intensity"] for s in segments if "intensity" in s]
    else:
        used = [_TYPE_INTENSITY.get(workout_type.strip().lower())]
    seen: list[str] = []
    for intensity in used:
        if intensity in paces and intensity not in seen:
            seen.append(intensity)
    return [{"intensity": i, "pace": paces[i]} for i in seen]


def _paces_lines(vdot: float | None, paces: dict[str, str]) -> list[str]:
    if not paces:
        return ["- TRAINING PACES: unavailable (the Goal has no VDOT); give no pace numbers."]
    return [
        f"- TRAINING PACES for the Goal's current VDOT {float(vdot):g}, computed by the app: "
        + "; ".join(f"{intensity} {pace}" for intensity, pace in paces.items()),
        "  E, M, T, I and R are intensities (the letters on segments; 'rest N s' in a segment list is a timed rest between reps, not part of the distance); Z1-Z5 are heart-rate zones, not paces. "
        "A different training pace in a note or pace zone below is out of date: the paces here are the current ones.",
        "  A goal pace or race pace written in a note is deliberate, not out of date: it is the target for the part "
        "of the run the note describes, and the computed pace applies to the rest of the run. When a session shows "
        "both, say which pace is for which part.",
    ]


def _paces_and_extras(w: dict, paces: dict[str, str]) -> str:
    """What follows a workout's distance: its own target pace (only without segments, which carry theirs),
    then its segments and strides. The pace comes before strides so it is not read as the strides pace."""
    segments = w.get("segments")
    intensity = _TYPE_INTENSITY.get(w["workout_type"].strip().lower())
    own = f", target pace {intensity} {paces[intensity]}" if not segments and intensity in paces else ""
    return own + extras_text(segments, w.get("strides"), paces)


def _plan_block(
    goal: dict | None, plan: dict | None, zones: list[dict] | None, weekly_volumes: dict[int, float] | None = None,
) -> str:
    if plan is None or goal is None:
        return "PLAN\n- The runner has no Plan yet."
    lines = [
        "PLAN (current; re-read each turn)",
        f"- Goal: {goal['distance']} in {goal['target_time']}, race date {goal['race_date']}",
        f"- Plan starts {plan['start_date']}, {plan['total_weeks']} weeks. {plan['summary']}",
    ]
    paces = _intensity_paces(goal.get("vdot"))
    lines += _paces_lines(goal.get("vdot"), paces)
    limits = _week_limits(goal, plan, weekly_volumes or {})
    outline = sorted(
        (w for w in plan.get("weeks") or [] if not w["detailed"]), key=lambda w: w["week_number"], reverse=True,
    )

    def outline_until(upto: float) -> None:
        while outline and outline[-1]["week_number"] < upto:
            o = outline.pop()
            lines.append(
                f"Week {o['week_number']} ({o['phase']}): not detailed yet, Weekly volume {o['weekly_volume_km']} km, "
                f"Long run limit about {o['long_run_limit_km']} km"
                if o["long_run_limit_km"] is not None else f"Week {o['week_number']} ({o['phase']}): not detailed yet, "
                f"Weekly volume {o['weekly_volume_km']} km"
            )

    week = None
    for w in plan["workouts"]:
        if w["week_number"] != week:
            week = w["week_number"]
            outline_until(week)
            volume, long_run = limits[week]
            lines.append(f"Week {week} ({w['phase']}): Weekly volume {volume} km, Long run limit about {long_run} km")
            lines.append(f"  Intensity limits per session: {intensity_limits_text(volume)}")
        target = target_zone(w["workout_type"], zones)
        zone = f"pace zone {w['pace_zone']}" if w["pace_zone"] else "no pace zone"
        if target:
            zone += f", HR target {_zone_label(target)}"
        km = float(w["distance_km"]) if w["distance_km"] is not None else 0.0
        note = f" - {w['notes']}" if w.get("notes") else ""
        d = _workout_date(plan, w)
        when = f"{w['day_of_week']} {d.isoformat()}" if d else w["day_of_week"]
        lines.append(
            f"  {when}: {w['workout_type']} {km:.1f} km{_paces_and_extras(w, paces)}, {zone}{note}"
        )
    outline_until(float("inf"))
    return "\n".join(lines)


def _zone_label(target: dict) -> str:
    z = f"Z{target['minZone']}" if target["minZone"] == target["maxZone"] else f"Z{target['minZone']}-Z{target['maxZone']}"
    return f"{z} ({target['min']}-{target['max']} bpm)"


def _plan_workouts_on(plan: dict | None, day: date) -> list[dict]:
    if not plan:
        return []
    return [w for w in plan["workouts"] if w["workout_type"] != "rest" and _workout_date(plan, w) == day]


def _activities_block(activities: list[dict], zones: list[dict] | None, plan: dict | None = None) -> str:
    header = (
        "RECENT ACTIVITIES (newest first; each with its Match and Adherence; re-read each turn)\n"
        "Analyse any run the runner asks about, matched or not: an unmatched run still has its distance, pace and "
        "heart rate, so compare it with the Plan's workout for that date and the heart-rate zones. "
        "Never say you cannot access the tracklog when it is listed here."
    )
    if not activities:
        return f"{header}\n- The runner has no Activities logged yet."
    lines = [header]
    for a in activities:
        km = float(a["distance_km"])
        if a.get("workout_type"):
            if a["planned_distance_km"] is not None:
                match = f"matched to {a['workout_type']} {float(a['planned_distance_km']):.1f} km" + (
                    " (mismatched distance)" if a["mismatch"] else ""
                )
            else:
                match = f"matched to {a['workout_type']}"
            target = target_zone(a["workout_type"], zones)
            goal = f"target {_zone_label(target)}" if target else "target zone unavailable"
            adherence = (
                f"Adherence: pace {a['pace_adherence'] or 'unavailable'}, "
                f"heart rate {a['hr_adherence'] or 'unavailable'}, load {a['load_adherence'] or 'unavailable'}"
            )
        else:
            match, goal, adherence = "unmatched (no stored Match)", None, None
            planned = _plan_workouts_on(plan, a["activity_date"])
            if planned:
                w = planned[0]
                target = target_zone(w["workout_type"], zones)
                km_plan = f" {float(w['distance_km']):.1f} km" if w.get("distance_km") is not None else ""
                goal = f"Plan that day: {w['workout_type']}{km_plan}" + (f", target {_zone_label(target)}" if target else "")
            else:
                goal = "no Planned workout on that date"
            if a.get("avg_hr_bpm") and zone_for_bpm(a["avg_hr_bpm"], zones):
                goal += f"; average heart rate falls in {zone_for_bpm(a['avg_hr_bpm'], zones)}"
        hr = f"average heart rate {round(a['avg_hr_bpm'])} bpm" if a.get("avg_hr_bpm") else "average heart rate unavailable"
        parts = [f"{a['activity_date'].isoformat()}: {km:.1f} km, {match}"]
        if a.get("pace_sec_per_km"):
            parts.append(f"pace {a['pace_sec_per_km'] // 60}:{a['pace_sec_per_km'] % 60:02d}/km")
        parts.append(hr)
        if goal:
            parts.append(goal)
        if adherence:
            parts.append(adherence)
        lines.append("- " + "; ".join(parts))
    return "\n".join(lines)


def structured_runs(activities: list[dict], plan: dict | None, today: date) -> list[tuple[dict, dict]]:
    """The latest runs whose laps are worth reading, each with the structured workout planned that day.

    A workout is structured when it has a non-E segment (or a Quality type and no segments). It answers to
    one run of its date, the fastest, so a warm-up or cool-down saved on its own is left out. Only the
    conversation's date and data decide, so a follow-up turn picks the same runs.
    """
    by_date: dict[date, list[dict]] = {}
    for a in activities:  # newest first
        if a.get("run_id") and (today - a["activity_date"]).days <= LAP_WINDOW_DAYS:
            by_date.setdefault(a["activity_date"], []).append(a)
    picked = []
    for day, runs in by_date.items():
        workout = next((w for w in _plan_workouts_on(plan, day) if _is_structured(w)), None)
        if workout:
            picked.append((min(runs, key=lambda a: a.get("pace_sec_per_km") or float("inf")), workout))
    return picked[:MAX_LAP_RUNS]


def _is_structured(w: dict) -> bool:
    return has_fast_segment(w) if w.get("segments") else is_quality_type(w["workout_type"])


def laps_block(runs: list[tuple[dict, dict, list[Lap] | None]], vdot: float | None) -> str | None:
    """Per-rep data of each run from `structured_runs`; laps None means they could not be read."""
    if not runs:
        return None
    paces = training_paces(float(vdot)) if vdot else None
    blocks = ["LAPS (as the watch recorded them, for the latest structured runs; other runs have no laps listed)"]
    for activity, workout, laps in runs:
        head = f"Run {activity['activity_date'].isoformat()}: {float(activity['distance_km']):.2f} km"
        head += f"; planned that day: {workout['workout_type']}"
        if workout.get("distance_km") is not None:
            head += f" {float(workout['distance_km']):.1f} km"
        if laps is None:
            body = "- Laps unavailable: they could not be read this time."
        elif not laps:
            body = "- No laps recorded for this run."
        else:
            body = laps_text(analyze_laps(laps, workout.get("segments"), paces))
        blocks.append(f"{head}\n{body}")
    return "\n".join(blocks)


TAPER_WINDOW_DAYS = 21  # taper guidance appears this close to the race


def _race_block(goal: dict | None, today: date) -> str | None:
    if goal is None:
        return None
    race = goal["race_date"]
    days = (race - today).days
    if days < 0:
        return f"RACE COUNTDOWN\n- The race on {race.isoformat()} has passed."
    when = "race day is today" if days == 0 else f"{days} days to the race"
    lines = ["RACE COUNTDOWN", f"- {when} ({race.isoformat()})."]
    if days <= TAPER_WINDOW_DAYS:
        lines += [
            "TAPER AND RACE-WEEK GUIDANCE",
            "- The race date is fixed; never move it or suggest postponing. Taper inside it.",
            "- Ground advice in the imported Plan above (its remaining workouts and distances up to the race) "
            "and in the RECENT ACTIVITIES; do not invent sessions or numbers.",
            "- Taper principle: keep intensity and cut volume (a half marathon only in race week, a marathon "
            "over its last weeks), keep the last days easy, no new things in race week.",
            "- If the runner reports fatigue or pain, change the suggestion: cut volume and intensity more, "
            "swap quality for easy or rest, and apply the PAIN AND MEDICAL RULE. Never add work to compensate.",
        ]
    return "\n".join(lines)


def build_messages(
    profile: dict | None,
    goal: dict | None,
    plan: dict | None,
    history: list[dict],
    today: date | None = None,
    facts: list[dict] | None = None,
    declined: list[str] | None = None,
    summary: str | None = None,
    activities: list[dict] | None = None,
    edits: str | None = None,
    weekly_volumes: dict[int, float] | None = None,
    laps: str | None = None,
) -> list[dict]:
    """System prompt + this turn's profile, Plan, Activities, race countdown and Rolling summary + the last messages verbatim."""
    today = today or date.today()
    blocks = [_today_block(today), _profile_block(profile), _facts_block(facts or [])]
    if declined:
        blocks.append(_declined_block(declined))
    zones = profile_zones(profile)
    blocks.append(_plan_block(goal, plan, zones, weekly_volumes))
    blocks.append(_activities_block(activities or [], zones, plan))
    if laps:
        blocks.append(laps)
    race = _race_block(goal, today)
    if race:
        blocks.append(race)
    if edits:
        blocks.append(edits)
    if summary:
        blocks.append(_summary_block(summary))
    context = "\n\n".join(blocks)
    system = f"{SYSTEM_PROMPT}\n{language_instruction()}\n\n{context}"
    # The window can start mid-exchange; providers require the first message to be the runner's.
    start = next((i for i, m in enumerate(history) if m["role"] == "user"), len(history))
    return [{"role": "system", "content": system}] + [
        {"role": m["role"], "content": m["content"]} for m in history[start:]
    ]
