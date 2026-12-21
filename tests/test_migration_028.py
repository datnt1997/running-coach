"""Migration 028 removes Strava: its data goes, and what else the Runner has stays.

Each test builds the schema as it was before 028, seeds it the way Strava left it, then applies 028.
"""
from datetime import date

import pytest
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.ai.factory import get_chat_ai_client_dep
from app.config import DATABASE_URL
from app.main import app
from tests import conftest as c

MIGRATION = next((m for m in c.MIGRATIONS if m.name.startswith("028_")), None)

# Plan weeks start on Monday 2026-11-02, so week n holds the days from 7 * (n - 1) after it.
START = date(2026, 11, 2)


async def _before_028() -> AsyncConnection:
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not configured")
    conn = await AsyncConnection.connect(DATABASE_URL, autocommit=True)
    await conn.execute(f"DROP TABLE IF EXISTS {c._ALL_TABLES} CASCADE")
    for migration in (m for m in c.MIGRATIONS if m.name < "028_"):
        await conn.execute(migration.read_text())
    return conn


async def _migrate(conn: AsyncConnection) -> None:
    await conn.execute(MIGRATION.read_text())


async def _one(conn, sql, *args):
    return (await (await conn.execute(sql, args)).fetchone())[0]


async def _all(conn, sql, *args) -> list[tuple]:
    return await (await conn.execute(sql, args)).fetchall()


async def _runner(conn, email: str) -> dict:
    """A Runner with a Plan."""
    runner = await _one(conn, "INSERT INTO runners (email) VALUES (%s) RETURNING id", email)
    goal = await _one(
        conn,
        "INSERT INTO user_goals (distance, target_time, race_date, vdot, weekly_availability, runner_id)"
        " VALUES ('half_marathon', '2:00:00', '2027-03-01', 40, %s, %s) RETURNING id",
        Jsonb(c._FOUR_DAY_AVAILABILITY), runner,
    )
    plan = await _one(
        conn,
        "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id, skeleton_vdot)"
        " VALUES (%s, 8, 'Kept plan', %s, %s, 40) RETURNING id",
        goal, START, runner,
    )
    await conn.execute(
        "INSERT INTO workout_sessions (plan_id, week_number, phase, day_of_week, workout_type, distance_km)"
        " VALUES (%s, 1, 'base', 'Mon', 'easy', 8)",
        (plan,),
    )
    return {"id": runner, "plan": plan}


async def _connect_strava(conn, runner, athlete: int) -> None:
    await conn.execute(
        "INSERT INTO strava_connections (strava_athlete_id, access_token, refresh_token, expires_at, runner_id)"
        " VALUES (%s, 'a', 'r', '2099-01-01', %s)",
        (athlete, runner["id"]),
    )


async def _strava_analysis(conn, runner, day: date, activity_id: int) -> None:
    await conn.execute(
        "INSERT INTO activity_analyses (strava_activity_id, activity_date, distance_km, runner_id)"
        " VALUES (%s, %s, 8, %s)",
        (activity_id, day, runner["id"]),
    )


async def _fit_analysis(conn, runner, day: date) -> int:
    run = await c.store_run(conn, runner["id"], day, 10)
    await conn.execute(
        "INSERT INTO activity_analyses (run_id, activity_date, distance_km, runner_id) VALUES (%s, %s, 10, %s)",
        (run, day, runner["id"]),
    )
    return run


async def _summary(conn, runner, week: int, text: str) -> None:
    await conn.execute(
        "INSERT INTO weekly_summaries (plan_id, week_number, summary, runner_id) VALUES (%s, %s, %s, %s)",
        (runner["plan"], week, text, runner["id"]),
    )


async def _edit(conn, runner, status: str, text: str):
    return await _one(
        conn,
        "INSERT INTO plan_edits (runner_id, plan_id, request, summary, status, week_totals, inputs)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        runner["id"], runner["plan"], f"{text} request", f"{text} summary", status,
        Jsonb({"1": 30.0}), Jsonb({"request": f"{text} request"}),
    )


async def _message(conn, runner, role: str, content: str, edit=None, fact: str | None = None) -> None:
    await conn.execute(
        "INSERT INTO chat_messages (runner_id, role, content, plan_edit_id, proposed_fact, proposal_status)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (runner["id"], role, content, edit, fact, "pending" if fact else None),
    )


async def _conversation(conn, runner) -> None:
    """A conversation with a pending proposal of each kind, a Rolling summary and a saved fact."""
    pending = await _edit(conn, runner, "pending", "pending")
    await _message(conn, runner, "user", "my knee hurts")
    await _message(conn, runner, "assistant", "you ran 5:12 on Tuesday", edit=pending, fact="runs 5:12")
    await _message(conn, runner, "user", "move the tempo")
    await conn.execute(
        "INSERT INTO chat_summaries (runner_id, content, covered_seq) VALUES (%s, 'ran 5:12 often', 1)",
        (runner["id"],),
    )
    await conn.execute("INSERT INTO profile_facts (runner_id, text) VALUES (%s, 'bad left knee')", (runner["id"],))


async def _chat(conn, runner) -> list[tuple[str, str]]:
    return await _all(conn, "SELECT role, content FROM chat_messages WHERE runner_id = %s ORDER BY seq", runner["id"])


async def _summaries(conn, runner) -> list[str]:
    rows = await _all(
        conn, "SELECT summary FROM weekly_summaries WHERE runner_id = %s ORDER BY week_number", runner["id"]
    )
    return [r[0] for r in rows]


