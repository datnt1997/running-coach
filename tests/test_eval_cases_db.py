"""Real Plan edit eval cases against the app's own reading of the database.

A real case is a snapshot copied by hand from a session. Seed that snapshot into the test database
once, let `_rule_inputs()` read it, and compare: a wrong copy, or a change to what the app reads,
fails here instead of silently showing the model a state the app never would.
"""

import pytest
from psycopg.types.json import Jsonb

from app.api.plan_edits import _rule_inputs
from app.db.connection import get_pool
from app.db.repositories import GoalRepository, PlanRepository
from evals.plan_edit.grade import load_cases

REAL_CASES = [c for c in load_cases() if c["source"] == "real"]


async def _seed(conn, runner_id, case) -> tuple[dict, dict]:
    """The case's state as rows: goal, plan, workouts, a matched run per locked day, applied edits."""
    s, goal = case["state"], case["input"]["goal"]
    cur = await conn.execute(
        "INSERT INTO user_goals (distance, target_time, race_date, vdot, weekly_availability, runner_id)"
        " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (goal["distance"], s["goal"]["target_time"], s["goal"]["race_date"], goal["vdot"],
         Jsonb(goal["weekly_availability"]), runner_id),
    )
    goal_id = (await cur.fetchone())[0]
    cur = await conn.execute(
        "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id)"
        " VALUES (%s, %s, 'eval case', %s, %s) RETURNING id",
        (goal_id, s["total_weeks"], s["start_date"], runner_id),
    )
    plan_id = (await cur.fetchone())[0]
    first_workout = {}
    for week, days in s["current"].items():
        for day, workouts in days.items():
            for w in workouts:
                cur = await conn.execute(
                    "INSERT INTO workout_sessions"
                    " (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone, notes, segments, strides)"
                    " VALUES (%s, %s, 'eval', %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (plan_id, week, day, w["type"], w["distanceKm"], w["paceZone"], w["notes"],
                     Jsonb(w["segments"]) if w["segments"] else None, bool(w["strides"])),
                )
                first_workout.setdefault((week, day), (await cur.fetchone())[0])
    for n, (week, day) in enumerate(sorted(s["locked_days"])):
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, matched_workout_id, activity_date, distance_km, runner_id)"
            " VALUES (%s, %s, %s, 3.0, %s)",
            (9000 + n, first_workout[(week, day)], s["start_date"], runner_id),
        )
    for week, km in s["weekly_volumes"].items():
        override = Jsonb({"week": week}) if week in s["override_weeks_used"] else None
        await conn.execute(
            "INSERT INTO plan_edits (runner_id, plan_id, request, status, week_totals, override, decided_at)"
            " VALUES (%s, %s, 'earlier edit', 'applied', %s, %s, now())",
            (runner_id, plan_id, Jsonb({str(week): km}), override),
        )
    await conn.commit()
    plan = await PlanRepository(conn, runner_id).get_plan(plan_id)
    return plan, await GoalRepository(conn, runner_id).get(goal_id)


@pytest.mark.parametrize("case", REAL_CASES, ids=[c["name"] for c in REAL_CASES])
async def test_a_real_case_is_what_the_app_reads_from_its_rows(db_pool, runner_id, case):
    async with get_pool().connection() as conn:
        plan, goal = await _seed(conn, runner_id, case)
        inputs = await _rule_inputs(conn, runner_id, plan, goal)
    s = case["state"]
    for key in ("start_date", "total_weeks", "current", "locked_days", "weekly_volumes", "override_weeks_used",
                "long_run_pace_sec_per_km"):
        assert inputs[key] == s[key], key
    for key in ("distance", "target_time", "race_date", "vdot", "weekly_availability"):
        assert inputs["goal"][key] == s["goal"][key], key
