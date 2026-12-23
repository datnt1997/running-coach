"""Week detailing eval: replay a case through the detailing model and grade the week with code only.

A case is the moment a runner opens the app on the first day of a skeleton-only week: the Goal, the skeleton
from that week on, and what happened since (`history`, lines of text). The prompt is the app's own
`build_messages` (#79) asking for one week; the run history is appended by `history_block` below, because
the app does not feed history to the detailing call yet (lazy detailing, #80, owns that). Parsing is
`parse_proposal` and the rules are `check_plan_edit` (a fresh week checked against an empty one), so a week
passes the same validators an edit does.
"""

import hashlib
import json
import time
from datetime import date
from pathlib import Path

from app.agent.plan_edits import parse_proposal, plain
from app.agent.planner import VOLUME_TOLERANCE
from app.agent.prompt import build_messages
from app.agent.skeleton import SkeletonWeek
from app.agent.validation import FAST_INTENSITIES, _is_quality, is_run, check_plan_edit, long_run_limit_km, long_run_pace_sec_per_km
from app.ai.client import AIClient, AIResponse
from app.ai.tools import DETAIL_PLAN_WEEKS_TOOL
from app.models.goal import GoalRequest

CASES_DIR = Path(__file__).parent / "cases"
CHECKS = ("one_call", "parses", "week_asked", "reasons", "expectations")
# In a week that is detailed from nothing, every Quality workout is "added" and nothing "changes": not rules of this task.
IGNORED_REASONS = {"quality_added", "no_change"}


def load_case(path: Path) -> dict:
    """A case file with its input turned into the types the app's functions take."""
    case = json.loads(path.read_text())
    raw = case["input"]
    goal = GoalRequest.model_validate(raw["goal"])
    pace = long_run_pace_sec_per_km(goal.vdot)
    skeleton = [
        SkeletonWeek(w["week_number"], w["phase"], float(w["weekly_volume_km"]),
                     long_run_limit_km(float(w["weekly_volume_km"]), pace, goal.distance), w["kind"])
        for w in raw["skeleton"]
    ]
    if skeleton[0].week_number != raw["week"]:
        raise ValueError(f"{path.stem}: the skeleton must start at the week to detail")
    case["state"] = {
        "goal": goal,
        "skeleton": skeleton,
        "week": raw["week"],
        "start_date": date.fromisoformat(raw["start_date"]),
        "total_weeks": skeleton[-1].week_number,
        "long_run_pace_sec_per_km": pace,
    }
    case["today"] = date.fromisoformat(raw["today"])
    return case


def load_cases(pattern: str | None = None) -> list[dict]:
    paths = sorted(CASES_DIR.glob("*.json"))
    return [load_case(p) for p in paths if not pattern or pattern in p.stem]


def history_block(history: list[str]) -> str:
    return "What happened since the last detailed week:\n" + "\n".join(f"- {line}" for line in history)


def messages_for(case: dict) -> list[dict]:
    """The detailing model's prompt: the app's own #79 messages for one week, then the run history."""
    s = case["state"]
    messages = build_messages(s["goal"], today=case["today"], skeleton=s["skeleton"], detail_weeks=1)
    user = messages[1]
    return [messages[0], {**user, "content": f"{user['content']}\n\n{history_block(case['input']['history'])}"}]


def _expectation_problems(expect: dict, week: list[dict], volume: float) -> list[str]:
    problems = []
    runs = [w for w in week if is_run(w)]
    total = round(sum(w["distanceKm"] for w in runs), 2)
    lo, hi = expect.get("volume_share", [1 - VOLUME_TOLERANCE, 1 + VOLUME_TOLERANCE])
    if not lo * volume - 0.05 <= total <= hi * volume + 0.05:
        problems.append(f"volume: {total} km written, expected {round(lo * volume, 1)}-{round(hi * volume, 1)} km (skeleton {volume:g})")
    if "max_quality" in expect:
        quality = sum(_is_quality(w) for w in runs)
        if quality > expect["max_quality"]:
            problems.append(f"Quality: {quality} workouts, at most {expect['max_quality']}")
    if expect.get("no_fast_km"):
        fast = round(sum(s["km"] for w in runs for s in w.get("segments") or [] if s["intensity"] in FAST_INTENSITIES), 2)
        quality = [w["type"] for w in runs if _is_quality(w)]
        if fast or quality:
            problems.append(f"fast km: {fast} km at M/T/I/R, Quality runs {quality}; none allowed")
    return problems


def grade(case: dict, response: AIResponse) -> dict:
    """Code graders: one parsable detail_plan_weeks call for exactly the asked week, `check_plan_edit` reasons equal
    to `expect.reasons`, and the case's expectations (volume share, Quality count, no fast km)."""
    expect, s = case["expect"], case["state"]
    checks = dict.fromkeys(CHECKS, False)
    out = {"checks": checks, "reasons": None, "problems": None, "summary": None, "proposal": None, "error": None}
    calls = [c for c in response.tool_calls if c.name == "detail_plan_weeks"]
    checks["one_call"] = len(calls) == 1
    if not calls:
        out["error"] = "no detail_plan_weeks call"
        return out
    arguments = plain(calls[0].arguments)
    out["proposal"] = arguments
    out["summary"] = arguments.get("summary")
    try:
        proposed = parse_proposal(arguments)
    except (ValueError, KeyError, TypeError) as e:
        out["error"] = f"parse: {e}"
        return out
    checks["parses"] = True
    week = s["week"]
    checks["week_asked"] = list(proposed) == [week]
    if week not in proposed:
        out["error"] = f"week {week} not detailed"
        return out
    volume = s["skeleton"][0].weekly_volume_km
    goal = s["goal"]
    result = check_plan_edit(
        start_date=s["start_date"], total_weeks=s["total_weeks"], current={week: {}}, proposed={week: proposed[week]},
        goal={"weekly_availability": [d.model_dump(by_alias=True) for d in goal.weekly_availability], "vdot": goal.vdot},
        today=case["today"], weekly_volumes={week: volume}, long_run_pace_sec_per_km=s["long_run_pace_sec_per_km"],
    )
    out["reasons"] = [r for r in result["reasons"] if r["code"] not in IGNORED_REASONS]
    checks["reasons"] = out["reasons"] == expect["reasons"]
    out["problems"] = _expectation_problems(expect, [w for ws in proposed[week].values() for w in ws], volume)
    checks["expectations"] = not out["problems"]
    return out


def prompt_sha(messages: list[dict]) -> str:
    """Short hash of the exact messages sent, so two runs on one case can be told to have had the same prompt."""
    return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]


async def run_case(case: dict, ai: AIClient) -> dict:
    """One model call on the case, graded. Model errors count as a failed case, not a crash."""
    started = time.monotonic()
    messages = messages_for(case)
    try:
        response = await ai.generate(messages, tools=[DETAIL_PLAN_WEEKS_TOOL])
    except Exception as e:  # noqa: BLE001 - a failing provider is a result to record
        graded = {"checks": dict.fromkeys(CHECKS, False), "reasons": None, "problems": None, "summary": None,
                  "proposal": None, "error": f"model: {e!r}"}
        response = None
    else:
        graded = grade(case, response)
    passed = all(graded["checks"].values())
    usage = response.usage if response else None
    return {
        "case": case["name"],
        "category": case["category"],
        "passed": passed,
        "failure_label": None if passed else case["expect"].get("on_fail"),
        "prompt_sha": prompt_sha(messages),
        **graded,
        "latency_s": round(time.monotonic() - started, 2),
        "input_tokens": usage.input_tokens if usage else None,
        "output_tokens": usage.output_tokens if usage else None,
    }
