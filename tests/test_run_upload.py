"""A Runner uploads a FIT file: the run is stored and matched once, without an AI call (#99, #125)."""
import asyncio
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app.ai.factory import get_ai_client_dep, get_chat_ai_client_dep
from app.db.connection import get_pool
from app.db.repositories import PlanRepository, RunRepository
from app.main import app
from app.runs.stored import StoredRunSource
from tests.conftest import FakeCommentAIClient, FakePlanChatAIClient, comment_on_only_run
from tests.fit_files import CYCLING, fit_file, zipped


def _today_at_seven(seeded_plan) -> datetime:
    """07:00 in the watch's zone (UTC+7) on the day of the seeded 8 km workout."""
    return datetime.combine(seeded_plan["date"], time(0, 0), tzinfo=timezone.utc)


async def upload(client, data: bytes):
    return await client.post("/runs/upload", content=data, headers={"Content-Type": "application/octet-stream"})


async def test_an_uploaded_run_shows_up_matched_without_adherence(commenting_client, seeded_plan):
    resp = await upload(commenting_client, fit_file(_today_at_seven(seeded_plan), [(8200, 2460, 145)], heart_rate=145))

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"duplicate": False, "matched": True, "added": False}
    (run,) = (await commenting_client.get("/runs")).json()["runs"]
    assert run["date"] == seeded_plan["date"].isoformat()
    assert (run["distanceKm"], run["paceSecPerKm"], run["avgHrBpm"]) == (8.2, 300, 145)
    assert run["match"]["workoutType"] == "easy"
    assert run["match"]["loadAdherence"] is None
    assert run["match"]["paceAdherence"] is None


async def test_a_matched_run_without_adherence_locks_its_day(commenting_client, seeded_plan, runner_id):
    """Plan edits and the redo after a VDOT refresh both refuse to rewrite a matched day."""
    await upload(commenting_client, fit_file(_today_at_seven(seeded_plan), [(8200, 2460, 145)]))

    async with get_pool().connection() as conn:
        plans = PlanRepository(conn, runner_id)
        assert len(await plans.matched_days(seeded_plan["plan_id"])) == 1
        assert await plans.delete_week_workouts(seeded_plan["plan_id"], 1) is False


async def test_the_plan_chat_reads_the_uploaded_run(commenting_client, seeded_plan):
    chat_ai = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: chat_ai
    await upload(commenting_client, fit_file(_today_at_seven(seeded_plan), [(7300, 2190, 151)], heart_rate=151))

    await commenting_client.post("/plan-chat/messages", json={"message": "Buổi hôm nay thế nào?"})

    system = chat_ai.chat_calls[-1][0]["content"]
    assert f"{seeded_plan['date'].isoformat()}: 7.3 km, matched to easy" in system
    assert "pace 5:00/km; average heart rate 151 bpm" in system


class _RecordingAI(FakeCommentAIClient):
    """Keeps the weekly-summary prompts and counts every call."""

    def __init__(self):
        self.calls = 0
        self.summary_prompts: list[str] = []

    async def generate(self, messages, tools=None, response_format=None):
        self.calls += 1
        if not tools:
            self.summary_prompts.append(messages[-1]["content"])
        return await super().generate(messages, tools, response_format)


def _record_ai() -> _RecordingAI:
    ai = _RecordingAI()
    app.dependency_overrides[get_ai_client_dep] = lambda: ai
    return ai


async def test_no_weekly_summary_is_written_while_it_is_paused(commenting_client, seeded_plan):
    ai = _record_ai()

    await upload(commenting_client, fit_file(_today_at_seven(seeded_plan), [(7300, 2190, 151)]))
    await comment_on_only_run(commenting_client)

    assert ai.summary_prompts == []
    assert (await commenting_client.get("/weekly-summary", params={"week_number": 1})).status_code == 404


