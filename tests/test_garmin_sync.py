"""The key owner's runs are pulled from Garmin and go through the same ingest as an upload (#100)."""
from datetime import datetime, time, timedelta, timezone

import pytest

from app.ai.factory import get_ai_client_dep
from app.main import app
from tests.conftest import FakeAnalysisAIClient, sign_in
from tests.fake_garmin import FakeGarminClient, use_garmin
from tests.fit_files import CYCLING, fit_file, zipped


@pytest.fixture(autouse=True)
def owner(monkeypatch):
    """The signed-in fake runner owns the key, and no time has to pass between syncs."""
    monkeypatch.setattr("app.config.GARMIN_OWNER_EMAIL", "runner@example.com")
    monkeypatch.setattr("app.api.garmin.SYNC_INTERVAL_SECONDS", 0)


def _run_zip(day, km=8.2, hour=0) -> bytes:
    """What Garmin's download gives: a ZIP holding the watch's FIT file (watch in UTC+7)."""
    start = datetime.combine(day, time(hour, 0), tzinfo=timezone.utc)
    return zipped(("1_ACTIVITY.fit", fit_file(start, [(km * 1000, round(km * 300), 145)], heart_rate=145)))


async def sync(client) -> dict:
    resp = await client.post("/garmin/sync")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_a_new_run_is_downloaded_matched_and_analysed_once(analysing_client, seeded_plan):
    garmin = use_garmin(FakeGarminClient({101: _run_zip(seeded_plan["date"])}))

    first = await sync(analysing_client)
    second = await sync(analysing_client)

    assert (first["synced"], first["matched"], first["error"]) == (1, 1, None)
    assert (second["synced"], second["matched"]) == (0, 0)
    assert garmin.downloads == [101]
    (run,) = (await analysing_client.get("/runs")).json()["runs"]
    assert run["match"]["loadAdherence"] == "on_target"


async def test_another_runner_never_reaches_the_key(analysing_client, seeded_plan):
    garmin = use_garmin(FakeGarminClient({101: _run_zip(seeded_plan["date"])}))
    await sign_in(analysing_client, "friend@example.com")

    answer = await sync(analysing_client)
    status = (await analysing_client.get("/garmin/status")).json()

    assert answer["available"] is False and status["available"] is False
    assert garmin.listed_since == [] and garmin.downloads == []


async def test_the_owner_defaults_to_the_first_allowed_email(analysing_client, monkeypatch):
    monkeypatch.setattr("app.config.GARMIN_OWNER_EMAIL", None)
    use_garmin(FakeGarminClient())

    mine = (await analysing_client.get("/garmin/status")).json()
    await sign_in(analysing_client, "friend@example.com")
    theirs = (await analysing_client.get("/garmin/status")).json()

    assert (mine["available"], theirs["available"]) == (True, False)


async def test_without_a_key_there_is_no_garmin(analysing_client):
    status = (await analysing_client.get("/garmin/status")).json()

    assert status["available"] is False
    assert (await sync(analysing_client))["available"] is False


@pytest.mark.parametrize("code", ["key_rejected", "rate_limited", "unavailable"])
async def test_a_failed_pull_is_shown_to_the_owner_and_no_page_read_fails(analysing_client, seeded_plan, code):
    use_garmin(FakeGarminClient(fail=code))

    answer = await sync(analysing_client)

    assert answer["error"] == code
    assert (await analysing_client.get("/garmin/status")).json()["error"] == code
    assert (await analysing_client.get(f"/plan/{seeded_plan['plan_id']}")).status_code == 200
    assert (await analysing_client.get("/runs")).status_code == 200


async def test_the_error_goes_once_a_pull_works(analysing_client, seeded_plan, monkeypatch):
    monkeypatch.setattr("app.api.garmin.RETRY_SECONDS", {})
    use_garmin(FakeGarminClient(fail="key_rejected"))
    await sync(analysing_client)

    use_garmin(FakeGarminClient())

    answer = await sync(analysing_client)
    assert answer["error"] is None and answer["syncedAt"] is not None


async def test_a_rate_limit_backs_off(analysing_client, seeded_plan):
    garmin = use_garmin(FakeGarminClient(
        {102: _run_zip(seeded_plan["date"], 5.0, hour=2), 101: _run_zip(seeded_plan["date"])},
        fail_download={101: "rate_limited"}))

    first = await sync(analysing_client)
    await sync(analysing_client)

    assert first["error"] == "rate_limited"
    assert garmin.downloads == [101]  # stopped at once, and did not come back right away
    assert len(garmin.listed_since) == 1


