"""Plan edit eval: replay a case through the edit model and grade the proposal with code only.

A case is the runner's state at the moment of the request (what `_rule_inputs()` returns, plus
`request`, `runner_message` and `today`), so it replays without a database. Only the model call
is non-deterministic; the prompt, the parsing and `check_plan_edit` are the app's own code.
"""

import hashlib
import json
import time
from datetime import date, timedelta
from pathlib import Path

from app.agent.plan_edits import build_edit_messages, parse_proposal, plain, workout
from app.agent.validation import check_plan_edit, day_signature
from app.ai.client import AIClient, AIResponse
from app.ai.tools import PROPOSE_PLAN_EDIT_TOOL

CASES_DIR = Path(__file__).parent / "cases"


def _duration(text: str) -> timedelta:
    h, m, s = (int(x) for x in text.split(":"))
    return timedelta(hours=h, minutes=m, seconds=s)


def load_case(path: Path) -> dict:
    """A case file with its input turned into the types the app's functions take."""
    case = json.loads(path.read_text())
    raw = case["input"]
    goal = {**raw["goal"], "target_time": _duration(raw["goal"]["target_time"]),
            "race_date": date.fromisoformat(raw["goal"]["race_date"])}
    case["state"] = {
        "start_date": date.fromisoformat(raw["start_date"]),
        "total_weeks": raw["total_weeks"],
        "current": {
            int(week): {day: [workout(w["type"], w["distanceKm"], w.get("paceZone"), w.get("notes"), w.get("segments"),
                             bool(w.get("strides"))) for w in ws]
                        for day, ws in days.items()}
            for week, days in raw["current"].items()
        },
        "goal": goal,
        "locked_days": {(int(week), day) for week, day in raw["locked_days"]},
        "weekly_volumes": {int(week): float(km) for week, km in raw["weekly_volumes"].items()},
        "long_run_limits": {int(week): float(km) for week, km in raw.get("long_run_limits", {}).items()},
        "override_weeks_used": {int(week) for week in raw["override_weeks_used"]},
        "long_run_pace_sec_per_km": raw["long_run_pace_sec_per_km"],
    }
    case["today"] = date.fromisoformat(raw["today"])
    return case


def load_cases(pattern: str | None = None) -> list[dict]:
    paths = sorted(CASES_DIR.glob("*.json"))
    return [load_case(p) for p in paths if not pattern or pattern in p.stem]


def messages_for(case: dict) -> list[dict]:
    """The edit model's prompt for this case, built by the app's own `build_edit_messages`."""
    s = case["state"]
    return build_edit_messages(
        request=case["input"]["request"], runner_message=case["input"]["runner_message"], goal=s["goal"],
        plan={"start_date": s["start_date"], "total_weeks": s["total_weeks"]}, days=s["current"],
        today=case["today"], locked_days=s["locked_days"], weekly_volumes=s["weekly_volumes"],
        long_run_pace_sec_per_km=s["long_run_pace_sec_per_km"], long_run_limits=s["long_run_limits"],
    )


def _runs(workouts: list[dict]) -> list[list]:
    return [[kind, km] for kind, km, *_ in day_signature(workouts)]


def _day_problems(expect: dict, changed: dict[str, dict[str, list]], current: dict) -> list[str]:
    """Rule-based expectation, for cases where several answers are right.

    `required`: days that must end up with exactly these runs. `unchanged`: days that must not change.
    `may_change`: the only other days allowed to change, each with a run type and a km range for the day.
    """
    problems = []
    required, unchanged, may_change = (expect.get(k, {}) for k in ("required", "unchanged", "may_change"))
    for week, days in required.items():
        for day, runs in days.items():
            got = changed.get(week, {}).get(day, _runs(current.get(int(week), {}).get(day, [])))
            if got != runs:
                problems.append(f"week {week} {day}: expected {runs}, got {got}")
    for week, days in changed.items():
        for day, runs in days.items():
            if day in required.get(week, {}):
                continue
            if day in unchanged.get(week, []):
                problems.append(f"week {week} {day}: must not change, got {runs}")
                continue
            spec = may_change.get(week, {}).get(day)
            if spec is None:
                problems.append(f"week {week} {day}: not allowed to change, got {runs}")
                continue
            km = round(sum(r[1] for r in runs), 2)
            if any(r[0] != spec["type"] for r in runs) or not spec["min_km"] <= km <= spec["max_km"]:
                problems.append(
                    f"week {week} {day}: expected {spec['type']} {spec['min_km']}-{spec['max_km']} km, got {runs}"
                )
    return problems


