from pydantic import BaseModel


class RunWeather(BaseModel):
    """The weather of one run, from Open-Meteo: the hours nearest its start and its end, the wind at its start."""

    temperature_start_c: float
    temperature_end_c: float
    humidity_start_pct: float  # relative humidity
    humidity_end_pct: float
    wind_kmh: float | None = None
    wind_from_deg: float | None = None  # where the wind comes from, clockwise from north
    apparent_start_c: float | None = None  # "feels like"; None for weather stored without it
    apparent_end_c: float | None = None
