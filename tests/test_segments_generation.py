"""A generated Plan whose segments do not add up to a workout's distance is malformed (#66)."""
from datetime import date, timedelta

import pytest

from app.agent.planner import PlanGenerationError, generate_plan
from app.ai.client import AIResponse, ToolCall
from app.models.goal import GoalRequest
from tests.availability import week_with_days
from tests.conftest import _build_fake_detail_arguments


async def test_a_generated_plan_whose_segments_do_not_add_up_is_malformed():
    arguments = _build_fake_detail_arguments({1: 40.0, 2: 42.0})
    arguments["weeks"][0]["workouts"][0]["segments"] = [{"intensity": "E", "km": 1.0}]

    class Bad:
        async def generate(self, messages, tools=None, response_format=None):
            return AIResponse(content="", tool_calls=[ToolCall(name="detail_plan_weeks", arguments=arguments)])

    goal = GoalRequest(
        distance="half_marathon", target_time="1:55:00", race_date=date.today() + timedelta(weeks=16), vdot=40.0,
        weekly_km=40, longest_run_km=18, weekly_availability=week_with_days(4),
    )
    with pytest.raises(PlanGenerationError, match="add up"):
        await generate_plan(goal, client=Bad())
