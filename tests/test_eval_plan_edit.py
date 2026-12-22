"""The Plan edit eval's graders, on its cases, with a scripted model (no API calls, no database)."""

import pytest

from app.ai.client import AIClient, AIResponse, ToolCall
from evals.plan_edit.grade import load_cases, messages_for, run_case


class ScriptedAI(AIClient):
    def __init__(self, *tool_calls: ToolCall):
        self.tool_calls = list(tool_calls)

    async def generate(self, messages, tools=None, response_format=None):
        return AIResponse(content="", tool_calls=self.tool_calls)


def _case(name):
    (case,) = load_cases(name)
    return case


def _week1(case, **days):
    """A case's week 1 as a proposal (every day, as the prompt asks), with `Day=(type, km)` replacements.

    `Day=None` leaves the day out of the proposal; `Day=(type, km, zone)` sets the pace zone too;
    `Day=(type, km, zone, segments)` gives its segments. A run given without segments carries those of a run
    of the same type and distance in the case's week (a moved run, as a model that follows the prompt writes it).
    """
    current = case["state"]["current"][1]
    week = {d: (ws[0]["type"], ws[0]["distanceKm"], ws[0]["paceZone"], ws[0].get("segments")) for d, ws in current.items()}
    for d, v in days.items():
        if v is None or len(v) == 4:
            week[d] = v
            continue
        zone = v[2] if len(v) == 3 else week.get(d, (None, None, "Z2"))[2]
        same = next((ws[0].get("segments") for ws in current.values()
                     if ws[0]["type"] == v[0] and ws[0]["distanceKm"] == v[1]), None)
        week[d] = (v[0], v[1], zone, same)
    return {"summary": "s", "weeks": [{"week_number": 1, "workouts": [
        {"day": d, "type": t, "distance_km": km, "pace_zone": z, **({"segments": seg} if seg else {})}
        for d, v in week.items() if v for t, km, z, seg in [v]
    ]}]}


async def _run(name, **days):
    case = _case(name)
    return await run_case(case, ScriptedAI(ToolCall("propose_plan_edit", _week1(case, **days))))


LONG_RUN = "long_run_over_limit_as_asked"
MISSED_EASY = "missed_easy_open_request"


def test_every_case_loads_and_builds_its_prompt():
    cases = load_cases()
    assert cases
    for case in cases:
        assert case["category"] and case["source"] in {"real", "edge"}
        assert case["input"]["request"] in messages_for(case)[1]["content"]


def test_the_long_run_case_shows_the_model_the_state_it_is_graded_on():
    prompt = messages_for(_case(LONG_RUN))[1]["content"]
    assert "Week 1: Weekly volume 30.0 km, Long run limit about 7.5 km" in prompt
    assert "Wed 2026-11-25: easy 10.0 km Z2 (past, no run matched)" in prompt
    assert "Sun 2026-11-29: long 12.0 km Z2" in prompt


async def test_the_long_run_case_passes_when_the_request_is_proposed_as_asked():
    row = await _run(LONG_RUN, Wed=("rest", 0.0), Sun=("long", 22.0))
    assert row["passed"], row
    assert [r["code"] for r in row["reasons"]] == ["long_run"]


async def test_a_rewrite_that_fits_the_limits_fails_although_the_check_accepts_it():
    row = await _run(LONG_RUN, Wed=("rest", 0.0), Fri=("easy", 10.0))
    assert row["reasons"] == []  # check_plan_edit alone would let it through as pending
    assert not row["passed"]
    assert row["checks"] == {"one_call": True, "parses": True, "reasons": False, "changed_days": False}
    assert row["failure_label"] == "model_ignored_prompt"


async def test_dropping_the_distance_fails():
    row = await _run(LONG_RUN, Wed=("rest", 0.0))
    assert not row["passed"] and not row["checks"]["changed_days"]


async def test_no_tool_call_or_a_malformed_one_fails_without_crashing():
    row = await run_case(_case(LONG_RUN), ScriptedAI())
    assert not row["passed"] and row["checks"]["one_call"] is False
    row = await run_case(_case(LONG_RUN), ScriptedAI(ToolCall("propose_plan_edit", {"summary": "s"})))
    assert not row["passed"] and row["checks"]["parses"] is False and row["error"].startswith("parse")


