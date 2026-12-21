"""The runner's "today". The server runs on UTC; the browser sends its IANA timezone."""
from datetime import date, datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Request

TZ_HEADER = "X-Timezone"


def zone(tz_name: str | None) -> tzinfo:
    """This IANA timezone; UTC when it is missing or unknown."""
    try:
        return ZoneInfo(tz_name) if tz_name else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def today_in(tz_name: str | None, now: datetime | None = None) -> date:
    """Today's date in this IANA timezone; UTC when it is missing or unknown."""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(zone(tz_name)).date()


def runner_timezone(request: Request) -> tzinfo:
    """FastAPI dependency: the runner's timezone (header `X-Timezone`)."""
    return zone(request.headers.get(TZ_HEADER))


def runner_today(request: Request) -> date:
    """FastAPI dependency: today for the runner making this request (header `X-Timezone`)."""
    return today_in(request.headers.get(TZ_HEADER))
