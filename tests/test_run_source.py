"""What reads runs (#98) reads them from the RunSource, whatever stands behind it."""
from datetime import date

from app.ai.factory import get_chat_ai_client_dep
from app.main import app
from app.models.run import Run
from tests.conftest import FakePlanChatAIClient
from tests.fake_run_source import FakeRunSource, use_run_source


async def test_plan_chat_lists_the_runs_of_the_source(client, seeded_plan):
    chat_ai = FakePlanChatAIClient()
    app.dependency_overrides[get_chat_ai_client_dep] = lambda: chat_ai
    use_run_source(FakeRunSource([
        Run(id=1, day=date.today(), distance_m=7300, moving_s=2190, average_heartrate=151),
    ]))

    resp = await client.post("/plan-chat/messages", json={"message": "Buổi hôm nay thế nào?"})

    assert resp.status_code == 200, resp.text
    system = chat_ai.chat_calls[-1][0]["content"]
    assert f"{date.today().isoformat()}: 7.3 km, unmatched" in system
    assert "pace 5:00/km; average heart rate 151 bpm" in system

