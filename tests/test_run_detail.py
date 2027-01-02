"""One run's page (#123): GET /runs/{id} with its totals, the day's Planned workout and the Lap table."""
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from app.db.connection import get_pool
from tests.fit_files import fit_file

# 2 km E, then 4 x 800 m I with 400 m jogs, as a plan writes it.
SEGMENTS = [{"intensity": "E", "km": 2}] + [{"intensity": "I", "km": 0.8}, {"intensity": "E", "km": 0.4}] * 4
# Recorded with a lap per part; the reps run at 4:30, 4:35, 4:40 and 4:45 /km after a slow 6:20 /km warm-up.
INTERVAL_LAPS = [(2000, 760, 135)] + [
    lap for seconds in (216, 220, 224, 228) for lap in ((800, seconds, 172), (400, 180, 140))
]
# The same kind of session lapped by the watch every kilometre.
AUTO_LAPS = [(1000, 380, 135), (1000, 300, 160), (1000, 330, 158), (1000, 300, 165), (1000, 340, 150), (600, 230, 140)]


async def upload(client, laps, day: date | None = None):
    start = datetime.combine(day or date.today(), datetime.min.time(), tzinfo=timezone.utc)
    resp = await client.post("/runs/upload", content=fit_file(start, laps))
    assert resp.status_code == 200, resp.text
    (run, *_) = [r for r in (await client.get("/runs")).json()["runs"] if r["date"] == (day or date.today()).isoformat()]
    return run["id"]


async def plan_workout(plan, workout_type="interval", segments=SEGMENTS, distance_km=6.8):
    """Turn today's seeded workout into this one."""
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE workout_sessions SET workout_type = %s, segments = %s, distance_km = %s WHERE id = %s",
            (workout_type, None if segments is None else Jsonb(segments), distance_km, plan["workout_id"]),
        )


async def detail(client, run_id):
    resp = await client.get(f"/runs/{run_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_a_run_shows_its_totals_the_planned_workout_and_the_reps(client, seeded_plan):
    await plan_workout(seeded_plan)
    run_id = await upload(client, INTERVAL_LAPS)
    body = await detail(client, run_id)

    assert (body["date"], body["distanceKm"], body["movingSeconds"]) == (date.today().isoformat(), 6.8, 2368)
    assert body["comment"] is None
    planned = body["planned"]
    assert (planned["type"], planned["distanceKm"]) == ("interval", 6.8)
    assert [p["intensity"] for p in planned["targetPaces"]] == ["I"]

    laps = body["laps"]
    assert (laps["identified"], laps["note"]) == (True, None)
    reps = [r for r in laps["rows"] if r["role"] == "work"]
    assert [(r["rep"], r["paceSecPerKm"], r["intensity"]) for r in reps] == [
        (1, 270, "I"), (2, 275, "I"), (3, 280, "I"), (4, 285, "I")]
    # Daniels Table 5.2, VDOT 40: I pace is 4:42 /km, so the first rep is 12 s/km faster than its target.
    assert [r["offSecPerKm"] for r in reps] == [-12, -7, -2, 3]
    assert [laps["rows"][0][k] for k in ("lap", "role", "offSecPerKm", "avgHr")] == ["1", "warm-up", None, 135]


async def test_a_run_whose_reps_cannot_be_told_apart_shows_the_watchs_laps_with_the_reason(client, seeded_plan):
    await plan_workout(seeded_plan)
    run_id = await upload(client, AUTO_LAPS)
    laps = (await detail(client, run_id))["laps"]

    assert (laps["identified"], laps["note"]) == (False, "unaligned")
    assert [r["paceSecPerKm"] for r in laps["rows"]] == [380, 300, 330, 300, 340, 383]
    assert {(r["role"], r["offSecPerKm"], r["rep"]) for r in laps["rows"]} == {(None, None, None)}


async def test_a_run_before_the_plan_and_a_run_without_a_plan_have_a_page(client, runner_id):
    run_id = await upload(client, [(5000, 1800, 140)], day=date.today() - timedelta(days=400))
    body = await detail(client, run_id)

    assert body["planned"] is None and body["match"] is None
    assert [r["distanceKm"] for r in body["laps"]["rows"]] == [5.0]
    assert body["laps"]["note"] == "one_lap"
    assert body["laps"]["total"]["paceSecPerKm"] == 360


async def _newer_plan(plan, workout_type, distance_km):
    """A later Plan of the same Goal whose Planned workout today is this one."""
    async with get_pool().connection() as conn:
        new = (await (await conn.execute(
            "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id, skeleton_vdot, created_at)"
            " SELECT goal_id, total_weeks, summary, start_date, runner_id, skeleton_vdot, now() + interval '1 minute'"
            " FROM training_plans WHERE id = %s RETURNING id", (plan["plan_id"],),
        )).fetchone())[0]
        await conn.execute(
            "INSERT INTO workout_sessions (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone)"
            " SELECT %s, week_number, phase, day_of_week, %s, %s, pace_zone FROM workout_sessions WHERE id = %s",
            (new, workout_type, distance_km, plan["workout_id"]),
        )


async def _listed(client):
    (run,) = (await client.get("/runs")).json()["runs"]
    return run


async def test_an_unjudged_run_shows_the_match_of_the_planned_workout_under_the_newest_plan(client, seeded_plan):
    run_id = await upload(client, [(8000, 2900, 140)])  # matched to the easy 8 km
    await _newer_plan(seeded_plan, "long", 16)
    body = await detail(client, run_id)

    assert (body["planned"]["type"], body["planned"]["distanceKm"]) == ("long", 16)
    assert (body["match"]["workoutType"], body["match"]["mismatch"]) == ("long", True)
    assert (await _listed(client))["match"] == body["match"]


async def test_a_run_stored_unmatched_shows_the_match_once_the_newest_plan_has_a_workout_that_day(
    client, seeded_plan,
):
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE workout_sessions SET day_of_week = %s WHERE id = %s",
                           ((date.today() + timedelta(days=1)).strftime("%a"), seeded_plan["workout_id"]))
    run_id = await upload(client, [(8000, 2900, 140)])
    assert (await _listed(client))["match"] is None
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE workout_sessions SET day_of_week = %s WHERE id = %s",
                           (date.today().strftime("%a"), seeded_plan["workout_id"]))
    await _newer_plan(seeded_plan, "easy", 8)
    body = await detail(client, run_id)

    assert body["planned"]["type"] == "easy" and body["match"]["workoutType"] == "easy"
    assert (await _listed(client))["match"] == body["match"]


async def test_a_judged_run_keeps_the_workout_it_was_judged_against(client, seeded_plan):
    run_id = await upload(client, [(8000, 2900, 140)])
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE activity_analyses SET pace_adherence = 'on_target' WHERE run_id = %s", (run_id,))
    await _newer_plan(seeded_plan, "long", 16)
    body = await detail(client, run_id)

    assert body["planned"]["type"] == body["match"]["workoutType"] == "easy"
    assert (await _listed(client))["match"] == body["match"]


async def test_a_run_that_is_not_the_runners_is_a_404(client, runner_id):
    assert (await client.get("/runs/999999")).status_code == 404
