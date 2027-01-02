"""Week progress (#95): this week's distance, Quality workouts and Long run, done against the Plan's targets.

The sample week: Weekly volume 55 km, one tempo (5 km at T pace 5:15/km for VDOT 38.5, so the slowest
accepted pace is 5:20/km) and one Long run of 16 km. Runs are synthetic FIT files.
"""
import random
from datetime import datetime, time, timedelta, timezone

import pytest
from psycopg.types.json import Jsonb

from app.db.connection import get_pool
from tests.fit_files import fit_file

VDOT = 38.5  # T pace 315 s/km


def _today():
    return datetime.now(timezone.utc).date()


START = _today() - timedelta(days=3)  # the Plan week runs from three days ago to three days ahead


def segments(*parts):
    return [{"intensity": intensity, "km": km} for intensity, km in parts]


def tempo(km_t=5.0, day="Tue"):
    return (day, "tempo", km_t + 3, segments(("E", 2), ("T", km_t), ("E", 1)))


def long_run(km=16.0, day="Sat", parts=None):
    return (day, "long", km, parts or segments(("E", km)))


async def seed_week(runner_id, *workouts, volume=55.0, start=START, total_weeks=4, detailed=True, vdot=VDOT):
    async with get_pool().connection() as conn:
        goal_id = (await (await conn.execute(
            "INSERT INTO user_goals (distance, target_time, race_date, vdot, weekly_availability, runner_id)"
            " VALUES ('half_marathon', '2:00:00', %s, %s, %s, %s) RETURNING id",
            (start + timedelta(weeks=total_weeks), vdot, Jsonb([]), runner_id),
        )).fetchone())[0]
        plan_id = (await (await conn.execute(
            "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id)"
            " VALUES (%s, %s, 'Test plan', %s, %s) RETURNING id",
            (goal_id, total_weeks, start, runner_id),
        )).fetchone())[0]
        await conn.execute(
            "INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, detailed_at, kind)"
            " VALUES (%s, %s, 1, 'base', %s, %s, 'build')",
            (plan_id, runner_id, volume, datetime.now(timezone.utc) if detailed else None),
        )
        for day, type_, km, parts in workouts:
            await conn.execute(
                "INSERT INTO workout_sessions"
                " (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone, segments)"
                " VALUES (%s, 1, 'base', %s, %s, %s, 'Z2', %s)",
                (plan_id, day, type_, km, None if parts is None else Jsonb(parts)),
            )
        await conn.commit()


def steady(*parts, step=200):
    """Records of a run made of (km, sec per km) parts, one every `step` metres."""
    records, seconds, metres = [(0, 0)], 0.0, 0.0
    for km, pace in parts:
        for _ in range(round(km * 1000 / step)):
            seconds += step * pace / 1000
            metres += step
            records.append((round(seconds), metres))
    return records


def watch(*parts, noise=0.0, seed=1):
    """One record a second of a run made of (km, sec per km) parts. `noise` is the standard deviation of the
    GPS speed error, as a share of the speed; like a watch's, it carries over from one second to the next."""
    rng = random.Random(seed)
    legs = [(0.0, 0.0)]
    for km, pace in parts:
        legs.append((legs[-1][0] + km * pace, legs[-1][1] + km * 1000))
    records, error, true_before, leg = [(0, 0.0)], 0.0, 0.0, 1
    for second in range(1, round(legs[-1][0]) + 1):
        while leg < len(legs) - 1 and second > legs[leg][0]:
            leg += 1
        (t0, d0), (t1, d1) = legs[leg - 1], legs[leg]
        true = d0 + (d1 - d0) * min((second - t0) / (t1 - t0), 1)
        error = 0.7 * error + rng.gauss(0, noise * (1 - 0.7**2) ** 0.5)
        records.append((second, records[-1][1] + max((true - true_before) * (1 + error), 0)))
        true_before = true
    return records


async def upload(client, *parts, day=0, records=None, km=None):
    """Upload a run on the `day`th day of the Plan week."""
    records = steady(*parts) if records is None and parts else records or []
    metres = km * 1000 if km is not None else records[-1][1]
    moving = records[-1][0] if records else round(metres * 0.36)
    start = datetime.combine(START + timedelta(days=day), time(6), tzinfo=timezone.utc)
    data = fit_file(start, [(metres, moving, 150)], utc_offset_hours=0, records=records)
    resp = await client.post("/runs/upload", content=data)
    assert resp.status_code == 200, resp.text