async def test_a_strava_runner_loses_strava_data_and_what_the_coach_said():
    async with await _before_028() as conn:
        me = await _runner(conn, "me@example.com")
        await _connect_strava(conn, me, 1)
        await _strava_analysis(conn, me, date(2026, 11, 3), 701)   # week 1: Strava only
        fit_week2 = await _fit_analysis(conn, me, date(2026, 11, 10))  # week 2: FIT only
        await _strava_analysis(conn, me, date(2026, 11, 22), 702)  # week 3: both (Strava on its last day)
        fit_week3 = await _fit_analysis(conn, me, date(2026, 11, 16))
        for week, text in ((1, "strava week"), (2, "fit week"), (3, "mixed week")):
            await _summary(conn, me, week, text)
        await _conversation(conn, me)

        await _migrate(conn)

        analyses = await _all(conn, "SELECT run_id FROM activity_analyses ORDER BY run_id")
        assert [r[0] for r in analyses] == sorted([fit_week2, fit_week3])
        assert await _summaries(conn, me) == ["fit week"]
        assert await _chat(conn, me) == [("user", "my knee hurts"), ("user", "move the tempo")]
        assert await _one(conn, "SELECT count(*) FROM chat_summaries") == 0
        assert await _all(conn, "SELECT text FROM profile_facts") == [("bad left knee",)]
        assert await _one(conn, "SELECT summary FROM training_plans") == "Kept plan"
        assert await _one(conn, "SELECT count(*) FROM workout_sessions") == 1
        assert await _one(conn, "SELECT count(*) FROM runs") == 2


async def test_applied_edits_keep_their_changes_and_lose_the_coachs_wording():
    async with await _before_028() as conn:
        me = await _runner(conn, "me@example.com")
        await _connect_strava(conn, me, 1)
        applied = await _edit(conn, me, "applied", "applied")
        for status in ("pending", "declined", "rejected"):
            await _edit(conn, me, status, status)

        await _migrate(conn)

        rows = await _all(conn, "SELECT id, status, request, summary, inputs, week_totals FROM plan_edits")
        assert rows == [(applied, "applied", "", "", None, {"1": 30.0})]


@pytest.mark.parametrize("trace", ["connection_only", "analysis_only"])
async def test_a_connection_or_a_strava_analysis_each_mark_a_strava_runner(trace):
    async with await _before_028() as conn:
        me = await _runner(conn, "me@example.com")
        if trace == "connection_only":
            await _connect_strava(conn, me, 1)
        else:  # disconnected since
            await _strava_analysis(conn, me, date(2026, 11, 3), 701)
        await _conversation(conn, me)

        await _migrate(conn)

        assert [role for role, _ in await _chat(conn, me)] == ["user", "user"]
        assert await _one(conn, "SELECT count(*) FROM chat_summaries") == 0


async def test_a_runner_who_never_had_strava_keeps_everything():
    async with await _before_028() as conn:
        me = await _runner(conn, "me@example.com")
        await _connect_strava(conn, me, 1)
        other = await _runner(conn, "other@example.com")
        await _fit_analysis(conn, other, date(2026, 11, 10))
        await _summary(conn, other, 2, "fit week")
        await _summary(conn, other, 5, "no analysis left")
        await _conversation(conn, other)
        await _edit(conn, other, "applied", "applied")
        chat = await _chat(conn, other)

        await _migrate(conn)

        assert await _chat(conn, other) == chat
        assert await _summaries(conn, other) == ["fit week", "no analysis left"]
        assert await _one(conn, "SELECT content FROM chat_summaries") == "ran 5:12 often"
        assert await _all(conn, "SELECT status, request FROM plan_edits ORDER BY seq") == [
            ("pending", "pending request"), ("applied", "applied request"),
        ]
        assert await _one(conn, "SELECT count(*) FROM activity_analyses") == 1


async def test_the_strava_tables_and_columns_are_gone_and_an_analysis_needs_a_stored_run():
    from psycopg import errors

    async with await _before_028() as conn:
        me = await _runner(conn, "me@example.com")

        await _migrate(conn)

        assert await _one(conn, "SELECT to_regclass('strava_connections')") is None
        assert await _all(
            conn, "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'activity_analyses' AND column_name = 'strava_activity_id'"
        ) == []
        with pytest.raises(errors.NotNullViolation):
            await conn.execute(
                "INSERT INTO activity_analyses (activity_date, distance_km, runner_id) VALUES ('2026-11-03', 8, %s)",
                (me["id"],),
            )


async def test_the_chat_still_works_after_the_migration(client):
    """A conversation that ended unanswered, with a pending Plan edit, carries on without the old replies."""
    async with await _before_028() as conn:
        me = await _runner(conn, c.ALLOWED_EMAIL)
        await _connect_strava(conn, me, 1)
        await _conversation(conn, me)
        await _edit(conn, me, "applied", "applied")
        await _migrate(conn)
    chat_ai = c.FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: chat_ai

    assert (await client.get("/plan-chat/messages")).status_code == 200
    assert (await client.post("/plan-chat/retry")).status_code == 200  # the trailing message gets an answer
    resp = await client.post("/plan-chat/messages", json={"message": "and tomorrow?"})
    assert resp.status_code == 200
    assert [m["role"] for m in resp.json()["messages"]] == ["user", "assistant"]

    prompt = "\n".join(m["content"] for m in chat_ai.chat_calls[0])
    assert "my knee hurts" in prompt and "move the tempo" in prompt and "bad left knee" in prompt
    assert "5:12" not in prompt and "pending request" not in prompt
    assert "- applied:" not in prompt  # an edit whose wording is gone has nothing to tell
