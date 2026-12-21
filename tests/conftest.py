import asyncio
import itertools
import json
import os
import re

# Provide test defaults for Strava env vars BEFORE any app module is imported,
# so validate_config() does not reject them during lifespan startup.
os.environ.setdefault("STRAVA_CLIENT_ID", "test_client_id")
os.environ.setdefault("STRAVA_CLIENT_SECRET", "test_client_secret")
os.environ.setdefault("STRAVA_WEBHOOK_VERIFY_TOKEN", "test_verify_token")
os.environ.setdefault("STRAVA_REDIRECT_URI", "http://localhost:8000/strava/callback")
os.environ.setdefault("SESSION_SECRET", "test-session-secret-not-for-production")
os.environ["COOKIE_SECURE"] = "false"  # TestClient talks plain http, so a Secure cookie would not come back
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-google-client-id")
os.environ["ALLOWED_EMAILS"] = "runner@example.com, Friend@Example.com"
# Never the real key from .env: a test must not reach Garmin.
os.environ["GARMIN_PERSONAL_API_KEY"] = ""
os.environ["GARMIN_OWNER_EMAIL"] = ""

# Tests DROP all tables, so they must never see the dev DATABASE_URL from .env.
# Point the app at TEST_DATABASE_URL (which must name a *_test database), or at
# an empty value so DB tests skip. load_dotenv() does not override existing vars.
from dotenv import load_dotenv

load_dotenv()  # so TEST_DATABASE_URL can live in .env
_TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
if _TEST_DATABASE_URL:
    _db_name = _TEST_DATABASE_URL.rsplit("/", 1)[-1].split("?")[0]
    if not _db_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing to run tests: TEST_DATABASE_URL database '{_db_name}' "
            "must end with '_test' (tests drop all tables)."
        )
os.environ["DATABASE_URL"] = _TEST_DATABASE_URL

import pathlib
import subprocess
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.agent.plan_chat import SUMMARY_SYSTEM_PROMPT
from app.ai.client import AIResponse, TokenUsage, ToolCall
from app.ai.factory import get_ai_client_dep, get_plan_edit_ai_client_dep
from app.auth import GoogleIdentity, InvalidGoogleToken, get_google_verifier
from app.config import DATABASE_URL
from app.db import connection as db_connection
from app.main import app
from app.models.lap import Lap
from app.strava.models import ActivityDetail, AthleteProfile, RecentActivity, TokenSet

MIGRATE_SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "migrate.sh"

# Every migration file (the runner applies them; some tests apply a prefix by hand).
MIGRATIONS = sorted(
    (pathlib.Path(__file__).resolve().parent.parent / "app" / "db" / "migrations").glob("*.sql")
)

_FOUR_DAY_AVAILABILITY = [
    {"day": d, "slots": 1 if d in ("Mon", "Wed", "Fri", "Sat") else 0,
     "maxKm": None, "qualityAllowed": True}
    for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
]

_ALL_TABLES = (
    "garmin_activities, garmin_syncs, plan_rebases, plan_weeks, plan_edits, chat_summaries, profile_facts, chat_messages, weekly_summaries, activity_analyses, run_laps, runs, strava_connections, "
    "workout_sessions, training_plans, user_goals, runner_profiles, runners, schema_migrations"
)


# ---------------------------------------------------------------------------
# Fake AI clients
# ---------------------------------------------------------------------------

def _build_fake_detail_arguments(volumes: dict[int, float]) -> dict:
    """A detail_plan_weeks tool call: one week per entry of `volumes` (week number -> km), its runs adding up
    to that volume."""
    weeks = []
    for number, volume in volumes.items():
        easy = round(volume * 0.25, 2)
        tempo = number > 1
        long_km = round(volume * 0.2, 2)  # under every week's Long run limit; the week totals 95% of its volume
        workouts = [
            {"day": "Mon", "type": "easy", "distance_km": easy, "pace_zone": "Z2", "notes": "Conversational pace",
             "segments": [{"intensity": "E", "km": easy}]},
            {"day": "Tue", "type": "tempo" if tempo else "easy", "distance_km": easy, "pace_zone": "Z3" if tempo else "Z2",
             "notes": "Quality session",
             "segments": ([{"intensity": "E", "km": 1.0}, {"intensity": "T", "km": round(easy - 2, 2)}, {"intensity": "E", "km": 1.0}]
                          if tempo else [{"intensity": "E", "km": easy}])},
            {"day": "Wed", "type": "easy", "distance_km": easy, "pace_zone": "Z2", "notes": "Recovery run",
             "segments": [{"intensity": "E", "km": easy}], "strides": True},
            {"day": "Thu", "type": "long", "distance_km": long_km, "pace_zone": "Z2", "notes": "Long run",
             "segments": [{"intensity": "E", "km": long_km}]},
        ]
        weeks.append({"week_number": number, "workouts": workouts})
    return {"summary": "Hybrid plan: skeleton for the whole arc, first two weeks detailed.", "weeks": weeks}