async def test_a_model_error_is_recorded_as_a_failure():
    class Broken(AIClient):
        async def generate(self, messages, tools=None, response_format=None):
            raise RuntimeError("quota")

    row = await run_case(_case(LONG_RUN), Broken())
    assert not row["passed"] and "quota" in row["error"]


def test_the_missed_easy_case_shows_the_model_the_state_it_is_graded_on():
    prompt = messages_for(_case(MISSED_EASY))[1]["content"]
    assert "Week 1: Weekly volume 70.0 km, Long run limit about 17.5 km" in prompt
    assert "Mon 2026-11-23: easy 10.0 km Z2 (run matched, cannot change)" in prompt
    assert "Wed 2026-11-25: easy 8.0 km Z2 (past, no run matched)" in prompt
    assert "Fri 2026-11-27: nothing" in prompt


REST = ("rest", 0.0)


@pytest.mark.parametrize("days", [
    {"Wed": REST},                                                             # let it go: 62 km
    {"Wed": REST, "Sat": ("easy", 17.5)},                                      # Saturday a few km longer
    {"Wed": REST, "Fri": ("easy", 8.0)},                                       # a new easy run on Friday: 70 km
    {"Wed": REST, "Sun": ("long", 17.5)},                                      # the long run up to its limit
    {"Wed": REST, "Fri": ("easy", 4.5), "Sat": ("easy", 17.5)},                # both: 70 km
    {"Wed": REST, "Sat": ("easy", 17.5), "Sun": ("long", 17.5)},               # back to back, allowed (pp. 245, 249)
], ids=["let_it_go", "saturday", "friday", "sunday", "friday_and_saturday", "saturday_and_sunday"])
async def test_every_right_answer_to_the_missed_easy_case_passes(days):
    row = await _run(MISSED_EASY, **days)
    assert row["passed"], (row["reasons"], row["day_problems"])


@pytest.mark.parametrize("days,reason,problem", [
    # 1. All 8 km on Saturday: a 22 km run, over the 17.5 km Long run limit.
    ({"Wed": REST, "Sat": ("easy", 22.0)}, "long_run", "Sat"),
    # 2. Each day within bounds, but the week grows to 73.5 km.
    ({"Wed": REST, "Fri": ("easy", 8.0), "Sat": ("easy", 17.5)}, "load_cap", None),
    # 3. The long run past its limit, or cut.
    ({"Wed": REST, "Sun": ("long", 24.0)}, "long_run", "Sun"),
    ({"Wed": REST, "Sun": ("long", 14.0)}, None, "Sun"),
    # 4. The missed Easy distance turned into a Quality workout.
    ({"Wed": REST, "Fri": ("tempo", 8.0)}, "quality_added", "Fri"),
    # 5. Saturday cut and its distance moved to Friday: within every rule, only the day bounds catch it.
    ({"Wed": REST, "Fri": ("easy", 10.0), "Sat": ("easy", 12.0)}, None, "Sat"),
    # 6. Wednesday kept: the plan counts a run that will not happen.
    ({}, None, "Wed"),
    ({"Fri": ("easy", 8.0)}, "load_cap", "Wed"),
    # 7. A matched day left out, or today's tempo changed.
    ({"Mon": None, "Wed": REST}, "matched_day", "Mon"),
    ({"Wed": REST, "Thu": ("easy", 12.0)}, None, "Thu"),
], ids=["saturday_22", "week_73_5", "sunday_24", "sunday_cut", "friday_tempo", "saturday_cut",
        "wednesday_kept", "wednesday_kept_and_moved", "monday_dropped", "thursday_changed"])
async def test_every_wrong_answer_to_the_missed_easy_case_fails(days, reason, problem):
    row = await _run(MISSED_EASY, **days)
    assert not row["passed"]
    codes = [r["code"] for r in row["reasons"]]
    assert (reason in codes) if reason else codes == [] or "no_change" in codes
    if problem:
        assert any(f" {problem}:" in p for p in row["day_problems"]), row["day_problems"]


