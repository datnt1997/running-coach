"""Plan edits by chat: the coach proposes, Python checks, the Runner confirms, the edit is logged."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
import pytest_asyncio
from psycopg.types.json import Jsonb

from app.timezone import TZ_HEADER, today_in
from app.ai.factory import get_chat_ai_client_dep
from app.api import plan_chat as plan_chat_api
from app.db.connection import get_pool
from app.db.repositories import MatchedDayError, PlanRepository
from app.main import app
from tests.conftest import FakePlanChatAIClient

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Mon, Tue, Thu: one Easy run up to 5 km. Wed: up to 12 km, Quality allowed. Fri: rest.
# Sat: no cap, Quality allowed. Sun: up to 25 km, no Quality.
AVAILABILITY = [
    {"day": "Mon", "slots": 1, "maxKm": 5, "qualityAllowed": False},
    {"day": "Tue", "slots": 1, "maxKm": 5, "qualityAllowed": False},
    {"day": "Wed", "slots": 1, "maxKm": 12, "qualityAllowed": True},
    {"day": "Thu", "slots": 1, "maxKm": 5, "qualityAllowed": False},
    {"day": "Fri", "slots": 0, "maxKm": None, "qualityAllowed": False},
    {"day": "Sat", "slots": 1, "maxKm": None, "qualityAllowed": True},
    {"day": "Sun", "slots": 1, "maxKm": 25, "qualityAllowed": False},
]

# 45 km a week; the Long run limit is 30% of that, 13.5 km.
WEEK = [
    ("Mon", "easy", 5.0), ("Tue", "easy", 5.0), ("Wed", "tempo", 10.0),
    ("Thu", "easy", 5.0), ("Sat", "easy", 8.0), ("Sun", "long", 12.0),
]


def _week(**changes):
    """WEEK as a proposal's workouts, with `Day=(type, km)` replacements (None drops the day)."""
    out = []
    for day, kind, km in WEEK:
        if day in changes:
            if changes[day] is None:
                continue
            kind, km = changes[day]
        out.append({"day": day, "type": kind, "distance_km": km, "pace_zone": "Z2", "notes": ""})
    for day, value in changes.items():
        if value is not None and day not in {d for d, _, _ in WEEK}:
            out.append({"day": day, "type": value[0], "distance_km": value[1], "pace_zone": "Z2", "notes": ""})
    return out


@pytest_asyncio.fixture
async def chat_ai(client):
    fake = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: fake
    return fake


@pytest_asyncio.fixture
async def plan(client, runner_id):
    """A 4-week Plan: week 1 was last week, week 2 is this week, weeks 3 and 4 are ahead."""
    today = today_in(None)
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=1)
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            "INSERT INTO user_goals (distance, target_time, race_date, vdot, weekly_availability, runner_id)"
            " VALUES ('full_marathon', '4:00:00', %s, 40.0, %s, %s) RETURNING id",
            (start + timedelta(weeks=4, days=-1), Jsonb(AVAILABILITY), runner_id),
        )
        goal_id = (await cur.fetchone())[0]
        cur = await conn.execute(
            "INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, runner_id)"
            " VALUES (%s, 4, 'Test plan', %s, %s) RETURNING id",
            (goal_id, start, runner_id),
        )
        plan_id = (await cur.fetchone())[0]
        for week in range(1, 5):
            for day, kind, km in WEEK:
                await conn.execute(
                    "INSERT INTO workout_sessions (plan_id, week_number, phase, day_of_week, workout_type, distance_km, pace_zone)"
                    " VALUES (%s, %s, 'taper', %s, %s, %s, 'Z2')",
                    (plan_id, week, day, kind, km),
                )
        await conn.commit()
    return {"goal_id": goal_id, "plan_id": plan_id, "start": start}


async def _ask_for_edit(client, chat_ai, plan_edit_ai, proposal, text="Đổi lịch giúp mình"):
    chat_ai.scripted.append("Để mình xem.\n[[EDIT: " + text + "]]")
    plan_edit_ai.proposal = proposal
    resp = await client.post("/plan-chat/messages", json={"message": text})
    assert resp.status_code == 200, resp.text
    return resp.json()["messages"][1]


async def _workouts(client, plan, week):
    body = (await client.get(f"/plan/{plan['plan_id']}")).json()
    found = next(w for w in body["weeks"] if w["weekNumber"] == week)
    return [(w["day"], w["type"], w["distanceKm"]) for w in found["workouts"]]


SHORTER_THURSDAY = {"summary": "Thu 5 km to 3 km", "weeks": [{"week_number": 3, "workouts": _week(Thu=("easy", 3.0))}]}