def _detail_volumes(prompt: str) -> dict[int, float]:
    """The weeks the detailing prompt asks for, read from its 'Weeks to detail now' section."""
    section = prompt.split("Weeks to detail now:", 1)[1].split("\n\n", 1)[0]
    return {int(n): float(v) for n, v in re.findall(r"- Week (\d+) .*?weekly volume ([\d.]+) km", section)}


class FakeAIClient:
    """Answers the detailing call with weeks that match the skeleton volumes in the prompt.
    `tamper(arguments)` may change the tool arguments to script a bad answer."""

    def __init__(self, tamper=None):
        self.call_count = 0
        self.last_messages = None
        self.last_tools = None
        self._tamper = tamper

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        self.call_count += 1
        self.last_messages = messages
        self.last_tools = tools
        arguments = _build_fake_detail_arguments(_detail_volumes(messages[1]["content"]))
        if self._tamper:
            self._tamper(arguments)
        return AIResponse(
            content="",
            tool_calls=[ToolCall(name="detail_plan_weeks", arguments=arguments)],
            usage=TokenUsage(input_tokens=100, output_tokens=200),
        )


class FakeFitnessChatAIClient:
    """Returns a plain follow-up question by default, or a signals JSON block.

    `signals` overrides or (with None values dropped via `drop`) removes keys.
    """

    def __init__(self, classify: bool = False, signals: dict | None = None, drop: tuple = ()):
        self.classify = classify
        self.signals = {
            "race_distance": "10k", "race_time": "52:00",
            "weekly_km": 40, "longest_run_km": 18, **(signals or {}),
        }
        for key in drop:
            self.signals.pop(key, None)
        self.calls: list[list[dict]] = []

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        self.calls.append(messages)
        if self.classify:
            content = (
                "Based on everything you've shared, you're in great shape for this plan!\n\n"
                "```json\n" + json.dumps(self.signals) + "\n```"
            )
        else:
            content = "What's your most recent race time, and what distance was it?"
        return AIResponse(content=content, usage=TokenUsage(input_tokens=50, output_tokens=30))


class FakePlanChatAIClient:
    """Records every prompt it receives; replies "reply N". `fail` makes calls raise."""

    def __init__(self):
        self.calls: list[list[dict]] = []
        self.fail = False
        self.fail_summary = False
        self.delay = 0.0
        self.scripted: list[str] = []  # replies to give next, before "reply N"

    @staticmethod
    def is_summary_call(messages) -> bool:
        return messages[0]["content"] == SUMMARY_SYSTEM_PROMPT

    @property
    def chat_calls(self) -> list[list[dict]]:
        return [c for c in self.calls if not self.is_summary_call(c)]

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        self.calls.append(messages)
        if self.is_summary_call(messages):
            # A deterministic stand-in for a model: keeps the start of what it was given
            # (the previous summary comes first), capped like a real summary would be.
            if self.fail_summary:
                raise RuntimeError("summary unavailable")
            return AIResponse(content="SUMMARY: " + messages[1]["content"][:1500])
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("model unavailable")
        if self.scripted:
            return AIResponse(content=self.scripted.pop(0))
        return AIResponse(content=f"reply {len(self.chat_calls)}")


class FakePlanEditAIClient:
    """The plan-edit model: answers with a scripted propose_plan_edit call, or none."""

    def __init__(self):
        self.calls: list[tuple[list[dict], list[dict] | None]] = []
        self.proposal: dict | None = None  # arguments of the next propose_plan_edit call

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        self.calls.append((messages, tools))
        if self.proposal is None:
            return AIResponse(content="I cannot propose that.")
        return AIResponse(content="", tool_calls=[ToolCall(name="propose_plan_edit", arguments=self.proposal)])