async def test_one_broken_download_does_not_hold_back_the_others(analysing_client, seeded_plan):
    use_garmin(FakeGarminClient(
        {102: _run_zip(seeded_plan["date"], 5.0, hour=2), 101: _run_zip(seeded_plan["date"])},
        fail_download={101: "unavailable"}))

    answer = await sync(analysing_client)

    assert (answer["synced"], answer["error"]) == (1, "unavailable")


class _FailingOnce(FakeAnalysisAIClient):
    failed = False

    async def generate(self, messages, tools=None, response_format=None):
        if not self.failed:
            self.failed = True
            raise RuntimeError("model unavailable")
        return await super().generate(messages, tools, response_format)


async def test_a_run_whose_analysis_failed_is_analysed_by_the_next_pull(analysing_client, seeded_plan):
    ai = _FailingOnce()
    app.dependency_overrides[get_ai_client_dep] = lambda: ai
    use_garmin(FakeGarminClient({101: _run_zip(seeded_plan["date"])}))

    first = await sync(analysing_client)
    second = await sync(analysing_client)

    assert (first["synced"], first["matched"]) == (0, 0)
    assert (second["synced"], second["matched"]) == (1, 1)
    (run,) = (await analysing_client.get("/runs")).json()["runs"]
    assert run["match"]["loadAdherence"] == "on_target"


async def test_a_file_that_is_no_run_is_not_downloaded_again(analysing_client, seeded_plan):
    start = datetime.combine(seeded_plan["date"], time(0, 0), tzinfo=timezone.utc)
    garmin = use_garmin(FakeGarminClient({
        102: _run_zip(seeded_plan["date"], 5.0, hour=2),
        101: zipped(("ride.fit", fit_file(start, sport=CYCLING))),
    }))

    first = await sync(analysing_client)
    await sync(analysing_client)

    assert (first["synced"], first["error"]) == (1, None)
    assert garmin.downloads == [101, 102]


async def test_a_pull_looks_back_28_days_and_takes_a_few_runs_at_a_time(analysing_client, seeded_plan):
    day = seeded_plan["date"]
    files = {100 + n: _run_zip(day - timedelta(days=n), 5.0) for n in range(12)}  # newest first
    garmin = use_garmin(FakeGarminClient(files))

    first = await sync(analysing_client)
    second = await sync(analysing_client)

    assert garmin.listed_since[0] == datetime.now(timezone.utc).date() - timedelta(days=28)
    assert (first["synced"], first["remaining"]) == (10, 2)
    assert (second["synced"], second["remaining"]) == (2, 0)
    assert garmin.downloads[:3] == [111, 110, 109]  # oldest first


@pytest.mark.parametrize("failure", ["download", "analysis"])
async def test_activities_that_keep_failing_do_not_hold_back_newer_runs(
    analysing_client, seeded_plan, monkeypatch, failure
):
    monkeypatch.setattr("app.api.garmin.SYNC_INTERVAL_SECONDS", 300)
    day = seeded_plan["date"]
    # Newest first: one good run behind ten older activities that fail every time.
    files = {200: _run_zip(day, 5.0, hour=12)} | {100 + n: _run_zip(day, hour=n) for n in reversed(range(10))}
    broken = [100 + n for n in range(10)]
    if failure == "download":
        garmin = use_garmin(FakeGarminClient(files, fail_download={i: "unavailable" for i in broken}))
    else:
        class Refusing(FakeAnalysisAIClient):
            async def generate(self, messages, tools=None, response_format=None):
                if "8.20 km" in messages[-1]["content"]:
                    raise RuntimeError("model refuses this run")
                return await super().generate(messages, tools, response_format)

        app.dependency_overrides[get_ai_client_dep] = Refusing
        garmin = use_garmin(FakeGarminClient(files))

    first = await sync(analysing_client)
    monkeypatch.setattr("app.api.garmin.SYNC_INTERVAL_SECONDS", 0)
    second = await sync(analysing_client)

    assert (first["synced"], first["remaining"]) == (0, 1)  # there is more the SPA can ask for at once
    assert (second["synced"], second["remaining"]) == (1, 0)
    assert 200 in garmin.downloads
    third = await sync(analysing_client)  # the failed ones are still tried again, later
    assert third["synced"] == 0 and garmin.downloads.count(100) >= 2