async def test_an_edit_is_shown_as_a_difference_and_not_applied_until_confirmed(client, chat_ai, plan_edit_ai, plan):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)

    edit = reply["planEdit"]
    assert edit["status"] == "pending"
    assert edit["changes"] == [{
        "week": 3, "day": "Thu",
        "before": [{"type": "easy", "distanceKm": 5.0, "paceZone": "Z2", "segments": None, "strides": False}],
        "after": [{"type": "easy", "distanceKm": 3.0, "paceZone": "Z2", "segments": None, "strides": False}],
    }]
    assert "[[EDIT" not in reply["content"]
    assert ("Thu", "easy", 5.0) in await _workouts(client, plan, 3)
    assert (await client.get("/plan-edits")).json() == {"edits": []}


async def test_a_confirmed_edit_is_applied_and_appears_in_the_log(client, chat_ai, plan_edit_ai, plan):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)

    resp = await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")
    assert resp.status_code == 200, resp.text
    assert resp.json()["edit"]["status"] == "applied"

    assert ("Thu", "easy", 3.0) in await _workouts(client, plan, 3)
    assert ("Thu", "easy", 5.0) in await _workouts(client, plan, 4)  # other weeks untouched
    log = (await client.get("/plan-edits")).json()["edits"]
    assert len(log) == 1
    assert log[0]["status"] == "applied" and log[0]["summary"] == "Thu 5 km to 3 km"
    assert log[0]["changes"][0]["after"] == [{"type": "easy", "distanceKm": 3.0, "paceZone": "Z2", "segments": None, "strides": False}]
    assert log[0]["decidedAt"]
    # Confirming twice does not apply it again.
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 409


async def test_a_declined_edit_changes_nothing(client, chat_ai, plan_edit_ai, plan):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)

    resp = await client.post(f"/plan-chat/messages/{reply['id']}/edit/decline")
    assert resp.status_code == 200 and resp.json()["edit"]["status"] == "declined"
    assert ("Thu", "easy", 5.0) in await _workouts(client, plan, 3)
    assert (await client.get("/plan-edits")).json() == {"edits": []}
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 409
    stored = (await client.get("/plan-chat/messages")).json()["messages"]
    assert stored[1]["planEdit"]["status"] == "declined"


async def test_a_message_without_an_edit_cannot_be_confirmed(client, chat_ai, plan):
    resp = await client.post("/plan-chat/messages", json={"message": "chào"})
    reply = resp.json()["messages"][1]
    assert reply["planEdit"] is None
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 409


async def test_the_edit_step_gets_the_request_and_the_edit_tool(client, chat_ai, plan_edit_ai, plan):
    await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY, text="Tuần 3 thứ Năm chạy 3 km thôi")
    messages, tools = plan_edit_ai.calls[-1]
    assert [t["name"] for t in tools] == ["propose_plan_edit"]
    prompt = "\n".join(m["content"] for m in messages)
    assert "Tuần 3 thứ Năm chạy 3 km thôi" in prompt
    assert "Mon: up to 1 run(s), at most 5 km each, no Quality workouts" in prompt
    # The chat model is told how to ask for an edit.
    assert "[[EDIT:" in chat_ai.chat_calls[-1][0]["content"]


def _edit(week, **changes):
    return {"summary": "change", "weeks": [{"week_number": week, "workouts": _week(**changes)}]}


@pytest.mark.parametrize("proposal,code", [
    (_edit(3, Tue=("easy", 8.0), Sat=("easy", 5.0)), "max_km"),             # Tue allows 5 km
    (_edit(3, Fri=("easy", 3.0), Sat=("easy", 5.0)), "slots"),              # Fri is a rest day
    (_edit(3, Thu=("tempo", 5.0), Wed=("easy", 10.0)), "quality_not_allowed"),
    (_edit(3, Sun=("long", 16.0), Sat=("easy", 4.0)), "long_run"),          # limit 13.5 km
    (_edit(3, Sat=("easy", 12.0)), "load_cap"),                             # 49 km > 45 km
    (_edit(3, Sat=("tempo", 8.0)), "quality_added"),                        # a Q is never added on top
    (_edit(1, Thu=("easy", 3.0)), "past_week"),                             # last week
    (_edit(9, Thu=("easy", 3.0)), "unknown_week"),
    ({**SHORTER_THURSDAY, "goal_change": {"race_date": "2027-01-01"}}, "goal_change"),
    (_edit(3), "no_change"),
])
async def test_an_edit_that_breaks_a_rule_is_rejected_with_a_reason(client, chat_ai, plan_edit_ai, plan, proposal, code):
    before = [await _workouts(client, plan, w) for w in (1, 3)]
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, proposal)

    edit = reply["planEdit"]
    assert edit["status"] == "rejected"
    assert code in [r["code"] for r in edit["reasons"]]
    assert all(r["text"] for r in edit["reasons"])
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 409
    assert [await _workouts(client, plan, w) for w in (1, 3)] == before
    assert (await client.get("/plan-edits")).json() == {"edits": []}


