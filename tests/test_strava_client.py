"""StravaClient parsing, against a fake HTTP transport."""

import httpx
import pytest

from app.models.lap import Lap
from app.strava.client import StravaClient


def _strava_returns(monkeypatch, payload) -> list[httpx.Request]:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=payload)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return requests


@pytest.mark.asyncio
async def test_laps_are_read_in_running_order_with_optional_heart_rate(monkeypatch):
    requests = _strava_returns(monkeypatch, [
        {"lap_index": 2, "distance": 400.0, "moving_time": 92, "elapsed_time": 95},
        {"lap_index": 1, "distance": 2000.0, "moving_time": 700, "elapsed_time": 700, "average_heartrate": 140.5},
    ])

    laps = await StravaClient().get_activity_laps(42, "tok")

    assert requests[0].url.path == "/api/v3/activities/42/laps"
    assert requests[0].headers["Authorization"] == "Bearer tok"
    assert laps == [
        Lap(distance_m=2000.0, moving_s=700, elapsed_s=700, average_heartrate=140.5),
        Lap(distance_m=400.0, moving_s=92, elapsed_s=95),
    ]


@pytest.mark.asyncio
async def test_a_lap_missing_its_elapsed_time_or_figures_does_not_fail_the_rest(monkeypatch):
    _strava_returns(monkeypatch, [
        {"distance": 1000.0, "moving_time": 300},
        {"name": "Lap 2"},
    ])

    laps = await StravaClient().get_activity_laps(42, "tok")

    assert laps == [Lap(distance_m=1000.0, moving_s=300, elapsed_s=300)]


@pytest.mark.asyncio
async def test_the_activity_list_carries_the_workout_type_when_given(monkeypatch):
    base = {"start_date_local": "2026-11-20T06:00:00Z", "distance": 8000.0, "moving_time": 2400, "type": "Run"}
    _strava_returns(monkeypatch, [{"id": 1, "workout_type": 3, **base}, {"id": 2, **base}])

    runs = await StravaClient().list_activities("tok")

    assert [r.workout_type for r in runs] == [3, None]