class FakeAnalysisAIClient:
    """Handles both plan generation and activity analysis tool calls."""

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        if tools:
            tool_names = [t["name"] for t in tools]
            if "analyze_activity" in tool_names:
                return AIResponse(
                    content="",
                    tool_calls=[
                        ToolCall(
                            name="analyze_activity",
                            arguments={
                                "pace_adherence": "on_target",
                                "hr_adherence": "on_target",
                                "load_adherence": "on_target",
                                "rationale": "Good effort within prescribed zones.",
                            },
                        )
                    ],
                )
            if "detail_plan_weeks" in tool_names:
                return await FakeAIClient().generate(messages, tools=tools)
        # Weekly summary (no tools)
        return AIResponse(content="Good week overall — pace and HR adherence were solid.")


# ---------------------------------------------------------------------------
# Fake Strava client
# ---------------------------------------------------------------------------

class FakeStravaClient:
    def __init__(self, laps: dict[int, list[Lap]] | None = None, workout_types: dict[int, int] | None = None):
        self.laps = laps or {}
        self.workout_types = workout_types or {}
        self.lap_calls: list[int] = []

    async def get_activity_laps(self, activity_id: int, access_token: str) -> list[Lap]:
        self.lap_calls.append(activity_id)
        return self.laps.get(activity_id, [])

    async def exchange_code(self, code: str) -> TokenSet:
        return TokenSet(
            access_token="fake_access",
            refresh_token="fake_refresh",
            expires_at=9999999999,
            athlete_id=12345,
        )

    async def refresh_token(self, refresh_token_value: str) -> TokenSet:
        return TokenSet(
            access_token="fake_access_new",
            refresh_token="fake_refresh_new",
            expires_at=9999999999,
        )

    async def get_athlete(self, access_token: str) -> AthleteProfile:
        return AthleteProfile(name="An Nguyen", profile_url="https://example.com/a.jpg")

    async def list_activities(self, access_token: str, limit: int = 10) -> list[RecentActivity]:
        runs = [
            RecentActivity(id=777, name="Morning Run", start_date_local="2026-11-20T06:00:00Z",
                           distance=10000.0, moving_time=3000, average_heartrate=150.0, type="Run"),
            RecentActivity(id=778, name="Lunch Ride", start_date_local="2026-11-19T12:00:00Z",
                           distance=20000.0, moving_time=3600, average_heartrate=None, type="Ride"),
            RecentActivity(id=779, name="Easy jog", start_date_local="2026-11-18T06:00:00Z",
                           distance=5000.0, moving_time=1800, average_heartrate=None, type="Run"),
        ]
        return [r.model_copy(update={"workout_type": self.workout_types.get(r.id)}) for r in runs][:limit]

    async def get_activity(self, activity_id: int, access_token: str) -> ActivityDetail:
        today = date.today()
        return ActivityDetail(
            id=activity_id,
            start_date_local=today.isoformat() + "T07:30:00Z",
            distance=8200.0,
            moving_time=2460,
            average_heartrate=145.0,
            type="Run",
        )


# ---------------------------------------------------------------------------
# Fake Google token verifier
# ---------------------------------------------------------------------------

ALLOWED_EMAIL = "runner@example.com"


class FakeGoogleVerifier:
    """Accepts tokens shaped "fake:<email>"; anything else is an invalid token."""

    async def verify(self, id_token: str) -> GoogleIdentity:
        if not id_token.startswith("fake:"):
            raise InvalidGoogleToken("not a valid token")
        return GoogleIdentity(email=id_token[len("fake:"):], email_verified=True)


# ---------------------------------------------------------------------------
# DB fixture
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def db_pool():
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not configured")

    async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
        await conn.execute(f"DROP TABLE IF EXISTS {_ALL_TABLES} CASCADE")
    # The same runner as deploys and the verify skill, so they cannot drift.
    result = subprocess.run(
        [str(MIGRATE_SCRIPT)], env={**os.environ, "DATABASE_URL": DATABASE_URL},
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"scripts/migrate.sh failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
        )

    pool = await db_connection.init_pool()
    try:
        yield pool
    finally:
        await db_connection.close_pool()
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            await conn.execute(f"DROP TABLE IF EXISTS {_ALL_TABLES} CASCADE")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def fake_ai_client():
    return FakeAIClient()


@pytest_asyncio.fixture
async def fake_analysis_ai_client():
    return FakeAnalysisAIClient()


@pytest_asyncio.fixture
async def fake_strava_client():
    return FakeStravaClient()


async def sign_in(ac: httpx.AsyncClient, email: str = ALLOWED_EMAIL) -> httpx.Response:
    resp = await ac.post("/auth/google", json={"credential": f"fake:{email}"})
    assert resp.status_code == 200, resp.text
    return resp


@pytest_asyncio.fixture
async def plan_edit_ai():
    return FakePlanEditAIClient()