async def test_the_coach_sees_why_an_edit_was_refused_on_the_next_turn(client, chat_ai, plan_edit_ai, plan):
    await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sat=("easy", 12.0)))
    await client.post("/plan-chat/messages", json={"message": "Sao vậy?"})
    system = chat_ai.chat_calls[-1][0]["content"]
    assert "RECENT PLAN EDITS" in system and "above its Weekly volume of 45" in system


async def test_no_usable_proposal_is_a_rejection_and_the_turn_still_answers(client, chat_ai, plan_edit_ai, plan):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, None)
    assert reply["content"] == "Để mình xem."
    assert reply["planEdit"]["status"] == "rejected"
    assert reply["planEdit"]["reasons"][0]["code"] == "no_proposal"


async def test_past_weeks_are_never_altered_even_inside_a_wider_edit(client, chat_ai, plan_edit_ai, plan):
    proposal = {"summary": "two weeks", "weeks": [
        {"week_number": 1, "workouts": _week(Mon=("easy", 3.0))},
        {"week_number": 3, "workouts": _week(Thu=("easy", 3.0))},
    ]}
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, proposal)
    assert reply["planEdit"]["status"] == "rejected"
    assert ("Mon", "easy", 5.0) in await _workouts(client, plan, 1)
    assert ("Thu", "easy", 5.0) in await _workouts(client, plan, 3)


async def test_a_day_with_a_matched_run_is_never_altered(client, chat_ai, plan_edit_ai, plan, runner_id):
    today = DAYS[today_in(None).weekday()]
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            "SELECT id FROM workout_sessions WHERE plan_id = %s AND week_number = 2 AND day_of_week = %s",
            (plan["plan_id"], today),
        )
        row = await cur.fetchone()
        if row is None:  # Friday is a rest day in this Plan
            pytest.skip("no Planned workout today")
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, matched_workout_id, activity_date, distance_km, runner_id)"
            " VALUES (4242, %s, %s, 5.0, %s)",
            (row[0], today_in(None), runner_id),
        )
        await conn.commit()
    kind, km = next((k, d) for d_, k, d in WEEK if d_ == today)
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(2, **{today: (kind, km - 1)}))
    assert "matched_day" in [r["code"] for r in reply["planEdit"]["reasons"]]


async def test_an_edit_is_checked_again_when_confirmed(client, chat_ai, plan_edit_ai, plan):
    first = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    second = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Thu=("easy", 4.0)))
    assert (await client.post(f"/plan-chat/messages/{first['id']}/edit/confirm")).status_code == 200

    resp = await client.post(f"/plan-chat/messages/{second['id']}/edit/confirm")
    assert resp.status_code == 409
    assert resp.json()["detail"]["edit"]["reasons"][0]["code"] == "stale"
    assert ("Thu", "easy", 3.0) in await _workouts(client, plan, 3)


async def test_a_one_off_override_works_once_and_is_logged(client, chat_ai, plan_edit_ai, plan):
    over = {**_edit(3, Tue=("easy", 8.0), Sat=("easy", 5.0)), "override": {"week_number": 3, "day": "Tue"}}
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, over, text="Tuần 3 thứ Ba mình muốn chạy 8 km, chỉ lần này")

    edit = reply["planEdit"]
    assert edit["status"] == "pending"
    assert edit["override"]["week"] == 3 and edit["override"]["day"] == "Tue"
    assert [r["code"] for r in edit["override"]["limits"]] == ["max_km"]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    assert ("Tue", "easy", 8.0) in await _workouts(client, plan, 3)
    log = (await client.get("/plan-edits")).json()["edits"]
    assert log[0]["override"]["day"] == "Tue"

    # The week's override is spent: a second one in week 3 is refused.
    again = {**_edit(3, Tue=("easy", 8.0), Mon=("easy", 7.0), Sat=("easy", 3.0)), "override": {"week_number": 3, "day": "Mon"}}
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, again)
    assert "override_used" in [r["code"] for r in reply["planEdit"]["reasons"]]
    # Weekly availability itself did not change: week 4 still allows 5 km on Tuesday.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(4, Tue=("easy", 8.0), Sat=("easy", 5.0)))
    assert "max_km" in [r["code"] for r in reply["planEdit"]["reasons"]]


async def test_an_override_never_excuses_the_long_run_or_load_rules(client, chat_ai, plan_edit_ai, plan):
    over = {**_edit(3, Sat=("easy", 12.0)), "override": {"week_number": 3, "day": "Sat"}}
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, over)
    assert reply["planEdit"]["status"] == "rejected"
    assert "load_cap" in [r["code"] for r in reply["planEdit"]["reasons"]]


