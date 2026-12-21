"""Plan chat: per-rep lap data of recent structured runs (#91), through the HTTP API."""
from datetime import date, timedelta

import httpx
import pytest
import pytest_asyncio
from psycopg.types.json import Jsonb

from app.ai.factory import get_chat_ai_client_dep
from app.db.connection import get_pool
from app.main import app
from app.models.lap import Lap
from app.models.run import Run
from tests.conftest import FakePlanChatAIClient
from tests.fake_run_source import FakeRunSource, use_run_source as _use

# 4 x 800 m between a warm-up and a cool-down; the reps run at 4:30, 4:35, 4:40 and 4:45 /km.
SEGMENTS = [{"intensity": "E", "km": 2}] + [{"intensity": "I", "km": 0.8}, {"intensity": "E", "km": 0.4}] * 4
LAPS = [Lap(distance_m=2000, moving_s=760, elapsed_s=760)]
for seconds in (216, 220, 224, 228):
    LAPS += [
        Lap(distance_m=800, moving_s=seconds, elapsed_s=seconds, average_heartrate=172),
        Lap(distance_m=400, moving_s=180, elapsed_s=180),
    ]


def _run(run_id, days, distance_m=6800.0, moving_s=2500):
    """A run `days` ago."""
    return Run(id=run_id, day=date.today() - timedelta(days=days), distance_m=distance_m, moving_s=moving_s,
               average_heartrate=155.0)


@pytest_asyncio.fixture
async def chat_ai(client):
    fake = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: fake
    return fake


async def _plan_workout(plan, workout_type="interval", segments=SEGMENTS):
    """Turn today's seeded workout into this one."""
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE workout_sessions SET workout_type = %s, segments = %s WHERE id = %s",
            (workout_type, None if segments is None else Jsonb(segments), plan["workout_id"]),
        )