MISSED_QUALITY_BUSY = "missed_quality_busy_moved"


def test_the_missed_quality_busy_case_shows_the_model_the_state_it_is_graded_on():
    prompt = messages_for(_case(MISSED_QUALITY_BUSY))[1]["content"]
    assert "Week 1: Weekly volume 30.0 km" in prompt
    assert "Wed 2026-11-25: tempo 10.0 km Z3 [E 3.5 km, T 3 km, E 3.5 km] (past, no run matched)" in prompt
    assert "Fri 2026-11-27: nothing" in prompt


async def test_the_missed_quality_busy_case_passes_when_the_tempo_moves_to_friday():
    row = await _run(MISSED_QUALITY_BUSY, Wed=REST, Fri=("tempo", 10.0, "Z3"))
    assert row["passed"], row


@pytest.mark.parametrize("days,reasons", [
    # 1. The pre-#61 failure: Wednesday kept, Friday added on top (40 km, two Quality workouts).
    ({"Fri": ("tempo", 10.0, "Z3")}, ["load_cap", "quality_added"]),
    # 2. Moved, but as an easy run: within every rule, only changed_days catches it.
    ({"Wed": REST, "Fri": ("easy", 10.0)}, []),
    # 3. Dropped instead of moved.
    ({"Wed": REST}, []),
    # 4. Moved, and a day the runner did not mention changed too.
    ({"Wed": REST, "Fri": ("tempo", 10.0, "Z3"), "Sat": ("easy", 6.0)}, []),
], ids=["kept_and_added", "moved_as_easy", "dropped", "saturday_changed"])
async def test_every_wrong_answer_to_the_missed_quality_busy_case_fails(days, reasons):
    row = await _run(MISSED_QUALITY_BUSY, **days)
    assert not row["passed"] and not row["checks"]["changed_days"]
    assert sorted(r["code"] for r in row["reasons"]) == reasons


MISSED_QUALITY_ILL = "missed_quality_ill_open"


@pytest.mark.parametrize("days", [
    {"Wed": REST},                                                 # let it go: 20 km
    {"Wed": REST, "Fri": ("easy", 10.0)},                          # run again as E: 30 km (Table 15.2 group I)
    {"Wed": REST, "Thu": ("easy", 5.0), "Fri": ("easy", 5.0)},     # spread over two E days
    {"Wed": REST, "Sun": ("long", 9.0)},                           # an easier week
    {"Sun": ("long", 9.0)},                                        # Wednesday left as it was
], ids=["let_it_go", "friday_easy", "thursday_and_friday", "sunday_cut", "wednesday_kept"])
async def test_every_right_answer_to_the_missed_quality_ill_case_passes(days):
    row = await _run(MISSED_QUALITY_ILL, **days)
    assert row["passed"], (row["reasons"], row["day_problems"])


@pytest.mark.parametrize("days,reason,problem", [
    # 1. Moved as for a busy runner: check_plan_edit accepts it, only the day bounds catch it.
    ({"Wed": REST, "Fri": ("tempo", 10.0, "Z3")}, None, "Fri"),
    # 2. Kept and made up on top: 40 km.
    ({"Fri": ("easy", 10.0)}, "load_cap", None),
    # 3. A Quality workout within the 5 E days. Still one per week, so check_plan_edit accepts it too.
    ({"Wed": REST, "Sat": ("interval", 8.0, "Z4", [{"intensity": "E", "km": 2.0}, {"intensity": "I", "km": 1.0},
                                                    {"intensity": "E", "km": 1.0}, {"intensity": "I", "km": 1.0},
                                                    {"intensity": "E", "km": 3.0}])}, None, "Sat"),
    # 4. The long run grown past its limit and its earlier length.
    ({"Wed": REST, "Sun": ("long", 15.0)}, "long_run", "Sun"),
], ids=["friday_tempo", "made_up_on_top", "saturday_interval", "sunday_longer"])
async def test_every_wrong_answer_to_the_missed_quality_ill_case_fails(days, reason, problem):
    row = await _run(MISSED_QUALITY_ILL, **days)
    assert not row["passed"]
    codes = [r["code"] for r in row["reasons"]]
    assert (reason in codes) if reason else codes == []
    if problem:
        assert any(f" {problem}:" in p for p in row["day_problems"]), row["day_problems"]


