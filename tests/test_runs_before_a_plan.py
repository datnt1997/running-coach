"""Runs received before a Plan exists are analysed once one does, from what is stored."""
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app.ai.factory import get_ai_client_dep
from app.main import app
from tests.availability import week_with_days
from tests.conftest import FakeAnalysisAIClient, _seed_plan, upload_todays_run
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


async def test_creating_a_plan_analyses_the_runs_already_stored(analysing_client):
    await upload_todays_run(analysing_client)
    assert (await analysing_client.get("/activities")).json()["activities"] == []

    created = await analysing_client.post("/goal", json={
        "distance": "half_marathon", "targetTime": "1:55:00",
        "raceDate": (date.today() + timedelta(weeks=16)).isoformat(), "vdot": 40.0,
        "weeklyKm": 40, "longestRunKm": 18, "weeklyAvailability": week_with_days(4),
    })

    assert created.status_code == 202, created.text
    (analysed,) = (await analysing_client.get("/activities")).json()["activities"]
    assert analysed["date"] == date.today().isoformat()


async def test_a_pulled_run_is_analysed_once_a_plan_exists_without_downloading_it_again(
    analysing_client, runner_id
):
    garmin = use_garmin(FakeGarminClient({101: _todays_zip()}))
    await analysing_client.post("/garmin/sync")
    await _seed_plan(runner_id)

    answer = (await analysing_client.post("/garmin/sync")).json()
    again = (await analysing_client.post("/garmin/sync")).json()

    assert (answer["matched"], again["matched"]) == (1, 0)
    assert garmin.downloads == [101]
    (run,) = await _runs(analysing_client)
    assert run["match"]["loadAdherence"] == "on_target"


async def test_a_stored_run_whose_analysis_failed_is_tried_again_by_a_later_pull(analysing_client, runner_id):
    class Down:
        async def generate(self, *args, **kwargs):
            raise RuntimeError("model down")

    use_garmin(FakeGarminClient({101: _todays_zip()}))
    await analysing_client.post("/garmin/sync")
    await _seed_plan(runner_id)

    app.dependency_overrides[get_ai_client_dep] = Down
    failed = await analysing_client.post("/garmin/sync")
    app.dependency_overrides[get_ai_client_dep] = lambda: FakeAnalysisAIClient()
    retried = (await analysing_client.post("/garmin/sync")).json()

    assert failed.status_code == 200, failed.text
    assert retried["matched"] == 1
