"""Open-Meteo held in memory."""
from datetime import datetime

from app.main import app
from app.models.weather import RunWeather
from app.weather.client import WeatherClient, get_weather_client

HOT = RunWeather(
    temperature_start_c=28.4, temperature_end_c=31.2, humidity_start_pct=80, humidity_end_pct=68,
    wind_kmh=8.3, wind_from_deg=45, apparent_start_c=33.6, apparent_end_c=36.4,
)


class FakeWeatherClient(WeatherClient):
    """Answers every run with `weather` (None: unavailable); `fail` makes the call raise instead."""

    def __init__(self, weather: RunWeather | None = HOT, fail: bool = False):
        self.weather = weather
        self.fail = fail
        self.calls: list[tuple[tuple[float, float], datetime, datetime]] = []

    async def fetch(self, position, started_at, ended_at) -> RunWeather | None:
        self.calls.append((position, started_at, ended_at))
        if self.fail:
            raise RuntimeError("weather unavailable")
        return self.weather


def use_weather(client: FakeWeatherClient) -> FakeWeatherClient:
    """Serve `client` to the app; the client fixtures clear the override."""
    app.dependency_overrides[get_weather_client] = lambda: client
    return client
