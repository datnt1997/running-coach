import uuid
from datetime import date, timedelta

import pytest
from tests.availability import week_with_days


def _valid_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _race_date(weeks: int) -> str:
    return (date.today() + timedelta(weeks=weeks)).isoformat()


def _assert_plan_quality(plan: dict) -> None:
    phases = set(plan["phaseBreakdown"].keys())
    assert {"base", "build", "peak", "taper"}.issubset(phases)
    assert plan["totalWeeks"] == len(plan["weeks"])
    assert date.fromisoformat(plan["startDate"])  # raises if not a valid ISO date
    assert plan["language"] == "vi"

    week_totals = []
    for week in plan["weeks"]:
        total = 0.0
        for workout in week["workouts"]:
            assert workout["day"] is not None
            assert workout["type"] is not None
            assert workout["distanceKm"] is not None
            assert workout["paceZone"] is not None
            total += workout["distanceKm"]
        week_totals.append(total)

    for prev, curr in zip(week_totals, week_totals[1:]):
        if prev > 0:
            assert curr <= prev * 1.10 + 1e-6, (
                f"week distance {curr} exceeds 10% over previous {prev}"
            )


async def _submit_and_fetch_plan(client, payload: dict) -> tuple[str, dict]:
    """POST /goal (202) then GET /goal/{goalId}/plan (200 ready). Returns (goalId, plan)."""
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert _valid_uuid(body["goalId"])
    assert body["status"] == "generating"

    # Background task runs synchronously in test transport — plan is ready immediately
    plan_resp = await client.get(f"/goal/{body['goalId']}/plan")
    assert plan_resp.status_code == 200, plan_resp.text
    plan = plan_resp.json()
    assert plan["status"] == "ready"
    return body["goalId"], plan


# 1. Valid HM → 202 + poll → 200 ready plan
async def test_valid_half_marathon(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": "left knee tendinopathy",
    }
    goal_id, plan = await _submit_and_fetch_plan(client, payload)

    assert _valid_uuid(plan["planId"])
    assert _valid_uuid(plan["goalId"])
    assert isinstance(plan["summary"], str) and plan["summary"]
    assert isinstance(plan["totalWeeks"], int)
    assert isinstance(plan["weeks"], list)
    _assert_plan_quality(plan)


# 2. Valid FM → poll → totalWeeks >= 12
async def test_valid_full_marathon(client):
    payload = {
        "distance": "full_marathon",
        "targetTime": "4:30:00",
        "raceDate": _race_date(20),
        "vdot": 55.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": None,
    }
    _, plan = await _submit_and_fetch_plan(client, payload)
    assert plan["totalWeeks"] >= 12
    _assert_plan_quality(plan)


# 3. HM target 1:38:00 → 422 goal_out_of_scope (no background task queued)
async def test_hm_too_fast_rejected(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:38:00",
        "raceDate": _race_date(16),
        "vdot": 55.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(5),
        "injuryHistory": None,
    }
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"] == "goal_out_of_scope"


# 4. FM target 3:50:00 → 422 goal_out_of_scope
async def test_fm_too_fast_rejected(client):
    payload = {
        "distance": "full_marathon",
        "targetTime": "3:50:00",
        "raceDate": _race_date(20),
        "vdot": 55.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(5),
        "injuryHistory": None,
    }
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"] == "goal_out_of_scope"


# 5. Race date 3 weeks → 422
async def test_race_date_too_soon_rejected(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(3),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": None,
    }
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["error"] == "goal_out_of_scope"


# 6. GET /goal/{unknown}/plan → 404
async def test_get_unknown_goal_plan_404(client):
    resp = await client.get(f"/goal/{uuid.uuid4()}/plan")
    assert resp.status_code == 404, resp.text


# 7. GET /goals lists submitted goals
async def test_list_goals(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": None,
    }
    post = await client.post("/goal", json=payload)
    assert post.status_code == 202
    goal_id = post.json()["goalId"]

    resp = await client.get("/goals")
    assert resp.status_code == 200
    goals = resp.json()["goals"]
    assert any(g["goalId"] == goal_id for g in goals)


