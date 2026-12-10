"""The segments eval case's graders, with a scripted model (no API calls, no database)."""
import copy

import pytest

from app.ai.client import ToolCall
from evals.plan_edit.grade import messages_for, run_case
from tests.test_eval_plan_edit import ScriptedAI, _case

NAME = "tempo_longer_keeps_warmup_easy"
RIGHT_THU = [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 6.0}, {"intensity": "E", "km": 2.0}]


def _proposal(*, thu=RIGHT_THU, thu_km=10.0, leave_out=False, tue_strides=True):
    """Week 1 of the case as a proposal; `leave_out` drops segments and strides from the days that do not change."""
    case = _case(NAME)
    workouts = []
    for day, ws in case["state"]["current"][1].items():
        (w,) = ws
        item = {"day": day, "type": w["type"], "distance_km": w["distanceKm"], "pace_zone": w["paceZone"]}
        if not leave_out:
            item["segments"] = copy.deepcopy(w["segments"])
            item["strides"] = w["strides"]
        if day == "Thu":
            item.update(distance_km=thu_km, segments=copy.deepcopy(thu))
        if day == "Tue" and not tue_strides:
            item["strides"] = False
        workouts.append(item)
    return {"summary": "s", "weeks": [{"week_number": 1, "workouts": workouts}]}


async def _run(proposal):
    return await run_case(_case(NAME), ScriptedAI(ToolCall("propose_plan_edit", proposal)))


def test_the_case_shows_the_model_the_segments_and_strides_it_is_graded_on():
    prompt = messages_for(_case(NAME))[1]["content"]
    assert "Thu 2026-11-26: tempo 8.0 km Z3 [E 2 km, T 4 km, E 2 km]" in prompt
    assert "Tue 2026-11-24: easy 6.0 km Z2 [E 6 km] + strides (6 x 20 s strides, 50 s recovery)" in prompt


async def test_the_warmup_and_cooldown_stay_easy_and_the_extra_km_is_tempo():
    row = await _run(_proposal())
    assert row["passed"], (row["reasons"], row["day_problems"])


async def test_unchanged_days_may_be_given_without_their_segments_and_strides():
    row = await _run(_proposal(leave_out=True))
    assert row["passed"], (row["reasons"], row["day_problems"])


@pytest.mark.parametrize("thu", [
    [{"intensity": "T", "km": 10.0}],                                                                  # all T
    [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 8.0}],                                    # no cool-down
    [{"intensity": "E", "km": 1.0}, {"intensity": "T", "km": 8.0}, {"intensity": "E", "km": 1.0}],     # warm-up shortened
], ids=["all_tempo", "no_cooldown", "shorter_warmup"])
async def test_a_tempo_segment_that_swallows_the_warmup_or_cooldown_fails(thu):
    row = await _run(_proposal(thu=thu))
    # Python refuses these too now (limit_t: over 10% of the week at T); the day check fails on its own as well.
    assert not row["passed"] and not row["checks"]["changed_days"]
    assert any("Thu" in p and "T" in p for p in row["day_problems"])


async def test_dropping_a_days_strides_fails():
    row = await _run(_proposal(tue_strides=False))
    assert not row["passed"] and any("Tue" in p for p in row["day_problems"])


async def test_segments_that_do_not_add_up_fail_to_parse():
    row = await _run(_proposal(thu=[{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 4.0}]))
    assert not row["passed"] and row["checks"]["parses"] is False and "add up" in row["error"]
