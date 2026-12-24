"""Analysing a stored run on request (#110): POST /runs/{id}/analyse and the button's flag in GET /runs."""
from datetime import datetime, timezone

from app.ai.client import AIResponse
from app.ai.factory import get_ai_client_dep
from app.db.connection import get_pool
from app.main import app
from tests.conftest import FakeAnalysisAIClient, upload_todays_run  # noqa: F401
from tests.fit_files import fit_file


async def _runs(client):
    return (await client.get("/runs")).json()["runs"]


async def _drop_analysis(run_id):
    async with get_pool().connection() as conn:
        await conn.execute("DELETE FROM activity_analyses WHERE run_id = %s", (run_id,))
        await conn.commit()


async def _store_unanalysed_run(client):
    await upload_todays_run(client)
    (run,) = await _runs(client)
    await _drop_analysis(run["id"])
    return run["id"]


async def test_a_run_without_analysis_is_offered_the_button_and_analysed_once(analysing_client, seeded_plan):
    run_id = await _store_unanalysed_run(analysing_client)
    (run,) = await _runs(analysing_client)
    assert run["canAnalyse"] is True and run["match"] is None

    resp = await analysing_client.post(f"/runs/{run_id}/analyse")
    assert resp.status_code == 200, resp.text
    assert resp.json()["match"]["paceAdherence"] == "on_target"

    (run,) = await _runs(analysing_client)
    assert run["canAnalyse"] is False and run["match"] is not None
    again = await analysing_client.post(f"/runs/{run_id}/analyse")
    assert (again.status_code, again.json()["detail"]) == (409, "already_analysed")


async def test_an_already_analysed_run_has_no_button(analysing_client, seeded_plan):
    await upload_todays_run(analysing_client)
    (run,) = await _runs(analysing_client)
    assert run["match"] is not None and run["canAnalyse"] is False and run["analyseBlock"] is None


async def test_a_run_on_a_day_without_a_planned_workout_is_refused_and_unchanged(analysing_client, seeded_plan):
    data = fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), records=[(0, 0), (60, 200)])
    await analysing_client.post("/runs/upload", content=data)
    (run,) = await _runs(analysing_client)
    assert run["canAnalyse"] is False and run["analyseBlock"] == "before_plan"

    resp = await analysing_client.post(f"/runs/{run['id']}/analyse")
    assert (resp.status_code, resp.json()["detail"]) == (409, "no_matching_workout")
    assert (await _runs(analysing_client))[0] == run


async def test_a_run_is_refused_without_a_plan(analysing_client, runner_id):
    data = fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc), records=[(0, 0), (60, 200)])
    await analysing_client.post("/runs/upload", content=data)
    (run,) = await _runs(analysing_client)
    assert run["canAnalyse"] is False and run["analyseBlock"] == "no_plan"
    resp = await analysing_client.post(f"/runs/{run['id']}/analyse")
    assert (resp.status_code, resp.json()["detail"]) == (409, "no_plan")


class _NoAnalysis:
    """A model that answers the analysis with no tool call."""

    async def generate(self, messages, tools=None, response_format=None):
        return AIResponse(content="", tool_calls=[])


class _Broken:
    async def generate(self, messages, tools=None, response_format=None):
        raise RuntimeError("model down")


async def test_a_failed_analysis_leaves_the_run_unchanged_and_can_be_tried_again(analysing_client, seeded_plan):
    run_id = await _store_unanalysed_run(analysing_client)
    for broken in (_NoAnalysis(), _Broken()):
        app.dependency_overrides[get_ai_client_dep] = lambda broken=broken: broken
        resp = await analysing_client.post(f"/runs/{run_id}/analyse")
        assert (resp.status_code, resp.json()["detail"]) == (502, "analysis_failed")
        (run,) = await _runs(analysing_client)
        assert run["match"] is None and run["canAnalyse"] is True

    app.dependency_overrides[get_ai_client_dep] = lambda: FakeAnalysisAIClient()
    assert (await analysing_client.post(f"/runs/{run_id}/analyse")).status_code == 200


async def test_an_unknown_run_is_a_404(analysing_client):
    assert (await analysing_client.post("/runs/999999/analyse")).status_code == 404