# 8. DELETE /goal/{goalId} → 200; subsequent poll → 404
async def test_delete_goal(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": None,
    }
    post = await client.post("/goal", json=payload)
    assert post.status_code == 202
    goal_id = post.json()["goalId"]

    del_resp = await client.delete(f"/goal/{goal_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    plan_resp = await client.get(f"/goal/{goal_id}/plan")
    assert plan_resp.status_code == 404


# 9. AI client called exactly once per POST /goal
async def test_ai_client_called_once(client, fake_ai_client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        "injuryHistory": None,
    }
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 202, resp.text
    assert fake_ai_client.call_count == 1


# VDOT (migration 005)

def _goal_payload(**extra) -> dict:
    return {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "weeklyAvailability": week_with_days(4),
        **extra,
    }


@pytest.mark.asyncio
async def test_goal_with_vdot_is_saved(client):
    goal_id, _ = await _submit_and_fetch_plan(client, _goal_payload(vdot=43.5))
    from app.db.connection import get_pool
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT vdot FROM user_goals WHERE id = %s", (goal_id,))
        assert (await cur.fetchone())[0] == pytest.approx(43.5)


@pytest.mark.asyncio
async def test_goal_without_vdot_rejected(client):
    payload = _goal_payload()
    del payload["vdot"]
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_goal_with_old_fitness_level_field_is_ignored(client):
    resp = await client.post("/goal", json=_goal_payload(fitnessLevel="beginner"))
    assert resp.status_code == 202, resp.text


@pytest.mark.asyncio
async def test_current_load_is_saved(client):
    goal_id, _ = await _submit_and_fetch_plan(client, _goal_payload(weeklyKm=32.5, longestRunKm=14))
    from app.db.connection import get_pool
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT weekly_km, longest_run_km FROM user_goals WHERE id = %s", (goal_id,))
        assert await cur.fetchone() == (pytest.approx(32.5), pytest.approx(14))


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["weeklyKm", "longestRunKm"])
async def test_goal_without_current_load_rejected(client, missing):
    payload = _goal_payload()
    del payload[missing]
    resp = await client.post("/goal", json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("load", [
    {"weeklyKm": 20, "longestRunKm": 25},   # longest run more than the week
    {"weeklyKm": 300, "longestRunKm": 20},  # beyond the weekly limit
    {"weeklyKm": 100, "longestRunKm": 61},  # beyond the longest run limit
    {"weeklyKm": -1, "longestRunKm": 0},
])
async def test_impossible_current_load_rejected(client, load):
    resp = await client.post("/goal", json=_goal_payload(**load))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_out_of_range_vdot_rejected(client):
    resp = await client.post("/goal", json=_goal_payload(vdot=200))
    assert resp.status_code == 422


def test_plan_prompt_gives_vdot_and_no_fitness_level():
    from app.agent.prompt import build_user_prompt
    from app.models.goal import GoalRequest

    goal = GoalRequest(
        distance="half_marathon", target_time="1:55:00", race_date=date(2027, 3, 1),
        vdot=43, weekly_km=40, longest_run_km=18, weekly_availability=week_with_days(4),
    )
    prompt = build_user_prompt(goal, today=date(2026, 11, 8))
    assert "- VDOT (Daniels): 43" in prompt
    assert "- Training paces per km: easy 5:35-6:16, marathon 5:09" in prompt  # Table 5.2, VDOT 43
    assert "fitness level" not in prompt.lower()


def test_plan_prompt_gives_current_load_and_starting_point_rule():
    from app.agent.prompt import SYSTEM_PROMPT, build_user_prompt
    from app.models.goal import GoalRequest

    goal = GoalRequest(
        distance="half_marathon", target_time="1:55:00", race_date=date(2027, 3, 1),
        vdot=43, weekly_km=32.5, longest_run_km=14, weekly_availability=week_with_days(4),
    )
    prompt = build_user_prompt(goal, today=date(2026, 11, 8))
    assert "- Current running: 32.5 km per week, longest recent run 14 km" in prompt
    assert "STARTING POINT" in SYSTEM_PROMPT
    assert "current load is low" in SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_the_lead_time_check_and_the_skeleton_use_the_same_date(client, monkeypatch):
    import app.api.goals as goals
    seen = {}
    real_validate, real_generate = goals.validate_goal, goals.generate_plan

    def validate(goal, today=None):
        seen["validated"] = today
        return real_validate(goal, today=today)

    async def generate(goal, **kw):
        seen["built"] = kw.get("today")
        return await real_generate(goal, **kw)

    monkeypatch.setattr(goals, "validate_goal", validate)
    monkeypatch.setattr(goals, "generate_plan", generate)
    await _submit_and_fetch_plan(client, _goal_payload())
    assert seen["validated"] is not None and seen["validated"] == seen["built"]


async def test_recent_peak_volume_is_stored_and_shapes_the_skeleton(client):
    payload = {
        "distance": "half_marathon",
        "targetTime": "1:55:00",
        "raceDate": _race_date(16),
        "vdot": 40.0,
        "weeklyKm": 40,
        "longestRunKm": 18,
        "recentPeakWeeklyKm": 60,
        "weeklyAvailability": week_with_days(4),
    }
    _, plan = await _submit_and_fetch_plan(client, payload)

    # week 1 is the current distance, then 10% a week because it is still under the recent peak
    assert [w["weeklyVolumeKm"] for w in plan["weeks"][:3]] == [40.0, 44.0, 48.4]
