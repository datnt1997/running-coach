"""Plan chat: per-rep lap data of recent structured runs (#91), through the HTTP API."""
from datetime import date, timedelta

import httpx
import pytest
import pytest_asyncio
from psycopg.types.json import Jsonb

from app.ai.factory import get_chat_ai_client_dep
from app.api.strava import get_strava_client
from app.db.connection import get_pool
from app.main import app
from app.models.lap import Lap
from app.strava.models import RecentActivity
from tests.conftest import FakePlanChatAIClient, FakeStravaClient

# 4 x 800 m between a warm-up and a cool-down; the reps run at 4:30, 4:35, 4:40 and 4:45 /km.
SEGMENTS = [{"intensity": "E", "km": 2}] + [{"intensity": "I", "km": 0.8}, {"intensity": "E", "km": 0.4}] * 4
LAPS = [Lap(distance_m=2000, moving_s=760, elapsed_s=760)]
for seconds in (216, 220, 224, 228):
    LAPS += [
        Lap(distance_m=800, moving_s=seconds, elapsed_s=seconds, average_heartrate=172),
        Lap(distance_m=400, moving_s=180, elapsed_s=180),
    ]


class Strava(FakeStravaClient):
    """Lists the given runs: (id, days ago), newest first."""

    def __init__(self, runs, **kwargs):
        super().__init__(**kwargs)
        self.runs = runs

    async def list_activities(self, access_token, limit=10):
        return [
            RecentActivity(
                id=activity_id, start_date_local=f"{date.today() - timedelta(days=days)}T06:00:00Z",
                distance=6800.0, moving_time=2500, average_heartrate=155.0, type="Run",
                workout_type=self.workout_types.get(activity_id),
            )
            for activity_id, days in self.runs
        ][:limit]


@pytest_asyncio.fixture
async def chat_ai(client):
    fake = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: fake
    return fake


def _use(strava):
    app.dependency_overrides[get_strava_client] = lambda: strava
    return strava


async def _plan_workout(plan, workout_type="interval", segments=SEGMENTS):
    """Turn today's seeded workout into this one."""
    async with get_pool().connection() as conn:
        await conn.execute(
            "UPDATE workout_sessions SET workout_type = %s, segments = %s WHERE id = %s",
            (workout_type, None if segments is None else Jsonb(segments), plan["workout_id"]),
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
    strava = _use(Strava([(501, 0)], laps={501: LAPS}))

    block = _lap_block(await _turn(client, chat_ai))

    assert strava.lap_calls == [501]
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
    strava = _use(Strava([(501, 0)], laps={501: LAPS}))
    block = _lap_block(await _turn(client, chat_ai))
    assert strava.lap_calls == ([501] if fetched else [])
    assert bool(block) is fetched


async def test_the_two_newest_tagged_workouts_of_the_last_14_days_are_fetched(client, chat_ai, connected):
    # None of these dates has a planned Quality workout; 3 is Strava's "workout" tag.
    strava = _use(Strava(
        [(1, 1), (2, 3), (3, 5), (4, 7)], laps={2: LAPS}, workout_types={2: 3, 3: 3, 4: 3},
    ))
    block = _lap_block(await _turn(client, chat_ai))
    assert strava.lap_calls == [2, 3]
    assert "planned that day" not in block
    assert f"Run {date.today() - timedelta(days=5)}: 6.80 km\n- No laps recorded" in block


async def test_a_tagged_run_older_than_14_days_is_left_alone(client, chat_ai, connected):
    strava = _use(Strava([(1, 14), (2, 15)], workout_types={1: 3, 2: 3}))
    await _turn(client, chat_ai)
    assert strava.lap_calls == [1]


@pytest.mark.parametrize("failing", ["429", "bad body"])
async def test_a_failed_lap_fetch_keeps_the_turn_and_the_activities(client, chat_ai, connected, failing):
    await _plan_workout(connected)
    strava = _use(Strava([(501, 0), (502, 2)], laps={502: LAPS}, workout_types={502: 3}))
    fetch = strava.get_activity_laps

    async def boom(activity_id, access_token):
        if activity_id == 501:
            request = httpx.Request("GET", "https://example.com")
            if failing == "429":
                raise httpx.HTTPStatusError("429", request=request, response=httpx.Response(429, request=request))
            raise KeyError("distance")
        return await fetch(activity_id, access_token)
    strava.get_activity_laps = boom

    system = await _turn(client, chat_ai)

    block = _lap_block(system)
    assert "Laps unavailable: Strava did not return them" in block
    assert "rep 1" in block  # the other run is still there
    assert system.count("6.8 km") >= 2  # RECENT ACTIVITIES is intact


async def test_a_run_the_webhook_never_saw_is_covered_and_stays_on_the_next_turn(client, chat_ai, connected):
    await _plan_workout(connected)
    _use(Strava([(501, 0)], laps={501: LAPS}))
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

    class SplitSession(Strava):
        async def list_activities(self, access_token, limit=10):
            warm_up, main, cool_down = await super().list_activities(access_token, limit)
            return [
                cool_down.model_copy(update={"distance": 1500.0, "moving_time": 600}),
                main.model_copy(update={"distance": 4800.0, "moving_time": 1400}),
                warm_up.model_copy(update={"distance": 2000.0, "moving_time": 760}),
            ]

    strava = _use(SplitSession([(1, 0), (2, 0), (3, 0)], laps={2: LAPS}))

    block = _lap_block(await _turn(client, chat_ai))

    assert strava.lap_calls == [2]
    assert block.count("planned that day") == 1