@pytest.mark.parametrize("proposal", [
    {"summary": "new race", "weeks": [], "goal_change": {"race_date": "2027-01-01"}},
    {"summary": "new race", "goal_change": {"target_time": "3:30:00"}},
])
async def test_a_goal_only_proposal_is_rejected_as_a_goal_change(client, chat_ai, plan_edit_ai, plan, proposal):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, proposal)
    assert reply["planEdit"]["status"] == "rejected"
    assert [r["code"] for r in reply["planEdit"]["reasons"]] == ["goal_change"]


async def test_the_long_run_limit_is_the_one_shown_to_the_edit_model(client, chat_ai, plan_edit_ai, plan):
    # Week total drops to 43 km, but the limit stays 30% of the 45 km Weekly volume: 13.5 km.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sun=("long", 13.0), Sat=("easy", 5.0)))
    assert "Long run limit about 13.5 km" in "\n".join(m["content"] for m in plan_edit_ai.calls[-1][0])
    assert reply["planEdit"]["status"] == "pending", reply["planEdit"]["reasons"]


@pytest.mark.parametrize("proposal", [
    {**SHORTER_THURSDAY, "override": "Tue"},
    {**SHORTER_THURSDAY, "goal_change": {"target_time": "25:00:00"}},
    {**SHORTER_THURSDAY, "goal_change": "a new race"},
])
async def test_a_malformed_proposal_is_rejected_and_the_reply_is_kept(client, chat_ai, plan_edit_ai, plan, proposal):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, proposal)
    assert reply["content"] == "Để mình xem."
    assert reply["planEdit"]["status"] == "rejected"
    assert [r["code"] for r in reply["planEdit"]["reasons"]] == ["no_proposal"]
    assert (await client.get("/plan-chat/messages")).json()["messages"][1]["planEdit"]["status"] == "rejected"


async def test_replacing_a_day_refuses_one_that_has_a_matched_run(client, plan, runner_id):
    """The last guard: a run matched after the rules were checked still stops the replacement."""
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            "SELECT id FROM workout_sessions WHERE plan_id = %s AND week_number = 3 AND day_of_week = 'Thu'",
            (plan["plan_id"],),
        )
        workout_id = (await cur.fetchone())[0]
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, matched_workout_id, activity_date, distance_km, runner_id)"
            " VALUES (4343, %s, %s, 5.0, %s)",
            (workout_id, today_in(None), runner_id),
        )
        await conn.commit()
        with pytest.raises(MatchedDayError):
            await PlanRepository(conn, runner_id).replace_day(
                plan["plan_id"], 3, "Thu", [{"type": "easy", "distanceKm": 3.0, "paceZone": None, "notes": None}],
            )
        await conn.rollback()
    assert ("Thu", "easy", 5.0) in await _workouts(client, plan, 3)


def test_today_is_the_date_in_the_runners_timezone_and_utc_without_one():
    evening_utc = datetime(2026, 11, 25, 18, 30, tzinfo=timezone.utc)
    assert today_in("Asia/Ho_Chi_Minh", evening_utc) == date(2026, 11, 26)
    assert today_in("Asia/Ho_Chi_Minh", datetime(2026, 11, 25, 16, 30, tzinfo=timezone.utc)) == date(2026, 11, 25)
    assert today_in(None, evening_utc) == date(2026, 11, 25)
    assert today_in("Not/AZone", evening_utc) == date(2026, 11, 25)
    assert today_in("../../etc/passwd", evening_utc) == date(2026, 11, 25)


EARLY, LATE = "Etc/GMT+12", "Etc/GMT-14"  # UTC-12 and UTC+14: their dates always differ


async def test_the_edit_prompt_uses_today_in_the_runners_timezone(client, chat_ai, plan_edit_ai, plan):
    for tz in (EARLY, LATE):
        client.headers[TZ_HEADER] = tz
        await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
        day = today_in(tz)
        assert f"TODAY: {day.strftime('%A')} {day.isoformat()}" in plan_edit_ai.calls[-1][0][1]["content"]


async def test_an_earlier_day_of_the_current_week_can_still_change(client, chat_ai, plan_edit_ai, plan):
    # Week 2 is this week, so its Monday is today or already behind us.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(2, Mon=("easy", 4.0)))
    assert reply["planEdit"]["status"] == "pending", reply["planEdit"]["reasons"]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    assert ("Mon", "easy", 4.0) in await _workouts(client, plan, 2)


