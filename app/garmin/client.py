"""The Garmin Connect Personal API, for the one Runner who owns the key."""
import asyncio
import base64
import json
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import date
from functools import lru_cache

import httpx

from app import config

logger = logging.getLogger(__name__)

_BASE_URL = "https://personal.connectapi.garmin.com"
_TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
_SEARCH_PATH = "/activitylist-service/activities/search/activities"
_PAGE = 50
_MAX_PAGES = 10
_RENEW_SECONDS = 60 * 60


class GarminError(Exception):
    """A Garmin call failed. `code` is what the owner is shown: key_rejected, rate_limited or
    unavailable."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class GarminClient(ABC):
    @abstractmethod
    async def running_activities(self, since: date) -> list[int]:
        """The ids of the runs that started on `since` or later, newest first."""

    @abstractmethod
    async def download(self, activity_id: int) -> bytes:
        """The activity's original file, as the ZIP Garmin gives."""


class HttpGarminClient(GarminClient):
    """Endpoints and headers as in Garmin's reference client (Apache-2.0):
    https://github.com/garmin/connect-personal-api-python

    The key buys a bearer token (a JWT lasting 24 h, no refresh token), kept in memory only. No
    error or log line carries the key, a token or a response body."""

    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None,
                 pause_seconds: float = 1.0, clock: Callable[[], float] = time.time):
        self._api_key = api_key
        self._transport = transport
        self._pause_seconds = pause_seconds  # before each read; Garmin publishes no rate limits
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0

    async def running_activities(self, since: date) -> list[int]:
        ids: list[int] = []
        for page in range(_MAX_PAGES):
            response = await self._get(_SEARCH_PATH, {
                "start": page * _PAGE, "limit": _PAGE, "startDate": since.isoformat(), "activityType": "running",
            })
            try:
                found = [int(activity["activityId"]) for activity in response.json()]
            except (ValueError, TypeError, KeyError):
                raise GarminError("unavailable") from None
            ids += found
            if len(found) < _PAGE:
                break
        return ids

    async def download(self, activity_id: int) -> bytes:
        return (await self._get(f"/download-service/files/activity/{int(activity_id)}")).content

    async def _get(self, path: str, params: dict | None = None) -> httpx.Response:
        for attempt in (1, 2):  # a token refused before its time is bought again, once
            token = await self._bearer()
            await asyncio.sleep(self._pause_seconds)
            response = await self._send("GET", path, f"Bearer {token}", params)
            if response.status_code != 401 or attempt == 2:
                break
            self._token = None
        _check(response)
        return response

    async def _bearer(self) -> str:
        if self._token is None or self._expires_at - self._clock() <= _RENEW_SECONDS:
            response = await self._send("POST", _TOKEN_PATH, f"ApiKey {self._api_key}")
            _check(response, refused=(400, 401, 403))
            token = response.text.strip()
            try:
                claims = token.split(".")[1]
                self._expires_at = float(json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["exp"])
            except (IndexError, KeyError, TypeError, ValueError):
                raise GarminError("unavailable") from None
            self._token = token
        return self._token

    async def _send(self, method: str, path: str, authorization: str, params: dict | None = None) -> httpx.Response:
        try:
            async with httpx.AsyncClient(base_url=_BASE_URL, timeout=30, transport=self._transport) as http:
                return await http.request(method, path, params=params, headers={"Authorization": authorization})
        except Exception as exc:  # the message of a header error quotes the header, so it is dropped
            logger.warning("Garmin request failed: %s", type(exc).__name__)
            raise GarminError("unavailable") from None


def _check(response: httpx.Response, refused: tuple[int, ...] = (401, 403)) -> None:
    if response.status_code in refused:
        raise GarminError("key_rejected")
    if response.status_code == 429:
        raise GarminError("rate_limited")
    if not response.is_success or not response.content:
        raise GarminError("unavailable")


@lru_cache(maxsize=1)
def _client_for(api_key: str) -> HttpGarminClient:
    return HttpGarminClient(api_key)


def get_garmin_client() -> GarminClient | None:
    """The client for the key in the environment; None without one. Only `owner_garmin`
    (app/api/garmin.py) may hand it to a request."""
    return _client_for(config.GARMIN_PERSONAL_API_KEY) if config.GARMIN_PERSONAL_API_KEY else None