async def progress(client):
    resp = await client.get("/week-progress")
    assert resp.status_code == 200, resp.text
    return resp.json()["progress"]


# ---- distance, and when there is nothing to show ----

async def test_every_run_of_the_week_adds_to_the_distance_uncapped(commenting_client, runner_id):
    await seed_week(runner_id)
    await upload(commenting_client, (30, 360), day=0)
    await upload(commenting_client, (30, 360), day=1)
    await upload(commenting_client, (10, 360), day=-1)  # last week

    body = await progress(commenting_client)

    assert body["weekNumber"] == 1
    assert body["distance"] == {"targetKm": 55.0, "doneKm": 60.0, "met": True}


async def test_the_distance_is_met_from_90_percent(commenting_client, runner_id):
    await seed_week(runner_id)
    await upload(commenting_client, km=49.5)

    body = await progress(commenting_client)

    assert body["distance"] == {"targetKm": 55.0, "doneKm": 49.5, "met": True}
    assert body["met"] is True


async def test_just_under_90_percent_is_not_met(commenting_client, runner_id):
    await seed_week(runner_id)
    await upload(commenting_client, km=49.4)

    body = await progress(commenting_client)

    assert (body["distance"]["met"], body["met"]) == (False, False)


async def test_a_runner_with_no_stored_run_gets_no_zeros(client, runner_id):
    await seed_week(runner_id, tempo(), long_run())

    assert await progress(client) == {
        "weekNumber": 1, "noRunsStored": True, "distance": None, "quality": None, "longRun": None,
        "met": False, "runsWithoutRecords": 0,
    }


async def test_nothing_is_shown_without_a_plan(client):
    assert await progress(client) is None


async def test_nothing_is_shown_before_the_plan_starts(client, runner_id):
    await seed_week(runner_id, start=_today() + timedelta(days=1))

    assert await progress(client) is None


async def test_nothing_is_shown_after_the_plan_ends(client, runner_id):
    await seed_week(runner_id, start=_today() - timedelta(days=28), total_weeks=4)

    assert await progress(client) is None


# ---- Quality workouts and the Long run (the sample cases of #95) ----

def line(body, name):
    return body[name]["done"], body[name]["target"]


async def test_the_long_run_counts_on_any_day(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), long_run(day="Sat"))
    await upload(commenting_client, (16, 360), day=2)

    body = await progress(commenting_client)

    assert body["longRun"] == {"target": 1, "targetKm": 16.0, "done": 1, "met": True}


async def test_tempo_pace_inside_a_longer_run_is_a_quality_workout(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), long_run())
    await upload(commenting_client, (2, 360), (5, 315), (1, 360))

    body = await progress(commenting_client)

    assert body["quality"] == {"target": 1, "done": 1, "met": True, "cannotJudge": False}
    assert body["longRun"]["done"] == 0


async def test_a_steady_easy_run_is_not_a_quality_workout(commenting_client, runner_id):
    await seed_week(runner_id, tempo())
    await upload(commenting_client, (8, 360))

    assert line(await progress(commenting_client), "quality") == (0, 1)


async def test_faster_than_the_target_pace_counts(commenting_client, runner_id):
    await seed_week(runner_id, tempo())
    await upload(commenting_client, (5, 295))

    assert line(await progress(commenting_client), "quality") == (1, 1)


async def test_too_little_distance_at_pace_does_not_count(commenting_client, runner_id):
    await seed_week(runner_id, tempo())
    await upload(commenting_client, (2, 360), (4, 315), (2, 360))

    assert line(await progress(commenting_client), "quality") == (0, 1)


async def test_the_slowest_accepted_pace_is_5_seconds_per_km_over_the_target(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), tempo(day="Thu"))
    await upload(commenting_client, (5, 320), day=0)
    await upload(commenting_client, (5, 322), day=1)

    assert line(await progress(commenting_client), "quality") == (1, 2)


async def test_one_run_satisfies_quality_or_the_long_run_not_both(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), long_run())
    await upload(commenting_client, (6, 360), (5, 315), (5, 360))

    body = await progress(commenting_client)

    assert (line(body, "quality"), line(body, "longRun")) == ((1, 1), (0, 1))


