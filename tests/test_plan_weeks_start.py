"""Every Plan week runs Monday to Sunday."""
from datetime import date, timedelta

from app.agent.planner import generate_plan
from app.agent.prompt import build_user_prompt
from app.models.goal import GoalRequest
from tests.availability import week_with_days

THURSDAY = date(2026, 11, 12)

GOAL = {
    "distance": "half_marathon",
    "targetTime": "1:50:00",
    "raceDate": (date.today() + timedelta(weeks=12)).isoformat(),
    "weeklyAvailability": week_with_days(4),
    "vdot": 45,
    "weeklyKm": 30,
    "longestRunKm": 12,
}


async def test_a_new_plan_starts_on_the_monday_of_the_week_it_is_made_in(fake_ai_client):
    goal = GoalRequest.model_validate({**GOAL, "raceDate": "2027-01-24"})

    plan = await generate_plan(goal, client=fake_ai_client, today=THURSDAY)

    assert plan.start_date == date(2026, 11, 9)
    assert plan.total_weeks == 11  # the race week stays the last


def test_the_prompt_leaves_the_days_of_week_1_before_today_as_rest():
    goal = GoalRequest.model_validate({**GOAL, "raceDate": "2027-01-24"})

    assert "Mon, Tue, Wed of week 1 have already passed" in build_user_prompt(goal, today=THURSDAY)
    assert "already passed" not in build_user_prompt(goal, today=THURSDAY - timedelta(days=3))
