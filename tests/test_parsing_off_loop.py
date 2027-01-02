"""Reading a FIT file takes a while; other requests are answered meanwhile."""
import asyncio
import threading
from datetime import datetime, timezone

import pytest

from app.api import garmin as garmin_api
from app.api import runs as runs_api
from app.runs.fit import parse_run_file
from tests.fake_garmin import FakeGarminClient, use_garmin
from tests.fit_files import fit_file

FIT = fit_file(datetime(2026, 3, 1, tzinfo=timezone.utc))


@pytest.mark.parametrize("module,path,body", [(runs_api, "/runs/upload", FIT), (garmin_api, "/garmin/sync", None)],
                         ids=["upload", "garmin pull"])
async def test_the_app_answers_while_a_file_is_read(commenting_client, monkeypatch, module, path, body):
    monkeypatch.setattr("app.config.GARMIN_OWNER_EMAIL", "runner@example.com")
    use_garmin(FakeGarminClient({101: FIT}))
    reading, answered = threading.Event(), threading.Event()
    answered_meanwhile = []

    def slow_parse(*args):
        reading.set()
        answered_meanwhile.append(answered.wait(2))  # holds whatever thread reads the file
        return parse_run_file(*args)

    monkeypatch.setattr(module, "parse_run_file", slow_parse)

    async def another_request():
        while not reading.is_set():
            await asyncio.sleep(0.01)
        assert (await commenting_client.get("/health")).status_code == 200
        answered.set()

    resp, _ = await asyncio.gather(commenting_client.post(path, content=body), another_request())

    assert resp.status_code == 200, resp.text
    assert answered_meanwhile == [True]
