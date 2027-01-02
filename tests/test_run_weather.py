"""A stored run gets its weather when it arrives, shows it, and tells the coach (#131)."""
from datetime import datetime, time, timedelta, timezone

from app.ai.factory import get_ai_client_dep, get_chat_ai_client_dep
from app.main import app
from tests.conftest import FakeCommentAIClient, FakePlanChatAIClient, comment_on_only_run
from tests.fake_garmin import FakeGarminClient, use_garmin
from tests.fake_weather import FakeWeatherClient, use_weather
from tests.fit_files import fit_file, zipped

HOME = (10.776889, 106.700806)
SHOWN = {
    "temperatureStartC": 28.4, "temperatureEndC": 31.2, "humidityStartPct": 80, "humidityEndPct": 68,
    "windKmh": 8.3, "windFromDeg": 45, "apparentStartC": 33.6, "apparentEndC": 36.4,
}
IN_A_PROMPT = "temperature 28 to 31 °C, feels like 34 to 36 °C, relative humidity 80% to 68%, wind 8 km/h from NE"


def _start(seeded_plan) -> datetime:
    """07:00 in the watch's zone (UTC+7) on the day of the seeded 8 km workout."""
    return datetime.combine(seeded_plan["date"], time(0, 0), tzinfo=timezone.utc)


def _run(seeded_plan, position=HOME) -> bytes:
    return fit_file(_start(seeded_plan), [(8200, 2460, 145)], position=position)


async def _upload(client, data: bytes) -> dict:
    resp = await client.post("/runs/upload", content=data)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _only_run(client) -> dict:
    (run,) = (await client.get("/runs")).json()["runs"]
    return run


async def test_an_uploaded_run_shows_its_weather(commenting_client, seeded_plan):
    weather = use_weather(FakeWeatherClient())

    await _upload(commenting_client, _run(seeded_plan))

    assert (await _only_run(commenting_client))["weather"] == SHOWN
    # The rounded position and the run's start and end are all that is asked with.
    assert weather.calls == [((10.78, 106.7), _start(seeded_plan), _start(seeded_plan) + timedelta(seconds=2460))]


async def test_a_run_without_a_position_is_stored_without_weather(commenting_client, seeded_plan):
    weather = use_weather(FakeWeatherClient())

    await _upload(commenting_client, _run(seeded_plan, position=None))

    assert (await _only_run(commenting_client))["weather"] is None
    assert weather.calls == []


async def test_a_failed_weather_call_still_stores_and_matches_the_run(commenting_client, seeded_plan):
    use_weather(FakeWeatherClient(fail=True))

    answer = await _upload(commenting_client, _run(seeded_plan))

    assert answer == {"duplicate": False, "matched": True, "added": False}
    assert (await _only_run(commenting_client))["weather"] is None


async def test_a_run_received_again_gets_the_weather_it_lacks_once(commenting_client, seeded_plan):
    use_weather(FakeWeatherClient(weather=None))
    await _upload(commenting_client, _run(seeded_plan))
    weather = use_weather(FakeWeatherClient())

    again = await _upload(commenting_client, _run(seeded_plan))
    third = await _upload(commenting_client, zipped(("run.fit", _run(seeded_plan))))

    assert (again["added"], third["added"]) == (True, False)
    assert (await _only_run(commenting_client))["weather"] == SHOWN
    assert len(weather.calls) == 1


async def test_a_run_pulled_from_garmin_gets_its_weather(commenting_client, seeded_plan):
    use_weather(FakeWeatherClient())
    use_garmin(FakeGarminClient({1: zipped(("run.fit", _run(seeded_plan)))}))

    assert (await commenting_client.post("/garmin/sync")).json()["synced"] == 1

    assert (await _only_run(commenting_client))["weather"] == SHOWN


async def test_the_plan_chat_is_told_the_weather(commenting_client, seeded_plan):
    chat_ai = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: chat_ai
    use_weather(FakeWeatherClient())
    await _upload(commenting_client, _run(seeded_plan))

    await commenting_client.post("/plan-chat/messages", json={"message": "Buổi hôm nay thế nào?"})

    system = chat_ai.chat_calls[-1][0]["content"]
    assert f"weather: {IN_A_PROMPT}" in system
    assert "WEATHER\n" in system


class _RecordingAI(FakeCommentAIClient):
    prompt = ""

    async def generate(self, messages, tools=None, response_format=None):
        self.prompt = messages[-1]["content"]
        return await super().generate(messages, tools, response_format)


async def test_the_analysis_is_told_the_weather(commenting_client, seeded_plan):
    ai = _RecordingAI()
    app.dependency_overrides[get_ai_client_dep] = lambda: ai
    use_weather(FakeWeatherClient())
    await _upload(commenting_client, _run(seeded_plan))

    await comment_on_only_run(commenting_client)

    assert f"- Weather: {IN_A_PROMPT}" in ai.prompt
