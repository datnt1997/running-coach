from datetime import date

import pytest

from tests.conftest import upload_todays_run


async def test_activities_no_plan_returns_empty(client):
    resp = await client.get("/activities")
    assert resp.status_code == 200
    assert resp.json()["activities"] == []


async def test_activities_returns_seeded_row(commenting_client, seeded_plan):
    await upload_todays_run(commenting_client)

    resp = await commenting_client.get("/activities")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["activities"]) == 1
    row = body["activities"][0]
    (run,) = (await commenting_client.get("/runs")).json()["runs"]
    assert row["runId"] == run["id"]
    assert row["date"] == date.today().isoformat()
    assert row["distanceKm"] == pytest.approx(8.2, abs=0.01)


async def test_activities_week_filter(commenting_client, seeded_plan):
    await upload_todays_run(commenting_client)

    resp_week1 = await commenting_client.get("/activities?week=1")
    assert resp_week1.status_code == 200
    assert len(resp_week1.json()["activities"]) == 1

    resp_week2 = await commenting_client.get("/activities?week=2")
    assert resp_week2.status_code == 200
    assert resp_week2.json()["activities"] == []