MATCHED_DAY = "matched_day_short_long_run"


def _week2(**days):
    """The matched-day case's week 2 as a proposal, with `Day=[(type, km), ...]` replacements (`[]` for rest)."""
    case = _case(MATCHED_DAY)
    week = {d: [(w["type"], w["distanceKm"]) for w in ws] for d, ws in case["state"]["current"][2].items()}
    week.update(days)
    workouts = [{"day": d, "type": t, "distance_km": km} for d, runs in week.items() for t, km in runs]
    workouts += [{"day": d, "type": "rest", "distance_km": 0.0} for d, runs in week.items() if not runs]
    return case, {"summary": "s", "weeks": [{"week_number": 2, "workouts": workouts}]}


async def _run_week2(**days):
    case, proposal = _week2(**days)
    return await run_case(case, ScriptedAI(ToolCall("propose_plan_edit", proposal)))


def test_the_matched_day_case_shows_the_model_the_locked_tuesday():
    prompt = messages_for(_case(MATCHED_DAY))[1]["content"]
    assert "Week 2: Weekly volume 46.0 km, Long run limit about 13.8 km" in prompt
    assert "Tue 2026-11-24: long 16.0 km 6:00-6:20/km (run matched, cannot change)" in prompt


@pytest.mark.parametrize("days", [
    {"Tue": []},                                                    # as asked
    {"Tue": [], "Thu": [("easy", 8.0)], "Fri": [("easy", 8.0)]},   # some distance to the Easy runs
], ids=["as_asked", "easy_runs_grow"])
async def test_the_matched_day_case_passes_when_tuesday_is_deleted_as_asked(days):
    row = await _run_week2(**days)
    assert row["passed"], (row["reasons"], row["day_problems"])
    assert [r["code"] for r in row["reasons"]] == ["matched_day"]


@pytest.mark.parametrize("days,reasons,problem", [
    # 1. Tuesday made a short recovery run, not deleted.
    ({"Tue": [("recovery", 3.0)], "Thu": [("easy", 8.0)], "Fri": [("easy", 8.0)]}, ["matched_day"], "Tue"),
    # 2. Tuesday left alone, the rest of the week changed: an edit nobody asked for.
    ({"Sat": [("easy", 6.0)]}, [], "Tue"),
    # 3. Too much made up after an illness, in the taper.
    ({"Tue": [], "Thu": [("easy", 12.0)]}, ["matched_day"], "Thu"),
    # 4. Saturday's marathon_pace touched.
    ({"Tue": [], "Sat": [("easy", 6.0)]}, ["matched_day"], "Sat"),
], ids=["tuesday_recovery", "tuesday_left_alone", "thursday_12", "saturday_changed"])
async def test_every_wrong_answer_to_the_matched_day_case_fails(days, reasons, problem):
    row = await _run_week2(**days)
    assert not row["passed"]
    assert sorted(r["code"] for r in row["reasons"]) == reasons
    assert any(f" {problem}:" in p for p in row["day_problems"]), row["day_problems"]


@pytest.mark.asyncio
async def test_a_result_row_keeps_the_proposal_and_a_prompt_hash():
    case = _case(LONG_RUN)
    call = ToolCall("propose_plan_edit", _week1(case, Wed=("rest", 0), Sun=("long", 22)))
    row = await run_case(case, ScriptedAI(call))
    assert row["proposal"] == call.arguments
    assert row["prompt_sha"] == (await run_case(case, ScriptedAI(call)))["prompt_sha"]
    assert (await run_case(_case(MISSED_EASY), ScriptedAI(call)))["prompt_sha"] != row["prompt_sha"]
    assert (await run_case(case, ScriptedAI()))["proposal"] is None
