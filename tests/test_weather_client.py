"""The Open-Meteo client, against an httpx mock transport: no test reaches the network."""
import asyncio
import logging
from datetime import datetime, timezone

import httpx
import pytest

from app.models.weather import RunWeather
from app.weather.client import OpenMeteoClient

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
STARTED = datetime(2026, 12, 29, 22, 10, tzinfo=timezone.utc)
ENDED = datetime(2026, 12, 29, 23, 40, tzinfo=timezone.utc)  # nearest hour is the next day's 00:00
HOURLY = {
    "time": ["2026-12-29T22:00", "2026-12-29T23:00", "2026-12-30T00:00"],
    "temperature_2m": [27.4, 27.0, 26.2],
    "apparent_temperature": [31.5, 31.0, 30.2],
    "relative_humidity_2m": [78, 81, 85],
    "wind_speed_10m": [8.3, 7.0, 6.1],
    "wind_direction_10m": [45, 50, 60],
}


class Server:
    def __init__(self, hourly=HOURLY, status=200):
        self.hourly, self.status, self.requests = hourly, status, []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json={"hourly": self.hourly})


def client(server, **kwargs) -> OpenMeteoClient:
    return OpenMeteoClient(transport=httpx.MockTransport(server), clock=lambda: NOW, **kwargs)


async def test_the_hours_nearest_the_start_and_the_end_are_read():
    server = Server()

    weather = await client(server).fetch((10.78, -106.7), STARTED, ENDED)

    assert weather == RunWeather(
        temperature_start_c=27.4, temperature_end_c=26.2, humidity_start_pct=78, humidity_end_pct=85,
        wind_kmh=8.3, wind_from_deg=45, apparent_start_c=31.5, apparent_end_c=30.2,
    )


async def test_only_the_rounded_position_and_the_days_are_sent():
    server = Server()

    await client(server).fetch((10.78, -106.7), STARTED, ENDED)

    (request,) = server.requests
    assert request.url.host == "api.open-meteo.com" and request.url.path == "/v1/forecast"
    assert dict(request.url.params) == {
        "latitude": "10.78", "longitude": "-106.7", "start_date": "2026-12-29", "end_date": "2026-12-30",
        "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,apparent_temperature", "timezone": "UTC",
    }


async def test_an_old_run_is_read_from_the_archive():
    server = Server(hourly={**HOURLY, "time": ["2026-09-01T06:00"] * 3})
    started = datetime(2026, 9, 1, 6, 0, tzinfo=timezone.utc)

    await client(server).fetch((10.78, -106.7), started, started)

    assert server.requests[0].url.host == "archive-api.open-meteo.com"
    assert server.requests[0].url.path == "/v1/archive"


@pytest.mark.parametrize("server", [
    Server(status=500),
    Server(status=429),
    Server(hourly={}),
    Server(hourly={**HOURLY, "temperature_2m": [None, None, None]}),  # not in the data yet
    Server(hourly={**HOURLY, "time": ["2026-01-01T00:00"] * 3}),  # other hours than asked for
])
async def test_an_answer_without_the_weather_gives_none(server):
    assert await client(server).fetch((10.78, -106.7), STARTED, ENDED) is None


async def test_missing_wind_still_gives_temperature_and_humidity():
    server = Server(hourly={**HOURLY, "wind_speed_10m": [None] * 3, "wind_direction_10m": [None] * 3})

    weather = await client(server).fetch((10.78, -106.7), STARTED, ENDED)

    assert (weather.temperature_start_c, weather.wind_kmh, weather.wind_from_deg) == (27.4, None, None)


async def test_a_slow_answer_is_given_up():
    async def slow(request):
        await asyncio.sleep(30)

    assert await client(slow, timeout_seconds=0.05).fetch((10.78, -106.7), STARTED, ENDED) is None


async def test_no_log_line_holds_the_position(caplog):
    caplog.set_level(logging.DEBUG)

    await client(Server()).fetch((10.78, -106.7), STARTED, ENDED)
    await client(Server(status=500)).fetch((10.78, -106.7), STARTED, ENDED)

    assert "10.78" not in caplog.text and "106.7" not in caplog.text
    assert "500" in caplog.text or "HTTPStatusError" in caplog.text


async def test_missing_feels_like_still_gives_temperature_and_humidity():
    server = Server(hourly={**HOURLY, "apparent_temperature": [None] * 3})

    weather = await client(server).fetch((10.78, -106.7), STARTED, ENDED)

    assert (weather.temperature_start_c, weather.apparent_start_c, weather.apparent_end_c) == (27.4, None, None)