async def test_one_fast_run_completes_one_of_two_quality_workouts(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), tempo(day="Thu"))
    await upload(commenting_client, (12, 310))

    body = await progress(commenting_client)

    assert body["quality"] == {"target": 2, "done": 1, "met": False, "cannotJudge": False}


async def test_quality_takes_the_shortest_run_that_satisfies_it(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), long_run())
    await upload(commenting_client, (11, 360), (5, 315), day=0)
    await upload(commenting_client, (2, 360), (5, 315), day=1)

    body = await progress(commenting_client)

    assert (line(body, "quality"), line(body, "longRun")) == ((1, 1), (1, 1))


async def test_the_harder_quality_workout_is_assigned_first(commenting_client, runner_id):
    # VDOT 38.5: I pace 291 s/km. The short run can do either; the tempo must not take it.
    intervals = ("Thu", "interval", 5, segments(("E", 1), ("I", 3), ("E", 1)))
    await seed_week(runner_id, tempo(), intervals)
    await upload(commenting_client, (5, 290), day=0)
    await upload(commenting_client, (3, 360), (5, 315), day=1)

    assert line(await progress(commenting_client), "quality") == (2, 2)


async def test_interval_repeats_add_up_across_the_jogs(commenting_client, runner_id):
    intervals = ("Thu", "interval", 8, segments(("E", 2), ("I", 1), ("E", 0.5), ("I", 1), ("E", 0.5), ("I", 1), ("E", 2)))
    await seed_week(runner_id, intervals)
    await upload(commenting_client, (2, 360), (1, 290), (0.4, 420), (1, 290), (0.4, 420), (1, 290), (2, 360))

    assert line(await progress(commenting_client), "quality") == (1, 1)


async def test_a_stretch_of_distance_counts_for_one_intensity_only(commenting_client, runner_id):
    mixed = ("Thu", "tempo", 11, segments(("E", 2), ("M", 4), ("T", 3), ("E", 2)))
    await seed_week(runner_id, mixed)
    await upload(commenting_client, (4, 315), (3, 360), day=0)  # 4 km at T pace cannot be both M 4 and T 3

    assert line(await progress(commenting_client), "quality") == (0, 1)

    await upload(commenting_client, (3, 315), (4, 340), day=1)  # M pace 341

    assert line(await progress(commenting_client), "quality") == (1, 1)


async def test_noisy_gps_pace_does_not_hide_a_tempo(commenting_client, runner_id):
    await seed_week(runner_id, tempo())
    records = [(0, 0)]
    for second in range(1, 5 * 315 + 1):  # 5 km at 5:15, each second 8% fast or slow in turn
        step = 1000 / 315 * (1.08 if second % 2 else 0.92)
        records.append((second, records[-1][1] + step))
    await upload(commenting_client, records=records)

    assert line(await progress(commenting_client), "quality") == (1, 1)


async def test_a_run_without_records_counts_for_distance_only(commenting_client, runner_id):
    await seed_week(runner_id, tempo())
    await upload(commenting_client, km=8)

    body = await progress(commenting_client)

    assert body["distance"]["doneKm"] == 8.0
    assert line(body, "quality") == (0, 1)
    assert body["runsWithoutRecords"] == 1


async def test_a_long_run_without_fast_segments_needs_no_records(commenting_client, runner_id):
    await seed_week(runner_id, long_run())
    await upload(commenting_client, km=14.4)  # 90% of 16 km

    body = await progress(commenting_client)

    assert (line(body, "longRun"), body["quality"]) == ((1, 1), None)


async def test_a_long_run_with_fast_segments_needs_the_pace_too(commenting_client, runner_id):
    await seed_week(runner_id, long_run(parts=segments(("E", 12), ("M", 4))))
    await upload(commenting_client, (16, 360), day=0)

    body = await progress(commenting_client)
    assert (line(body, "longRun"), body["quality"]) == ((0, 1), None)  # not a Quality line

    await upload(commenting_client, (12, 360), (4, 341), day=1)

    assert line(await progress(commenting_client), "longRun") == (1, 1)


async def test_a_quality_workout_without_segments_cannot_be_judged(commenting_client, runner_id):
    await seed_week(runner_id, ("Tue", "tempo", 8, None), tempo(day="Thu"))
    await upload(commenting_client, (8, 300))

    body = await progress(commenting_client)

    assert body["quality"] == {"target": 2, "done": 1, "met": False, "cannotJudge": True}