def test_the_past_week_rule_follows_the_runners_week():
    from app.agent.validation import check_plan_edit
    start = date(2026, 11, 2)  # a Monday: week 2 runs 9 to 15 November
    run = lambda km: [{"type": "easy", "distanceKm": km, "paceZone": "Z2"}]
    args = dict(
        start_date=start, total_weeks=4, current={2: {"Mon": run(5.0)}}, proposed={2: {"Mon": run(4.0)}},
        goal={"distance": "full_marathon", "target_time": "4:00:00", "race_date": date(2026, 11, 29),
              "weekly_availability": AVAILABILITY},
    )
    on_sunday = check_plan_edit(**args, today=date(2026, 11, 15))
    assert "past_week" not in [r["code"] for r in on_sunday["reasons"]]
    next_monday = check_plan_edit(**args, today=date(2026, 11, 16))
    assert "past_week" in [r["code"] for r in next_monday["reasons"]]


# A 30 km week whose Wednesday tempo was missed; on Thursday the runner, busy but well, wants it on Friday.
MISSED_WEEK_START, THURSDAY = date(2026, 11, 23), date(2026, 11, 26)
OPEN_DAYS = [{"day": d, "slots": 1, "maxKm": None, "qualityAllowed": True} for d in DAYS]


def _run(kind, km, zone="Z2", segments=None):
    return [{"type": kind, "distanceKm": km, "paceZone": zone, "segments": segments}]


TEMPO_10 = [{"intensity": "E", "km": 3.5}, {"intensity": "T", "km": 3.0}, {"intensity": "E", "km": 3.5}]  # T = 10% of 30 km


MISSED_WEEK = {"Wed": _run("tempo", 10.0, "Z3"), "Sat": _run("easy", 8.0), "Sun": _run("long", 12.0)}


def _check_missed_week(proposed_week):
    from app.agent.validation import check_plan_edit
    return check_plan_edit(
        start_date=MISSED_WEEK_START, total_weeks=4, current={1: MISSED_WEEK}, proposed={1: proposed_week},
        goal={"distance": "half_marathon", "target_time": "1:50:00", "race_date": date(2027, 3, 1),
              "weekly_availability": OPEN_DAYS},
        today=THURSDAY, weekly_volumes={1: 30.0},
    )["reasons"]


def test_a_missed_quality_workout_moves_within_its_week_when_its_day_is_cleared():
    moved = {**MISSED_WEEK, "Wed": _run("rest", 0.0), "Fri": _run("tempo", 10.0, "Z3", TEMPO_10)}
    assert _check_missed_week(moved) == []


def test_a_missed_quality_workout_kept_on_its_day_and_added_again_is_refused():
    doubled = {**MISSED_WEEK, "Fri": _run("tempo", 10.0, "Z3", TEMPO_10)}
    assert {r["code"] for r in _check_missed_week(doubled)} == {"load_cap", "quality_added"}


def test_an_edit_that_adds_no_distance_to_a_week_written_over_its_volume_passes():
    # The week was written 3.5 km over its 30 km volume (only logged, up to 10%); moving a run is no new load.
    from app.agent.validation import check_plan_edit
    over = {"Wed": _run("easy", 10.0), "Sat": _run("easy", 10.0), "Sun": _run("long", 13.5)}

    def check(proposed):
        return check_plan_edit(
            start_date=MISSED_WEEK_START, total_weeks=4, current={1: over}, proposed={1: proposed},
            goal={"distance": "half_marathon", "target_time": "1:50:00", "race_date": date(2027, 3, 1),
                  "weekly_availability": OPEN_DAYS},
            today=MISSED_WEEK_START, weekly_volumes={1: 30.0},
        )["reasons"]
    moved = {"Thu": _run("easy", 10.0), "Sat": _run("easy", 10.0), "Sun": _run("long", 13.5)}
    assert check(moved) == []
    grown = {**moved, "Thu": _run("easy", 11.0)}
    assert [r["code"] for r in check(grown)] == ["load_cap"]


def test_the_edit_prompt_marks_a_missed_day_as_changeable():
    from app.agent.plan_edits import build_edit_messages
    system, user = build_edit_messages(
        request="Move Wednesday's tempo to Friday", runner_message="Hôm qua bận quá",
        goal={"distance": "half_marathon", "target_time": "1:50:00", "race_date": date(2027, 3, 1),
              "weekly_availability": OPEN_DAYS},
        plan={"start_date": MISSED_WEEK_START, "total_weeks": 4}, days={1: {**MISSED_WEEK, "Tue": _run("easy", 5.0)}},
        today=THURSDAY, locked_days={(1, "Tue")}, weekly_volumes={1: 35.0}, long_run_pace_sec_per_km=None,
    )
    assert "Wed 2026-11-25: tempo 10.0 km Z3 (past, no run matched)" in user["content"]
    assert "Tue 2026-11-24: easy 5.0 km Z2 (run matched, cannot change)" in user["content"]
    assert "Mon 2026-11-23: nothing\n" in user["content"]  # nothing planned, nothing missed
    assert "Never change a day before TODAY" not in system["content"]
    assert "move it to a later day of the same week" in system["content"]


