"""The Long run limit follows the runs the Runner really did (#115): raised while they prove it, held back
when they do not, checked on every read of the Plan."""
from datetime import date, timedelta

import pytest

from app.agent.long_run import clamp_week_limits, proven_longest_km
from app.agent.skeleton import RACE_KM
from app.agent.validation import long_run_limit_km
from app.db.connection import get_pool
from app.models.run import Run
from tests.fake_run_source import FakeRunSource, use_run_source
from tests.test_plan_edits import chat_ai, plan  # noqa: F401 - fixtures

TODAY = date(2026, 12, 23)


def run(days_ago, km):
    return Run(id=days_ago * 1000 + int(km), day=TODAY - timedelta(days=days_ago), distance_m=km * 1000, moving_s=int(km * 360))


def test_the_longest_run_of_the_last_28_days_proves_the_long_run():
    assert proven_longest_km([run(2, 8), run(9, 16.4), run(20, 12)], TODAY) == 16.4


@pytest.mark.parametrize("runs", [
    [],                                # nothing stored
    [run(30, 21)],                     # older than the 28 days
    [run(7, 21)],                      # 6 days without running: past group I of Daniels' Table 15.2
])
def test_no_proof_without_a_recent_run_or_after_more_than_5_days_off(runs):
    assert proven_longest_km(runs, TODAY) is None


def test_up_to_5_days_off_still_proves_it():
    # the last run was 6 days ago: 5 whole days off between it and today
    assert proven_longest_km([run(6, 16)], TODAY) == 16.0
    assert proven_longest_km([run(0, 16)], TODAY) == 16.0


def test_a_stored_raise_is_held_back_without_proof_and_kept_with_it():
    week = {"week_number": 1, "kind": "build", "weekly_volume_km": 44.2, "long_run_limit_km": 15.5}
    assert clamp_week_limits([week], "half_marathon", 41, None)[0]["long_run_limit_km"] == 11.1
    assert clamp_week_limits([week], "half_marathon", 41, 21)[0]["long_run_limit_km"] == 15.5


def test_it_never_raises_a_limit_and_leaves_a_week_without_one_alone():
    base = {"week_number": 1, "kind": "build", "weekly_volume_km": 44.2, "long_run_limit_km": 11.1}
    none = {"week_number": 2, "kind": "build", "weekly_volume_km": 44.2, "long_run_limit_km": None}
    out = clamp_week_limits([base, none], "half_marathon", 41, 21)
    assert [w["long_run_limit_km"] for w in out] == [11.1, None]


def test_the_race_week_limit_leaves_the_race_out():
    week = {"week_number": 9, "kind": "race", "weekly_volume_km": 50.0, "long_run_limit_km": 20.0}
    out = clamp_week_limits([week], "half_marathon", None, None)[0]
    assert out["long_run_limit_km"] == long_run_limit_km(50.0 - RACE_KM["half_marathon"], None, "half_marathon")


async def _raise_week_1_limit(plan, km):
    async with get_pool().connection() as conn:
        await conn.execute(
            "INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, long_run_limit_km, kind, detailed_at) "
            "SELECT id, runner_id, 1, 'build', 44.2, %s, 'build', now() FROM training_plans WHERE id = %s "
            "ON CONFLICT (plan_id, week_number) DO UPDATE SET long_run_limit_km = EXCLUDED.long_run_limit_km",
            (km, plan["plan_id"]),
        )
        await conn.commit()


async def _week_1_limit(client, plan):
    body = (await client.get(f"/plan/{plan['plan_id']}")).json()
    return next(w for w in body["weeks"] if w["weekNumber"] == 1)["longRunLimitKm"]


async def test_reading_the_plan_holds_a_raised_limit_back_when_the_runner_has_stopped_running(client, plan):  # noqa: F811
    await _raise_week_1_limit(plan, 99.0)
    use_run_source(FakeRunSource([]))
    held = await _week_1_limit(client, plan)
    assert held < 99.0

    use_run_source(FakeRunSource([Run(id=1, day=date.today(), distance_m=21000, moving_s=7600)]))
    assert await _week_1_limit(client, plan) > held


async def _store_week_3_limit(plan, km):
    async with get_pool().connection() as conn:
        await conn.execute(
            "INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, long_run_limit_km,"
            " kind, detailed_at) SELECT %s, runner_id, 3, 'taper', 48.6, %s, 'build', now()"
            " FROM training_plans WHERE id = %s",
            (plan["plan_id"], km, plan["plan_id"]),
        )
        await conn.commit()


async def test_the_chat_prompt_shows_the_limit_the_runs_prove_not_the_stored_raise(client, chat_ai, plan):  # noqa: F811
    await _store_week_3_limit(plan, 20.0)
    use_run_source(FakeRunSource([]))
    await client.post("/plan-chat/messages", json={"message": "Tuần này thế nào?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    assert "Week 3 (taper): Weekly volume 48.6 km, Long run limit about 14.6 km" in system

    use_run_source(FakeRunSource([Run(id=1, day=date.today(), distance_m=21000, moving_s=7600)]))
    await client.post("/plan-chat/messages", json={"message": "Còn tuần này?"})
    system = next(m["content"] for m in chat_ai.calls[-1] if m["role"] == "system")
    assert "Week 3 (taper): Weekly volume 48.6 km, Long run limit about 17.0 km" in system
