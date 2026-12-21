"""The Personal API client against a stand-in for Garmin's server: no real calls."""
import base64
import json
import logging
from datetime import date

import httpx
import pytest

from app.garmin.client import GarminError, HttpGarminClient, get_garmin_client

KEY = "secret-key-123"


def _jwt(exp: int) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"header.{claims}.signature"


class _Server:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.answers: dict[str, list[httpx.Response]] = {}  # path -> answers to give first
        self.activities: list[dict] = []
        self.tokens = 0
        self.now = 1_000_000.0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.answers.get(path):
            return self.answers[path].pop(0)
        if path.endswith("/personal-api-key/token"):
            self.tokens += 1
            return httpx.Response(200, text=_jwt(int(self.now) + 24 * 3600))
        if path.endswith("/search/activities"):
            start, limit = int(request.url.params["start"]), int(request.url.params["limit"])
            return httpx.Response(200, json=self.activities[start:start + limit])
        return httpx.Response(200, content=b"PK-zip")

    def client(self) -> HttpGarminClient:
        return HttpGarminClient(KEY, transport=httpx.MockTransport(self), pause_seconds=0, clock=lambda: self.now)


SEARCH = "/activitylist-service/activities/search/activities"
TOKEN = "/personalapitoken-service/personal-api/personal-api-key/token"


async def test_the_key_buys_a_token_that_is_used_until_it_is_nearly_out():
    server = _Server()
    server.activities = [{"activityId": 7}]
    client = server.client()

    assert await client.running_activities(date(2026, 12, 1)) == [7]
    assert await client.download(7) == b"PK-zip"
    server.now += 23.5 * 3600
    await client.download(7)

    exchange = server.requests[0]
    assert (exchange.method, str(exchange.url)) == ("POST", "https://personal.connectapi.garmin.com" + TOKEN)
    assert exchange.headers["Authorization"] == f"ApiKey {KEY}"
    search, download = server.requests[1:3]
    assert search.headers["Authorization"].startswith("Bearer header.")
    assert dict(search.url.params) == {"start": "0", "limit": "50", "startDate": "2026-12-01", "activityType": "running"}
    assert download.url.path == "/download-service/files/activity/7"
    assert server.tokens == 2


async def test_every_page_of_the_list_is_read():
    server = _Server()
    server.activities = [{"activityId": n} for n in range(60)]

    assert await server.client().running_activities(date(2026, 12, 1)) == list(range(60))


@pytest.mark.parametrize("path,status,code", [
    (TOKEN, 401, "key_rejected"), (TOKEN, 403, "key_rejected"), (TOKEN, 429, "rate_limited"),
    (TOKEN, 500, "unavailable"), (SEARCH, 429, "rate_limited"), (SEARCH, 503, "unavailable"),
])
async def test_a_refusal_has_a_code_and_never_names_the_key(caplog, path, status, code):
    caplog.set_level(logging.DEBUG)
    server = _Server()
    server.answers[path] = [httpx.Response(status, text=f"ApiKey {KEY} refused")]

    with pytest.raises(GarminError) as raised:
        await server.client().running_activities(date(2026, 12, 1))

    assert raised.value.code == code
    assert KEY not in str(raised.value) and raised.value.__cause__ is None
    assert KEY not in caplog.text


async def test_a_token_refused_early_is_bought_again_once():
    server = _Server()
    server.answers[SEARCH] = [httpx.Response(401)]
    client = server.client()

    assert await client.running_activities(date(2026, 12, 1)) == []
    assert server.tokens == 2

    server.answers[SEARCH] = [httpx.Response(401), httpx.Response(401)]
    with pytest.raises(GarminError, match="key_rejected"):
        await client.running_activities(date(2026, 12, 1))


async def test_a_key_the_request_cannot_carry_is_not_shown_in_the_error():
    client = HttpGarminClient("bad\nkey-xyz", pause_seconds=0,
                              transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(ValueError(str(r.headers)))))

    with pytest.raises(GarminError) as raised:
        await client.running_activities(date(2026, 12, 1))

    assert "key-xyz" not in str(raised.value) and raised.value.__suppress_context__


def test_the_client_comes_from_the_environment_key(monkeypatch):
    monkeypatch.setattr("app.config.GARMIN_PERSONAL_API_KEY", None)
    assert get_garmin_client() is None

    monkeypatch.setattr("app.config.GARMIN_PERSONAL_API_KEY", KEY)
    client = get_garmin_client()
    assert isinstance(client, HttpGarminClient) and get_garmin_client() is client  # one token cache
    assert KEY not in repr(client)