async def _zones(client, plan, week):
    body = (await client.get(f"/plan/{plan['plan_id']}")).json()
    found = next(w for w in body["weeks"] if w["weekNumber"] == week)
    return {w["day"]: w["paceZone"] for w in found["workouts"]}


async def test_a_pace_zone_change_is_a_change(client, chat_ai, plan_edit_ai, plan):
    workouts = _week()
    wed = next(w for w in workouts if w["day"] == "Wed")
    wed["pace_zone"] = "T"
    wed["segments"] = [{"intensity": "E", "km": 3.0}, {"intensity": "T", "km": 4.0}, {"intensity": "E", "km": 3.0}]  # T within 10% of 45 km
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, {"summary": "Wed at T pace", "weeks": [
        {"week_number": 3, "workouts": workouts},
    ]})

    edit = reply["planEdit"]
    assert edit["status"] == "pending", edit["reasons"]
    assert edit["changes"] == [{
        "week": 3, "day": "Wed",
        "before": [{"type": "tempo", "distanceKm": 10.0, "paceZone": "Z2", "segments": None, "strides": False}],
        "after": [{"type": "tempo", "distanceKm": 10.0, "paceZone": "T", "strides": False, "segments": [
            {"intensity": "E", "km": 3.0}, {"intensity": "T", "km": 4.0}, {"intensity": "E", "km": 3.0}]}],
    }]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    assert (await _zones(client, plan, 3))["Wed"] == "T"


async def test_an_omitted_pace_zone_keeps_the_old_one(client, chat_ai, plan_edit_ai, plan):
    workouts = _week(Thu=("easy", 3.0))
    for w in workouts:
        del w["pace_zone"]
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, {"summary": "Thu shorter", "weeks": [
        {"week_number": 3, "workouts": workouts},
    ]})

    assert [(c["week"], c["day"]) for c in reply["planEdit"]["changes"]] == [(3, "Thu")]
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    zones = await _zones(client, plan, 3)
    assert {day: zone for day, zone in zones.items() if day != "Thu"} == {
        "Mon": "Z2", "Tue": "Z2", "Wed": "Z2", "Sat": "Z2", "Sun": "Z2",
    }


async def test_confirming_an_edit_that_vanished_is_not_found(client, chat_ai, plan_edit_ai, plan, monkeypatch):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)

    async def vanished(*_):  # the edit was deleted between reading the message and locking the edit
        raise LookupError
    monkeypatch.setattr(plan_chat_api, "apply_edit", vanished)
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 404


def test_a_stored_reason_with_an_old_or_unknown_code_still_renders():
    from app.agent.validation import reason_text
    assert reason_text({"code": "past_day", "params": {"week": 2, "day": "Tue"}}) == "week 2 Tue was in the past"
    assert reason_text({"code": "from_the_future", "params": {}}) == "from_the_future"
    assert reason_text({"code": "past_week", "params": {}})  # missing params never raise


async def test_the_chat_prompt_shows_each_weeks_limits_on_the_basis_the_check_uses(client, chat_ai, plan_edit_ai, plan):
    # The coach declines an over-limit request itself, so it must see the numbers check_plan_edit enforces.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200

    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    # Week 3 now totals 43 km, but its Weekly volume stays the 45 km before the first applied edit.
    for week in (2, 3, 4):
        assert f"Week {week} (taper): Weekly volume 45.0 km, Long run limit about 13.5 km" in system


def test_the_prompts_decline_an_over_limit_request_instead_of_rewriting_it():
    from app.agent.plan_chat import SYSTEM_PROMPT
    from app.agent.plan_edits import EDIT_SYSTEM_PROMPT

    assert "If the change breaks one of these, do not add the marker" in SYSTEM_PROMPT
    assert "suggest one or two changes within the limits" in SYSTEM_PROMPT
    assert "never replace it with a different change to fit the rules below" in EDIT_SYSTEM_PROMPT


async def _stored_inputs():
    async with get_pool().connection() as conn:
        cur = await conn.execute("SELECT inputs FROM plan_edits ORDER BY seq DESC LIMIT 1")
        return (await cur.fetchone())[0]


