"""Runs received before a Plan exists are matched once one does, without an AI call (#125)."""
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app.ai.factory import get_ai_client_dep
from app.main import app
from tests.availability import week_with_days
from tests.conftest import FakeCommentAIClient, _seed_plan, upload_todays_run
from tests.fake_garmin import FakeGarminClient, use_garmin
from tests.fit_files import fit_file, zipped


@pytest.fixture(autouse=True)
def owner(monkeypatch):
    monkeypatch.setattr("app.config.GARMIN_OWNER_EMAIL", "runner@example.com")
    monkeypatch.setattr("app.api.garmin.SYNC_INTERVAL_SECONDS", 0)


def _todays_zip() -> bytes:
    start = datetime.combine(date.today(), time(0, 0), tzinfo=timezone.utc)
    return zipped(("1_ACTIVITY.fit", fit_file(start, [(8200, 2460, 145)], heart_rate=145)))


async def _runs(client) -> list[dict]:
    return (await client.get("/runs")).json()["runs"]


class _RecordingTools(FakeCommentAIClient):
    def __init__(self):
        self.tools: list[str] = []

    async def generate(self, messages, tools=None, response_format=None):
        self.tools += [t["name"] for t in tools or []] or ["text"]
        return await super().generate(messages, tools, response_format)


async def test_creating_a_plan_matches_the_runs_already_stored_without_analysing_them(commenting_client):
    ai = _RecordingTools()
    app.dependency_overrides[get_ai_client_dep] = lambda: ai
    await upload_todays_run(commenting_client)
    assert (await commenting_client.get("/activities")).json()["activities"] == []

    created = await commenting_client.post("/goal", json={
        "distance": "half_marathon", "targetTime": "1:55:00",
        "raceDate": (date.today() + timedelta(weeks=16)).isoformat(), "vdot": 40.0,
        "weeklyKm": 40, "longestRunKm": 18, "weeklyAvailability": week_with_days(4),
    })

    assert created.status_code == 202, created.text
    (stored,) = (await commenting_client.get("/activities")).json()["activities"]
    assert stored["date"] == date.today().isoformat()
    assert stored["analysisStatus"] != "complete"
    assert ai.tools == ["detail_plan_weeks"]  # the Plan itself, nothing for the run


async def test_a_pulled_run_is_matched_once_a_plan_exists_without_downloading_it_again(
    commenting_client, runner_id
):
    garmin = use_garmin(FakeGarminClient({101: _todays_zip()}))
    await commenting_client.post("/garmin/sync")
    await _seed_plan(runner_id)

    answer = (await commenting_client.post("/garmin/sync")).json()
    again = (await commenting_client.post("/garmin/sync")).json()

    assert (answer["matched"], again["matched"]) == (1, 0)
    assert garmin.downloads == [101]
    (run,) = await _runs(commenting_client)
    assert run["match"]["workoutType"] == "easy" and run["match"]["loadAdherence"] is None