async def test_the_weekly_summary_is_written_from_the_uploaded_run(
    commenting_client, seeded_plan, weekly_summary_on
):
    ai = _record_ai()

    await upload(commenting_client, fit_file(_today_at_seven(seeded_plan), [(7300, 2190, 151)]))
    assert ai.calls == 0  # nothing when the run arrives
    await comment_on_only_run(commenting_client)

    assert "actual 7.3 km" in ai.summary_prompts[-1]
    assert (await commenting_client.get("/weekly-summary", params={"week_number": 1})).status_code == 200


async def test_the_same_run_received_again_changes_nothing(commenting_client, seeded_plan):
    ai = _record_ai()
    data = fit_file(_today_at_seven(seeded_plan), [(8200, 2460, 145)])
    await upload(commenting_client, data)
    runs = (await commenting_client.get("/runs")).json()

    again = await upload(commenting_client, data)
    as_zip = await upload(commenting_client, zipped(("123_ACTIVITY.fit", data)))

    assert again.json() == as_zip.json() == {"duplicate": True, "matched": False, "added": False}
    assert (await commenting_client.get("/runs")).json() == runs
    assert len((await commenting_client.get("/activities")).json()["activities"]) == 1
    assert ai.calls == 0


async def test_a_run_received_twice_at_once_is_matched_once(commenting_client, seeded_plan):
    ai = _record_ai()
    data = fit_file(_today_at_seven(seeded_plan))

    first, second = await asyncio.gather(upload(commenting_client, data), upload(commenting_client, data))

    assert sorted(r.json()["matched"] for r in (first, second)) == [False, True]
    assert len((await commenting_client.get("/runs")).json()["runs"]) == 1
    assert len((await commenting_client.get("/activities")).json()["activities"]) == 1
    assert ai.calls == 0


async def test_a_zip_holding_the_fit_file_is_read(commenting_client, seeded_plan):
    data = zipped(("123_ACTIVITY.fit", fit_file(_today_at_seven(seeded_plan), [(8200, 2460, 145)])),
                  ("__MACOSX/._123_ACTIVITY.fit", b"added by macOS when it zips a file"))

    resp = await upload(commenting_client, data)

    assert resp.json() == {"duplicate": False, "matched": True, "added": False}


async def test_a_run_uploaded_without_a_plan_is_stored(commenting_client):
    resp = await upload(commenting_client, fit_file(datetime(2026, 3, 1, 0, tzinfo=timezone.utc)))

    assert resp.json() == {"duplicate": False, "matched": False, "added": False}
    assert [r["date"] for r in (await commenting_client.get("/runs")).json()["runs"]] == ["2026-03-01"]


async def test_the_day_is_the_watchs_local_day_else_the_browsers(commenting_client):
    late = datetime(2026, 3, 1, 22, 0, tzinfo=timezone.utc)
    await upload(commenting_client, fit_file(late, utc_offset_hours=7))
    commenting_client.headers["X-Timezone"] = "Etc/GMT+12"
    await upload(commenting_client, fit_file(late + timedelta(days=10), utc_offset_hours=None))

    days = [r["date"] for r in (await commenting_client.get("/runs")).json()["runs"]]

    assert days == ["2026-03-11", "2026-03-02"]


@pytest.mark.parametrize("data,code", [
    (b"not a fit file", "unreadable"),
    (b"PK not a zip", "unreadable"),
    (fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc))[:-9], "unreadable"),  # cut off
    (zipped(("notes.txt", b"x")), "zip_without_one_fit"),
    (zipped(("big.fit", b"0" * (10 * 1024 * 1024 + 1))), "too_large"),
    (b"0" * (10 * 1024 * 1024 + 1), "too_large"),
    (fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), sport=CYCLING), "not_a_run"),
    (fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), distance_m=0), "no_distance"),
], ids=["garbage", "bad zip", "truncated", "zip without fit", "zip bomb", "huge", "ride", "no distance"])
async def test_a_file_that_is_not_a_readable_run_is_refused(client, data, code):
    resp = await upload(client, data)

    assert (resp.status_code, resp.json()["detail"]) == (422, code)
    assert (await client.get("/runs")).json() == {"runs": []}