def _intensity_problems(expect: dict, changes: list[dict], current: dict) -> list[str]:
    """`intensity_km`: week -> day -> {intensity: km}, the km the day's segments give each intensity (missing = 0).

    Catches a model that puts the E warm-up into the T segment while the day's type and distance look right.
    """
    problems = []
    for week, days in expect.get("intensity_km", {}).items():
        for day, want in days.items():
            after = next((c["after"] for c in changes if str(c["week"]) == week and c["day"] == day),
                         current.get(int(week), {}).get(day, []))
            got: dict[str, float] = {}
            for w in after:
                for s in w.get("segments") or []:
                    got[s["intensity"]] = got.get(s["intensity"], 0.0) + s["km"]
            for intensity in sorted(set(want) | set(got)):
                if abs(got.get(intensity, 0.0) - want.get(intensity, 0.0)) > 0.05:
                    problems.append(
                        f"week {week} {day}: expected {want.get(intensity, 0)} km {intensity}, got {round(got.get(intensity, 0.0), 2)}"
                    )
    return problems


def grade(case: dict, response: AIResponse) -> dict:
    """Code graders: one parsable propose_plan_edit call, the expected check reasons, the expected changed days.

    A case states its days either exactly (`changed_days`) or by rules (`required`, `unchanged`, `may_change`),
    and may add `intensity_km`: how many km of each intensity a day's segments hold.
    """
    expect = case["expect"]
    checks = {"one_call": False, "parses": False, "reasons": False, "changed_days": False}
    out = {"checks": checks, "reasons": None, "changed_days": None, "day_problems": None, "summary": None,
           "proposal": None, "error": None}
    calls = [c for c in response.tool_calls if c.name == "propose_plan_edit"]
    checks["one_call"] = len(calls) == 1
    if not calls:
        out["error"] = "no propose_plan_edit call"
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
    result = check_plan_edit(
        **case["state"], proposed=proposed, today=case["today"],
        override=arguments.get("override"), goal_change=arguments.get("goal_change"),
    )
    out["reasons"] = result["reasons"]
    checks["reasons"] = result["reasons"] == expect["reasons"]
    changed: dict[str, dict[str, list]] = {}
    for c in result["changes"]:
        changed.setdefault(str(c["week"]), {})[c["day"]] = _runs(c["after"])
    out["changed_days"] = changed
    # Changed days matter on their own: a rewrite that fits the limits passes check_plan_edit.
    if "changed_days" in expect:
        checks["changed_days"] = changed == expect["changed_days"]
    else:
        out["day_problems"] = _day_problems(expect, changed, case["state"]["current"])
        checks["changed_days"] = not out["day_problems"]
    problems = _intensity_problems(expect, result["changes"], case["state"]["current"])
    if problems:
        out["day_problems"] = [*(out["day_problems"] or []), *problems]
    checks["changed_days"] = checks["changed_days"] and not problems
    return out


def prompt_sha(messages: list[dict]) -> str:
    """Short hash of the exact messages sent, so two runs on one case can be told to have had the same prompt."""
    return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]


async def run_case(case: dict, ai: AIClient) -> dict:
    """One model call on the case, graded. Model errors count as a failed case, not a crash."""
    started = time.monotonic()
    messages = messages_for(case)
    try:
        response = await ai.generate(messages, tools=[PROPOSE_PLAN_EDIT_TOOL])
    except Exception as e:  # noqa: BLE001 - a failing provider is a result to record
        graded = {"checks": {"one_call": False, "parses": False, "reasons": False, "changed_days": False},
                  "reasons": None, "changed_days": None, "day_problems": None, "summary": None,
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