async def _plan_sessions(plan, *days_ago):
    """Plan an interval session on each of these past days, starting the Plan three weeks earlier to hold them."""
    start = plan["week_start"] - timedelta(weeks=3)
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE training_plans SET start_date = %s WHERE id = %s", (start, plan["plan_id"]))
        await conn.execute("UPDATE workout_sessions SET week_number = 4 WHERE id = %s", (plan["workout_id"],))
        for days in days_ago:
            day = date.today() - timedelta(days=days)
            await conn.execute(
                "INSERT INTO workout_sessions"
                " (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone, segments)"
                " VALUES (%s, %s, 'base', %s, 'interval', 8.0, 'I', %s)",
                (plan["plan_id"], (day - start).days // 7 + 1, day.strftime("%a"), Jsonb(SEGMENTS)),
            )


async def _turn(client, chat_ai, text="Buổi interval hôm nay thế nào?"):
    resp = await client.post("/plan-chat/messages", json={"message": text})
    assert resp.status_code == 200, resp.text
    return chat_ai.chat_calls[-1][0]["content"]


def _lap_block(system):
    """The LAPS block, or "" when the prompt has none."""
    start = system.find("\n\nLAPS (")
    return "" if start < 0 else system[start + 2:].split("\n\n", 1)[0]


@pytest_asyncio.fixture
async def connected(seeded_strava_connection, seeded_plan):
    return seeded_plan


async def test_a_planned_interval_run_reaches_the_prompt_rep_by_rep(client, chat_ai, connected):
    await _plan_workout(connected)
    source = _use(FakeRunSource([_run(501, 0)], laps={501: LAPS}))

    block = _lap_block(await _turn(client, chat_ai))

    assert source.lap_calls == [501]
    assert f"Run {date.today().isoformat()}: 6.80 km; planned that day: interval 8.0 km" in block
    assert "- rep 1: 0.80 km in 216 s, 4:30/km; I target 4:42/km, 12 s/km faster; HR 172" in block
    assert "I reps: 4, average 4:38/km" in block


async def test_the_system_prompt_says_how_to_comment_on_reps(client, chat_ai):
    system = await _turn(client, chat_ai)
    assert "comment on each rep against its target and on the session as a whole" in system
    assert "judge an interval's pace from the reps" in system
    assert "no laps listed" in system


@pytest.mark.parametrize("workout_type, segments, fetched", [
    ("easy", None, False),
    ("interval", None, True),  # a Quality type without segments
    ("interval", [{"intensity": "E", "km": 8}], False),
    ("long", [{"intensity": "E", "km": 6}, {"intensity": "M", "km": 4}], True),  # any non-E segment
])
async def test_only_structured_runs_have_their_laps_fetched(
    client, chat_ai, connected, workout_type, segments, fetched
):
    await _plan_workout(connected, workout_type, segments)
    source = _use(FakeRunSource([_run(501, 0)], laps={501: LAPS}))
    block = _lap_block(await _turn(client, chat_ai))
    assert source.lap_calls == ([501] if fetched else [])
    assert bool(block) is fetched


async def test_the_laps_of_the_two_newest_structured_runs_are_fetched(client, chat_ai, connected):
    await _plan_sessions(connected, 3, 5, 7)  # nothing structured the day of run 1
    source = _use(FakeRunSource([_run(1, 1), _run(2, 3), _run(3, 5), _run(4, 7)], laps={2: LAPS}))
    block = _lap_block(await _turn(client, chat_ai))
    assert source.lap_calls == [2, 3]
    assert f"Run {date.today() - timedelta(days=5)}: 6.80 km; planned that day: interval 8.0 km\n- No laps recorded" in block


async def test_a_structured_run_older_than_14_days_is_left_alone(client, chat_ai, connected):
    await _plan_sessions(connected, 14, 15)
    source = _use(FakeRunSource([_run(1, 14), _run(2, 15)]))
    await _turn(client, chat_ai)
    assert source.lap_calls == [1]


@pytest.mark.parametrize("failing", ["429", "bad body"])
async def test_a_failed_lap_fetch_keeps_the_turn_and_the_activities(client, chat_ai, connected, failing):
    await _plan_workout(connected)
    await _plan_sessions(connected, 2)

    class OneBadRun(FakeRunSource):
        async def laps(self, run_id):
            if run_id == 501:
                request = httpx.Request("GET", "https://example.com")
                if failing == "429":
                    raise httpx.HTTPStatusError("429", request=request, response=httpx.Response(429, request=request))
                raise KeyError("distance")
            return await super().laps(run_id)

    _use(OneBadRun([_run(501, 0), _run(502, 2)], laps={502: LAPS}))

    system = await _turn(client, chat_ai)

    block = _lap_block(system)
    assert "Laps unavailable: they could not be read" in block
    assert "rep 1" in block  # the other run is still there
    assert system.count("6.8 km") >= 2  # RECENT ACTIVITIES is intact


async def test_a_run_never_analysed_is_covered_and_stays_on_the_next_turn(client, chat_ai, connected):
    await _plan_workout(connected)
    _use(FakeRunSource([_run(501, 0)], laps={501: LAPS}))
    # The faster rep and the average appear only in the lap block.
    first, follow_up = "Rep 1 chạy 4:30/km, trung bình 4:38/km.", "Rep 4 chạy 4:45/km."
    chat_ai.scripted = [first, follow_up]

    block = _lap_block(await _turn(client, chat_ai))
    again = _lap_block(await _turn(client, chat_ai, "còn rep 4?"))

    assert again == block
    assert len(chat_ai.chat_calls) == 2  # no correction call
    stored = (await client.get("/plan-chat/messages")).json()["messages"]
    assert [m["content"] for m in stored if m["role"] == "assistant"] == [first, follow_up]


async def test_a_warm_up_and_cool_down_saved_as_their_own_runs_are_not_taken_for_the_session(
    client, chat_ai, connected,
):
    await _plan_workout(connected)

    source = _use(FakeRunSource([
        _run(1, 0, distance_m=1500.0, moving_s=600),  # cool-down
        _run(2, 0, distance_m=4800.0, moving_s=1400),
        _run(3, 0, distance_m=2000.0, moving_s=760),  # warm-up
    ], laps={2: LAPS}))

    block = _lap_block(await _turn(client, chat_ai))

    assert source.lap_calls == [2]
    assert block.count("planned that day") == 1