@pytest_asyncio.fixture
async def anon_client(db_pool, fake_ai_client, plan_edit_ai):
    """A client with no session. Google verification is faked."""
    app.dependency_overrides[get_ai_client_dep] = lambda: fake_ai_client
    app.dependency_overrides[get_plan_edit_ai_client_dep] = lambda: plan_edit_ai
    app.dependency_overrides[get_google_verifier] = lambda: FakeGoogleVerifier()
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(anon_client):
    """A client signed in as the allowlisted fake runner."""
    await sign_in(anon_client)
    return anon_client


@pytest_asyncio.fixture
async def anon_webhook_client(db_pool, fake_analysis_ai_client, fake_strava_client, plan_edit_ai):
    from app.api.strava import get_strava_client
    app.dependency_overrides[get_ai_client_dep] = lambda: fake_analysis_ai_client
    app.dependency_overrides[get_plan_edit_ai_client_dep] = lambda: plan_edit_ai
    app.dependency_overrides[get_strava_client] = lambda: fake_strava_client
    app.dependency_overrides[get_google_verifier] = lambda: FakeGoogleVerifier()
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def webhook_client(anon_webhook_client):
    """Webhook-wiring client that is also signed in, for reading results back."""
    await sign_in(anon_webhook_client)
    return anon_webhook_client


async def store_run(conn, runner_id, day, km, avg_hr=None) -> int:
    """A stored run at 6:00/km on `day`, as an upload leaves it. Returns its id; does not commit."""
    cur = await conn.execute(
        "INSERT INTO runs (runner_id, started_at, day, distance_m, moving_s, average_heartrate)"
        " VALUES (%s, %s::date + %s * interval '1 second', %s, %s, %s, %s) RETURNING id",
        # successive runs of one day start a second apart, so each is its own run
        (runner_id, day, next(_started), day, float(km) * 1000, round(float(km) * 360), avg_hr),
    )
    return (await cur.fetchone())[0]


_started = itertools.count()


async def make_runner(email: str):
    """Insert (or find) the Runner with this email and return their id."""
    from app.db.connection import get_pool
    from app.db.repositories import RunnerRepository
    async with get_pool().connection() as conn:
        return await RunnerRepository(conn).get_or_create(email)


@pytest_asyncio.fixture
async def runner_id(db_pool):
    """The id of the signed-in fake runner (ALLOWED_EMAIL)."""
    return await make_runner(ALLOWED_EMAIL)


@pytest_asyncio.fixture
async def seeded_strava_connection(db_pool, runner_id):
    """Insert a Strava connection that never expires, owned by the fake runner."""
    from app.db.connection import get_pool
    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO strava_connections
                    (strava_athlete_id, access_token, refresh_token, expires_at, runner_id)
                VALUES (12345, 'test_access', 'test_refresh', %s, %s)
                """,
                (datetime(2099, 1, 1, tzinfo=timezone.utc), runner_id),
            )
        await conn.commit()


@pytest_asyncio.fixture
async def seeded_plan(db_pool, runner_id):
    """Insert a training plan with a workout scheduled for today, owned by the fake runner."""
    return await _seed_plan(runner_id)


async def _seed_plan(runner_id):
    from app.db.connection import get_pool
    today = date.today()
    week_start = today - timedelta(days=today.weekday())  # Monday of this week
    day_map = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}
    today_abbrev = day_map[today.weekday()]

    pool = get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO user_goals (distance, target_time, race_date, vdot, weekly_availability, runner_id) "
                "VALUES ('half_marathon', '2:00:00', %s, 40.0, %s, %s) RETURNING id",
                ((today + timedelta(weeks=16)), Jsonb(_FOUR_DAY_AVAILABILITY), runner_id),
            )
            goal_id = (await cur.fetchone())[0]

            await cur.execute(
                "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id, skeleton_vdot) "
                "VALUES (%s, 4, 'Test plan', %s, %s, 40.0) RETURNING id",
                (goal_id, week_start, runner_id),
            )
            plan_id = (await cur.fetchone())[0]

            await cur.execute(
                "INSERT INTO workout_sessions "
                "  (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone) "
                "VALUES (%s, 1, 'base', %s, 'easy', 8.0, 'Z2') RETURNING id",
                (plan_id, today_abbrev),
            )
            workout_id = (await cur.fetchone())[0]
        await conn.commit()

    return {"goal_id": goal_id, "plan_id": plan_id, "workout_id": workout_id, "date": today, "week_start": week_start}