async def test_the_week_is_met_when_every_shown_line_is(commenting_client, runner_id):
    await seed_week(runner_id, tempo(), long_run(), volume=24)
    await upload(commenting_client, (16, 360), day=0)

    assert (await progress(commenting_client))["met"] is False  # the tempo is missing

    await upload(commenting_client, (2, 360), (5, 315), (1, 360), day=1)

    assert (await progress(commenting_client))["met"] is True


async def test_a_skeleton_week_has_only_the_distance_line(commenting_client, runner_id):
    await seed_week(runner_id, detailed=False)
    await upload(commenting_client, km=50)

    body = await progress(commenting_client)

    assert (body["quality"], body["longRun"], body["met"]) == (None, None, True)


# ---- records a second apart: short repeats keep their edges, GPS noise is not held against the Runner ----

# VDOT 45: M 4:57, T 4:38, I 4:16, R 3:57 per km
def repeats(count, metres, pace, jog=420):
    return [(metres / 1000, pace), (metres / 1000, jog)] * (count - 1) + [(metres / 1000, pace)]


def with_warm_up(parts):
    return [(2, 360), *parts, (2, 360)]


def session(kind, intensity, km):
    return ("Thu", kind, km + 4, segments(("E", 2), (intensity, km), ("E", 2)))


@pytest.mark.parametrize("noise", [0.0, 0.03])
@pytest.mark.parametrize("warm_up", [False, True])
@pytest.mark.parametrize("count,metres", [(8, 200), (6, 400)])
async def test_short_repeats_at_r_pace_count(commenting_client, runner_id, count, metres, warm_up, noise):
    await seed_week(runner_id, session("repetition", "R", count * metres / 1000), vdot=45)
    parts = repeats(count, metres, 237)
    await upload(commenting_client, records=watch(*(with_warm_up(parts) if warm_up else parts), noise=noise))

    assert line(await progress(commenting_client), "quality") == (1, 1)


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("intensity,pace", [("T", 278), ("M", 297)])
async def test_a_run_exactly_on_target_with_gps_noise_counts(commenting_client, runner_id, intensity, pace, seed):
    await seed_week(runner_id, session("tempo", intensity, 5), vdot=45)
    await upload(commenting_client, records=watch(*with_warm_up([(5, pace)]), noise=0.05, seed=seed))

    assert line(await progress(commenting_client), "quality") == (1, 1)


@pytest.mark.parametrize("noise", [0.0, 0.08])
@pytest.mark.parametrize("parts", [
    [(8, 360)],
    [(2, 360), (4, 278), (2, 360)],
    [(2, 310), (4, 278), (2, 310)],
    [(4, 278), (4, 360)],
], ids=["steady", "4 km of 5", "4 km of 5 among near-fast running", "4 km of 5 then easy"])
async def test_too_little_at_t_pace_does_not_count_however_it_is_recorded(commenting_client, runner_id, parts, noise):
    await seed_week(runner_id, session("tempo", "T", 5), vdot=45)
    await upload(commenting_client, records=watch(*parts, noise=noise))

    assert line(await progress(commenting_client), "quality") == (0, 1)


async def test_the_faster_intensity_uses_up_all_that_was_run_for_it(commenting_client, runner_id):
    mixed = ("Thu", "interval", 10, segments(("E", 2), ("I", 3), ("T", 3), ("E", 2)))
    await seed_week(runner_id, mixed, vdot=45)
    await upload(commenting_client, records=watch(*with_warm_up([(3, 256), (0.5, 420), (2.5, 278)])), day=0)

    assert line(await progress(commenting_client), "quality") == (0, 1)  # 2.5 km of T 3 is short of 90%

    await upload(commenting_client, records=watch(*with_warm_up([(2.75, 256), (0.5, 420), (2.75, 278)])), day=1)

    assert line(await progress(commenting_client), "quality") == (1, 1)  # each just over 90%


# ---- ownership ----

async def test_another_runner_sees_none_of_it(commenting_client, runner_id):
    from tests.conftest import sign_in

    await seed_week(runner_id)
    await upload(commenting_client, km=10)
    await sign_in(commenting_client, "friend@example.com")

    assert await progress(commenting_client) is None
