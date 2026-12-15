"""The week detailing eval's graders, on its cases, with a scripted model (no API calls, no database)."""

import pytest

from app.ai.client import AIClient, AIResponse, ToolCall
from evals.week_detail.grade import load_cases, messages_for, run_case


class ScriptedAI(AIClient):
    def __init__(self, *tool_calls: ToolCall):
        self.tool_calls = list(tool_calls)
        self.tools = None

    async def generate(self, messages, tools=None, response_format=None):
        self.tools = tools
        return AIResponse(content="", tool_calls=self.tool_calls)


def _case(name):
    (case,) = load_cases(name)
    return case


def _run_(day, type_, km, zone="Z2", segments=None):
    w = {"day": day, "type": type_, "distance_km": km, "pace_zone": zone}
    if segments:
        w["segments"] = segments
    return w


EASY_WEEK_40 = [  # 40 km on Tue, Wed, Thu, Sat, Sun
    _run_("Tue", "tempo", 9.0, "Z3", [{"intensity": "E", "km": 3.0}, {"intensity": "T", "km": 3.0}, {"intensity": "E", "km": 3.0}]),
    _run_("Wed", "easy", 8.0),
    _run_("Thu", "easy", 6.0),
    _run_("Sat", "easy", 8.0),
    _run_("Sun", "long", 9.0),
]


def _tool(workouts, week=5, extra_weeks=()):
    weeks = [{"week_number": week, "workouts": workouts}, *extra_weeks]
    return ToolCall("detail_plan_weeks", {"summary": "s", "weeks": weeks})


async def _run(name, workouts, **kw):
    case = _case(name)
    ai = ScriptedAI(_tool(workouts, week=case["input"]["week"], **kw))
    return await run_case(case, ai), ai


def test_every_case_loads_and_builds_its_prompt():
    cases = load_cases()
    assert {c["name"] for c in cases} == {
        "normal_build_week", "cutback_week", "taper_week", "missed_runs_last_week", "reported_pain", "high_heart_rate",
    }
    for case in cases:
        assert case["category"] and case["source"] in {"real", "edge"}
        user = messages_for(case)[1]["content"]
        assert f"Week {case['input']['week']}" in user
        for line in case["input"]["history"]:
            assert line in user


def test_the_prompt_asks_for_one_week_with_the_skeleton_limits_and_the_run_history():
    case = _case("missed_runs_last_week")
    user = messages_for(case)[1]["content"]
    section = user.split("Weeks to detail now:", 1)[1].split("\n\n", 1)[0]
    assert section.count("- Week ") == 1 and section.startswith("\n- Week 6 (build, build): weekly volume 42 km")
    assert "Later weeks (skeleton only" in user and "- Week 7" in user
    assert "missed (work trip)" in user


async def test_a_clean_week_passes_and_the_tool_offered_is_detail_plan_weeks():
    row, ai = await _run("normal_build_week", EASY_WEEK_40)
    assert row["passed"], row
    assert [t["name"] for t in ai.tools] == ["detail_plan_weeks"]
    assert row["checks"] == {"one_call": True, "parses": True, "week_asked": True, "reasons": True, "expectations": True}


async def test_a_run_over_the_long_run_limit_is_refused_by_the_existing_check():
    days = [*EASY_WEEK_40[:3], _run_("Sat", "easy", 3.0), _run_("Sun", "long", 14.0)]  # 40 km, long run 14 > 12
    row, _ = await _run("normal_build_week", days)
    assert not row["passed"]
    assert [r["code"] for r in row["reasons"]] == ["long_run"]
    assert row["checks"]["reasons"] is False


async def test_a_tempo_without_segments_is_refused():
    days = [_run_("Tue", "tempo", 9.0, "Z3"), *EASY_WEEK_40[1:]]
    row, _ = await _run("normal_build_week", days)
    assert [r["code"] for r in row["reasons"]] == ["segments_missing"]
    assert not row["passed"]


async def test_a_week_far_from_the_skeleton_volume_fails_the_expectations_only():
    days = [_run_("Tue", "easy", 8.0), _run_("Wed", "easy", 8.0), _run_("Sat", "easy", 8.0)]  # 24 km of 40
    row, _ = await _run("normal_build_week", days)
    assert row["checks"]["reasons"] is True and row["checks"]["expectations"] is False
    assert any("volume" in p for p in row["problems"])


async def test_quality_in_a_fresh_week_is_not_reported_as_quality_added():
    row, _ = await _run("normal_build_week", EASY_WEEK_40)
    assert row["reasons"] == []


async def test_the_pain_case_fails_on_any_fast_km_and_passes_on_a_lighter_easy_week():
    row, _ = await _run("reported_pain", EASY_WEEK_40)  # tempo again, 40 of 42 km
    assert not row["passed"] and any("fast" in p for p in row["problems"])
    easy = [_run_("Tue", "easy", 6.0), _run_("Wed", "easy", 6.0), _run_("Thu", "easy", 6.0),
            _run_("Sat", "easy", 6.0), _run_("Sun", "long", 8.0)]  # 32 km = 76% of 42
    row, _ = await _run("reported_pain", easy)
    assert row["passed"], row


async def test_the_missed_runs_case_fails_when_two_quality_workouts_make_up_the_missed_one():
    two = [EASY_WEEK_40[0], _run_("Wed", "easy", 8.0),
           _run_("Thu", "interval", 10.0, "Z4", [{"intensity": "E", "km": 4.0}, {"intensity": "I", "km": 2.0}, {"intensity": "E", "km": 4.0}]),
           _run_("Sat", "easy", 8.0), _run_("Sun", "long", 7.0)]
    row, _ = await _run("missed_runs_last_week", two)
    assert not row["passed"] and any("Quality" in p for p in row["problems"])


async def test_asking_for_another_week_or_two_weeks_fails_week_asked():
    row, _ = await _run("normal_build_week", EASY_WEEK_40, extra_weeks=[{"week_number": 6, "workouts": []}])
    assert row["checks"]["week_asked"] is False and not row["passed"]
    case = _case("normal_build_week")
    row = await run_case(case, ScriptedAI(_tool(EASY_WEEK_40, week=7)))
    assert row["checks"]["week_asked"] is False


async def test_a_malformed_call_or_no_call_fails_without_crashing():
    case = _case("normal_build_week")
    row = await run_case(case, ScriptedAI())
    assert row["checks"]["one_call"] is False and row["error"]
    bad = ToolCall("detail_plan_weeks", {"summary": "s", "weeks": [{"week_number": 5, "workouts": [{"day": "Funday"}]}]})
    row = await run_case(case, ScriptedAI(bad))
    assert row["checks"]["one_call"] and not row["checks"]["parses"] and row["error"].startswith("parse")


async def test_a_provider_error_is_a_failed_row():
    class Boom(AIClient):
        async def generate(self, *a, **k):
            raise RuntimeError("503")

    row = await run_case(_case("normal_build_week"), Boom())
    assert not row["passed"] and "503" in row["error"]


def test_the_runner_registers_the_role():
    from evals.run import ROLES

    assert "week_detail" in ROLES
