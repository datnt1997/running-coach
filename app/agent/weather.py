"""A run's weather in the words the prompts use. No "feels like": sources disagree too much on it."""
from app.models.weather import RunWeather

# What every prompt that shows a run's weather tells the model to do with it.
WEATHER_GUIDANCE = (
    "Heat and humidity raise heart rate and slow pace: weigh them before judging a run's pace or heart rate, "
    "going by temperature and humidity, not by a \"feels like\" figure. "
    "Never work out an adjusted pace for the weather."
)

_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def weather_text(weather: RunWeather) -> str:
    text = (
        f"temperature {round(weather.temperature_start_c)} to {round(weather.temperature_end_c)} °C, "
        f"relative humidity {round(weather.humidity_start_pct)}% to {round(weather.humidity_end_pct)}%"
    )
    if weather.wind_kmh is not None:
        text += f", wind {round(weather.wind_kmh)} km/h"
        if weather.wind_from_deg is not None:
            text += f" from {_COMPASS[round(weather.wind_from_deg / 45) % 8]}"
    return text
