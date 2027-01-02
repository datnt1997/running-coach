from datetime import date

from pydantic import BaseModel

from app.models.weather import RunWeather


class Run(BaseModel):
    """One run as recorded, whatever the source."""

    id: int  # the source's own id; a stored Activity analysis is found again by it
    day: date  # in the runner's local time
    distance_m: float
    moving_s: int
    average_heartrate: float | None = None
    weather: RunWeather | None = None
    comment: str | None = None  # the Run comment, made when the Runner asks

    @property
    def pace_sec_per_km(self) -> float | None:
        """Average pace; None without a distance. Callers round as they need."""
        return self.moving_s / (self.distance_m / 1000) if self.distance_m > 0 else None
