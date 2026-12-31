import pytest

from tests.conftest import comment_on_only_run, upload_todays_run


async def test_weekly_summary_no_plan_returns_404(client):
    resp = await client.get("/weekly-summary?week_number=1")
    assert resp.status_code == 404


async def test_weekly_summary_no_summary_yet_returns_404(commenting_client, seeded_plan):
    resp = await commenting_client.get("/weekly-summary?week_number=1")
    assert resp.status_code == 404


async def test_weekly_summary_after_a_run(commenting_client, seeded_plan, weekly_summary_on):
    await upload_todays_run(commenting_client)
    await comment_on_only_run(commenting_client)

    resp = await commenting_client.get("/weekly-summary?week_number=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["weekNumber"] == 1
    assert isinstance(body["summary"], str) and body["summary"]
    assert isinstance(body["sessions"], list)
    assert len(body["sessions"]) == 1

    session = body["sessions"][0]
    assert session["planned"]["type"] == "easy"
    assert session["actual"]["distanceKm"] == pytest.approx(8.2, abs=0.01)
    assert session["mismatch"] is False
