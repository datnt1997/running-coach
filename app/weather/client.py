"""The weather of a run from Open-Meteo (https://open-meteo.com, data CC BY 4.0; no key; the free API is for
non-commercial use only). Only the position rounded to about 1 km and the run's days are sent."""
import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx

from app import config
from app.models.weather import RunWeather

logger = logging.getLogger(__name__)

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
# The forecast API reaches 92 days back (its `past_days` limit); older days come from the archive.
_FORECAST_DAYS = 90
_HOURLY = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m", "wind_direction_10m", "apparent_temperature")
_TIMEOUT_SECONDS = 8.0


class _NoRequestUrl(logging.Filter):
    """httpx logs every request's URL, which here holds where the Runner was."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "open-meteo.com" not in record.getMessage()


logging.getLogger("httpx").addFilter(_NoRequestUrl())


class WeatherClient(ABC):
    @abstractmethod
    async def fetch(
        self, position: tuple[float, float], started_at: datetime, ended_at: datetime
    ) -> RunWeather | None:
        """The weather at `position` (latitude, longitude) over that time; None when it cannot be had.
        Never raises."""


def _nearest_hour(moment: datetime) -> datetime:
    return (moment.astimezone(timezone.utc) + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


class OpenMeteoClient(WeatherClient):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 timeout_seconds: float = _TIMEOUT_SECONDS):
        self._transport = transport
        self._clock = clock
        self._timeout_seconds = timeout_seconds  # of the whole call: the run is waiting

    async def fetch(
        self, position: tuple[float, float], started_at: datetime, ended_at: datetime
    ) -> RunWeather | None:
        try:
            return await asyncio.wait_for(self._fetch(position, started_at, ended_at), self._timeout_seconds)
        except Exception as exc:  # the message of an HTTP error quotes the URL, so only its name is logged
            status = f" {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else ""
            logger.warning("Could not read the weather: %s%s", type(exc).__name__, status)
            return None

    async def _fetch(
        self, position: tuple[float, float], started_at: datetime, ended_at: datetime
    ) -> RunWeather | None:
        start, end = _nearest_hour(started_at), _nearest_hour(ended_at)
        recent = self._clock() - start <= timedelta(days=_FORECAST_DAYS)
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout_seconds) as http:
            response = await http.get(_FORECAST_URL if recent else _ARCHIVE_URL, params={
                "latitude": position[0],
                "longitude": position[1],
                "start_date": start.date().isoformat(),
                "end_date": end.date().isoformat(),
                "hourly": ",".join(_HOURLY),
                "timezone": "UTC",
            })
        response.raise_for_status()
        hourly = response.json()["hourly"]
        first, last = (hourly["time"].index(f"{moment:%Y-%m-%dT%H:%M}") for moment in (start, end))
        temperature, humidity, speed, direction, apparent = (hourly[name] for name in _HOURLY)
        return RunWeather(  # an hour the data does not have yet is null, which this refuses
            temperature_start_c=temperature[first],
            temperature_end_c=temperature[last],
            humidity_start_pct=humidity[first],
            humidity_end_pct=humidity[last],
            wind_kmh=speed[first],
            wind_from_deg=direction[first],
            apparent_start_c=apparent[first],
            apparent_end_c=apparent[last],
        )


def get_weather_client() -> WeatherClient | None:
    """None when weather is switched off (WEATHER_ENABLED=false), as it is in tests."""
    return OpenMeteoClient() if config.WEATHER_ENABLED else None