async def test_an_edit_stores_what_the_edit_model_was_given_so_it_replays_as_an_eval_case(
    client, chat_ai, plan_edit_ai, plan, runner_id, tmp_path,
):
    from evals.plan_edit.grade import load_case, messages_for

    async with get_pool().connection() as conn:  # a matched run: a locked day in the snapshot
        cur = await conn.execute(
            "SELECT id FROM workout_sessions WHERE plan_id = %s AND week_number = 1 AND day_of_week = 'Mon'",
            (plan["plan_id"],),
        )
        await conn.execute(
            "INSERT INTO activity_analyses (strava_activity_id, matched_workout_id, activity_date, distance_km, runner_id)"
            " VALUES (4444, %s, %s, 5.0, %s)",
            ((await cur.fetchone())[0], plan["start"], runner_id),
        )
        await conn.commit()
    first = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    assert (await client.post(f"/plan-chat/messages/{first['id']}/edit/confirm")).status_code == 200
    await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Thu=("easy", 4.0)), text="Thứ Năm 4 km nhé")

    inputs = await _stored_inputs()
    assert inputs["request"] == inputs["runner_message"] == "Thứ Năm 4 km nhé"
    path = tmp_path / "replay.json"
    path.write_text(json.dumps({"name": "replay", "source": "real", "category": "replay", "input": inputs,
                                "expect": {"reasons": []}}))
    case = load_case(path)
    assert case["state"]["weekly_volumes"] == {3: 45.0}  # from the applied edit
    assert (1, "Mon") in case["state"]["locked_days"]
    assert messages_for(case) == plan_edit_ai.calls[-1][0]  # the very prompt the edit model got


async def test_an_edit_with_no_usable_proposal_still_stores_its_inputs(client, chat_ai, plan_edit_ai, plan):
    await _ask_for_edit(client, chat_ai, plan_edit_ai, None)
    inputs = await _stored_inputs()
    assert inputs["total_weeks"] == 4 and inputs["goal"]["target_time"] == "4:00:00"


async def test_the_chat_prompt_states_the_intensity_limits_per_week_and_in_general(client, chat_ai, plan):
    # So the coach declines a request that breaks one, as it does for the Long run limit (#67).
    from app.agent.plan_chat import SYSTEM_PROMPT

    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    # Weekly volume 45 km: M 20% = 9.0, T 10% = 4.5, I 8% = 3.6, R 5% = 2.2 (the 29, 10 and 8 km caps are not reached)
    assert "Intensity limits per session: M up to 9.0 km, T up to 4.5 km, I up to 3.6 km, R up to 2.2 km" in system
    assert "10% of Weekly volume" in SYSTEM_PROMPT and "5 minutes" in SYSTEM_PROMPT


@pytest_asyncio.fixture
async def skeleton_week_4(plan):
    """Week 4 of the Plan is skeleton-only: a plan_weeks row, no workouts, not detailed."""
    async with get_pool().connection() as conn:
        await conn.execute("DELETE FROM workout_sessions WHERE plan_id = %s AND week_number = 4", (plan["plan_id"],))
        await conn.execute(
            "INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, long_run_limit_km, kind)"
            " SELECT %s, runner_id, 4, 'taper', 45, 13.5, 'race' FROM training_plans WHERE id = %s",
            (plan["plan_id"], plan["plan_id"]),
        )
        await conn.commit()


async def test_an_edit_to_a_skeleton_only_week_is_refused_as_week_not_detailed(
    client, chat_ai, plan_edit_ai, plan, skeleton_week_4,
):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(4, Thu=("easy", 3.0)))
    edit = reply["planEdit"]
    assert edit["status"] == "rejected"
    assert [(r["code"], r["params"]) for r in edit["reasons"]] == [("week_not_detailed", {"week": 4})]
    assert "week 4" in edit["reasons"][0]["text"]
    assert await _workouts(client, plan, 4) == []


async def test_detailed_weeks_still_edit_when_another_week_is_skeleton_only(
    client, chat_ai, plan_edit_ai, plan, skeleton_week_4,
):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    assert reply["planEdit"]["status"] == "pending"


async def test_the_coach_sees_the_week_not_detailed_refusal_on_the_next_turn(
    client, chat_ai, plan_edit_ai, plan, skeleton_week_4,
):
    await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(4, Thu=("easy", 3.0)))
    await client.post("/plan-chat/messages", json={"message": "Sao vậy?"})
    system = chat_ai.chat_calls[-1][0]["content"]
    assert "RECENT PLAN EDITS" in system and "week 4 is not detailed yet" in system


def test_check_plan_edit_refuses_any_change_to_a_skeleton_week_with_only_that_reason():
    from app.agent.validation import check_plan_edit
    run = lambda km: [{"type": "easy", "distanceKm": km, "paceZone": "Z2"}]
    result = check_plan_edit(
        start_date=date(2026, 11, 2), total_weeks=4, current={2: {}}, proposed={2: {"Mon": run(30.0)}},
        goal={"distance": "full_marathon", "target_time": "4:00:00", "race_date": date(2026, 11, 29),
              "weekly_availability": AVAILABILITY},
        today=date(2026, 11, 3), weekly_volumes={2: 40.0}, skeleton_weeks={2},
    )
    assert result["reasons"] == [{"code": "week_not_detailed", "params": {"week": 2}}]