async def test_laps_are_stored_and_reach_the_run_source(client, runner_id):
    await upload(client, fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), [(2000, 720, 130), (1000, 240, None)]))
    async with get_pool().connection() as conn:
        source = StoredRunSource(conn, runner_id)
        (run,) = await source.recent(10)

        laps = await source.laps(run.id)

        assert [(lap.distance_m, lap.moving_s, lap.average_heartrate) for lap in laps] == [
            (2000, 720, 130), (1000, 240, None)]
        assert await source.has_runs()
        assert await source.km_between(date(2026, 3, 1), date(2026, 3, 7)) == 3.0


async def _stored_lap_extras(runner_id):
    async with get_pool().connection() as conn:
        source = StoredRunSource(conn, runner_id)
        (run,) = await source.recent(10)
        return [(lap.max_heartrate, lap.average_cadence_spm) for lap in await source.laps(run.id)]


async def test_a_lap_keeps_its_maximum_heart_rate_and_cadence(client, runner_id):
    await upload(client, fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), [(1000, 325, 124, 134, 86), (1000, 320, 136)]))

    assert await _stored_lap_extras(runner_id) == [(134, 172), (None, None)]


async def test_a_run_received_again_gets_the_lap_figures_it_lacked(client, runner_id):
    start = datetime(2026, 3, 1, tzinfo=timezone.utc)
    await upload(client, fit_file(start, [(1000, 325, 124), (1000, 320, 136)]))  # stored before they were read
    assert await _stored_lap_extras(runner_id) == [(None, None), (None, None)]

    filled = await upload(client, fit_file(start, [(1000, 325, 124, 134, 86), (1000, 320, 136, 144, 86)]))
    nothing = await upload(client, fit_file(start, [(1000, 325, 124, 1, 1), (1000, 320, 136, 1, 1)]))  # the first stay

    assert await _stored_lap_extras(runner_id) == [(134, 172), (144, 172)]
    assert (filled.json()["added"], nothing.json()["added"]) == (True, False)


async def _stored_records(runner_id):
    """Each stored run's (moving seconds, metres) records; no endpoint shows them."""
    async with get_pool().connection() as conn:
        repo = RunRepository(conn, runner_id)
        return [[(r.time_s, r.distance_m) for r in await repo.records(run.id)] for run in await repo.list_recent(10)]


async def test_an_uploaded_run_keeps_its_records(commenting_client, seeded_plan, runner_id):
    start = _today_at_seven(seeded_plan)

    await upload(commenting_client, fit_file(start, [(400, 120, None)], records=[(0, 0), (60, 200), (120, 400)]))

    assert await _stored_records(runner_id) == [[(0, 0), (60, 200), (120, 400)]]


async def test_a_run_received_again_gets_the_records_it_lacked(commenting_client, seeded_plan, runner_id):
    ai = _record_ai()
    start = _today_at_seven(seeded_plan)
    await upload(commenting_client, fit_file(start))  # stored before records were read

    again = await upload(commenting_client, fit_file(start, records=[(0, 0), (2400, 8000)]))
    await upload(commenting_client, fit_file(start, records=[(0, 0), (10, 30)]))  # the first records stay

    assert again.json() == {"duplicate": True, "matched": False, "added": True}
    assert await _stored_records(runner_id) == [[(0, 0), (2400, 8000)]]
    assert len((await commenting_client.get("/activities")).json()["activities"]) == 1
    assert ai.calls == 0


async def test_a_run_received_again_gets_the_workout_of_its_laps(client, runner_id):
    start = datetime(2026, 3, 1, tzinfo=timezone.utc)
    await upload(client, fit_file(start, [(1000, 300, 130)]))

    again = await upload(client, fit_file(start, [(1000, 300, 130, None, None, 0, 1)], steps=[(1, 3.279, 3.39)]))

    assert again.json()["added"] is True
    async with get_pool().connection() as conn:
        source = StoredRunSource(conn, runner_id)
        (run,) = await source.recent(10)
        (lap,) = await source.laps(run.id)
    assert (lap.intensity, lap.workout_step, lap.target_fast, lap.target_slow) == ("active", 1, 295, 305)