@pytest_asyncio.fixture
async def anchored_week_3(plan):
    """Week 3 is detailed with 45 km of workouts, but its plan_weeks row (the anchor) says 48.6 km, limit 14.0."""
    async with get_pool().connection() as conn:
        await conn.execute(
            "INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, long_run_limit_km,"
            " kind, detailed_at) SELECT %s, runner_id, 3, 'taper', 48.6, 14.0, 'build', now()"
            " FROM training_plans WHERE id = %s",
            (plan["plan_id"], plan["plan_id"]),
        )
        await conn.commit()


async def test_a_detailed_week_keeps_its_skeleton_volume_as_the_anchor_for_edits(
    client, chat_ai, plan_edit_ai, plan, anchored_week_3,
):
    # 48 km is over the 45 km the workouts add up to but within the 48.6 km anchor.
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sat=("easy", 11.0)))
    assert reply["planEdit"]["status"] == "pending", reply["planEdit"]["reasons"]
    prompt = "\n".join(m["content"] for m in plan_edit_ai.calls[-1][0])
    assert "Week 3: Weekly volume 48.6 km, Long run limit about 14.0 km" in prompt
    assert "Week 4: Weekly volume 45.0 km" in prompt  # no row: the actual total, as before

    over = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sat=("easy", 12.0)))
    assert [r["code"] for r in over["planEdit"]["reasons"]] == ["load_cap"]
    assert over["planEdit"]["reasons"][0]["params"]["volume"] == 48.6


async def test_the_anchor_is_what_stays_after_an_edit_is_applied(client, chat_ai, plan_edit_ai, plan, anchored_week_3):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sat=("easy", 11.0)))
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    assert "Week 3 (taper): Weekly volume 48.6 km, Long run limit about 14.0 km" in system


async def test_the_chat_prompt_shows_the_anchor_volume_and_stored_long_run_limit(client, chat_ai, plan, anchored_week_3):
    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    assert "Week 3 (taper): Weekly volume 48.6 km, Long run limit about 14.0 km" in system
    assert "Week 2 (taper): Weekly volume 45.0 km, Long run limit about 13.5 km" in system


async def test_a_null_long_run_limit_falls_back_to_the_volume_formula(client, chat_ai, plan, anchored_week_3):
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE plan_weeks SET long_run_limit_km = NULL")
        await conn.commit()
    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    assert "Week 3 (taper): Weekly volume 48.6 km, Long run limit about 14.6 km" in system


async def test_the_edit_log_lists_edits_on_a_plan_with_detailed_and_skeleton_weeks(
    client, chat_ai, plan_edit_ai, plan, skeleton_week_4,
):
    reply = await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    assert (await client.post(f"/plan-chat/messages/{reply['id']}/edit/confirm")).status_code == 200
    refused = await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(4, Thu=("easy", 3.0)))
    assert refused["planEdit"]["status"] == "rejected"
    log = (await client.get("/plan-edits")).json()["edits"]
    assert [(e["status"], e["changes"][0]["week"]) for e in log] == [("applied", 3)]


def _replay_case(inputs: dict, tmp_path):
    from evals.plan_edit.grade import load_case

    path = tmp_path / "replay.json"
    path.write_text(json.dumps({"name": "replay", "source": "real", "category": "replay", "input": inputs,
                                "expect": {"reasons": []}}))
    return load_case(path)


async def test_the_snapshot_records_the_long_run_limits_so_a_replay_shows_the_same_ones(
    client, chat_ai, plan_edit_ai, plan, anchored_week_3, tmp_path,
):
    from evals.plan_edit.grade import messages_for

    await _ask_for_edit(client, chat_ai, plan_edit_ai, _edit(3, Sat=("easy", 11.0)))
    inputs = await _stored_inputs()
    assert inputs["long_run_limits"] == {"3": 14.0}  # the stored limit, not the formula's
    case = _replay_case(inputs, tmp_path)
    assert case["state"]["long_run_limits"] == {3: 14.0}
    replayed = messages_for(case)
    assert replayed == plan_edit_ai.calls[-1][0]
    assert "Long run limit about 14.0 km" in "\n".join(m["content"] for m in replayed)


async def test_stored_inputs_without_long_run_limits_still_load(client, chat_ai, plan_edit_ai, plan, tmp_path):
    from evals.plan_edit.grade import messages_for

    await _ask_for_edit(client, chat_ai, plan_edit_ai, SHORTER_THURSDAY)
    inputs = await _stored_inputs()
    del inputs["long_run_limits"]  # an edit stored before the key existed
    case = _replay_case(inputs, tmp_path)
    assert case["state"]["long_run_limits"] == {}
    assert messages_for(case)
