"""The Run comment (#123): POST /runs/{id}/comment, one AI call on request, stored and shown without one."""
from datetime import date, timedelta
from uuid import uuid4

import pytest

from app.agent.run_comment import write_comment
from app.ai.client import AIResponse, ToolCall
from app.ai.factory import get_ai_client_dep
from app.db.connection import get_pool
from app.main import app
from app.models.lap import Lap
from app.models.plan import PlannedWorkout
from app.models.run import Run
from tests.test_run_detail import AUTO_LAPS, INTERVAL_LAPS, SEGMENTS, detail, plan_workout, upload

PROFILE = {"max_hr": 190, "resting_hr": 50}
NO_LABELS = (None, None, None)


class CommentAI:
    """Answers each comment_run call with the next scripted comment (or "Nhận xét N"), and the labels asked for."""

    def __init__(self, *comments, pace="on_target"):
        self.comments = list(comments)
        self.pace = pace
        self.calls: list[tuple[list[dict], list[dict]]] = []

    async def generate(self, messages, tools=None, response_format=None) -> AIResponse:
        self.calls.append((messages, tools))
        asked = tools[0]["parameters"]["properties"]
        answer = {"comment": self.comments.pop(0) if self.comments else f"Nhận xét {len(self.calls)}"}
        values = {"pace_adherence": self.pace, "hr_adherence": "on_target", "load_adherence": "underloaded"}
        answer.update({k: v for k, v in values.items() if k in asked})
        return AIResponse(content="", tool_calls=[ToolCall(name=tools[0]["name"], arguments=answer)])

    @property
    def prompt(self) -> str:
        return "\n".join(m["content"] for m in self.calls[-1][0])

    @property
    def data(self) -> str:
        """The run's figures, without the standing instructions."""
        return self.calls[-1][0][1]["content"]

    @property
    def asked(self) -> set[str]:
        return set(self.calls[-1][1][0]["parameters"]["properties"])


def use(ai):
    app.dependency_overrides[get_ai_client_dep] = lambda: ai
    return ai


async def comment(client, run_id):
    resp = await client.post(f"/runs/{run_id}/comment")
    assert resp.status_code == 200, resp.text
    return resp.json()


def labels(body):
    match = body["match"]
    return tuple(match[k] for k in ("paceAdherence", "hrAdherence", "loadAdherence")) if match else NO_LABELS


async def test_a_matched_run_gets_comment_and_labels_from_one_call_and_keeps_them(client, seeded_plan):
    ai = use(CommentAI("Các rep **đều**."))
    await client.put("/profile", json=PROFILE)
    await plan_workout(seeded_plan)
    run_id = await upload(client, INTERVAL_LAPS)
    assert ai.calls == []

    body = await comment(client, run_id)
    assert body["comment"] == "Các rep **đều**."
    assert labels(body) == ("on_target", "on_target", "underloaded")
    assert ai.asked == {"comment", "pace_adherence", "hr_adherence", "load_adherence"}

    assert (await detail(client, run_id))["comment"] == body["comment"]
    (listed,) = (await client.get("/runs")).json()["runs"]
    assert listed["commented"] is True and listed["match"]["paceAdherence"] == "on_target"
    assert len(ai.calls) == 1


async def test_asking_again_replaces_the_comment_and_the_labels(client, seeded_plan):
    await plan_workout(seeded_plan)
    run_id = await upload(client, INTERVAL_LAPS)
    use(CommentAI("lần một"))
    await comment(client, run_id)
    use(CommentAI("lần hai", pace="too_slow"))

    body = await comment(client, run_id)
    assert (body["comment"], body["match"]["paceAdherence"]) == ("lần hai", "too_slow")
    assert (await detail(client, run_id))["comment"] == "lần hai"


async def test_a_run_from_before_the_plan_gets_a_comment_only(client, seeded_plan):
    ai = use(CommentAI("Buổi chạy ổn."))
    run_id = await upload(client, [(5000, 1800, 140)], day=date.today() - timedelta(days=400))
    body = await comment(client, run_id)
    assert (body["comment"], body["match"], body["planned"]) == ("Buổi chạy ổn.", None, None)
    assert ai.asked == {"comment"}


async def test_a_run_without_a_plan_gets_a_comment_only(client, runner_id):
    ai = use(CommentAI("Buổi chạy ổn."))
    run_id = await upload(client, [(5000, 1800, 140)], day=date.today() - timedelta(days=400))

    body = await comment(client, run_id)
    assert (body["comment"], body["match"], body["planned"]) == ("Buổi chạy ổn.", None, None)
    assert ai.asked == {"comment"}


async def test_a_run_labelled_before_comments_existed_can_be_commented(client, seeded_plan):
    run_id = await upload(client, [(8000, 2900, 140)])
    async with get_pool().connection() as conn:
        await conn.execute("UPDATE activity_analyses SET pace_adherence = 'too_fast', hr_adherence = 'on_target',"
                           " load_adherence = 'on_target' WHERE run_id = %s", (run_id,))
    body = await detail(client, run_id)
    assert body["comment"] is None and body["match"]["paceAdherence"] == "too_fast"

    use(CommentAI("mới"))
    body = await comment(client, run_id)
    assert (body["comment"], body["match"]["paceAdherence"]) == ("mới", "on_target")


class _Broken:
    async def generate(self, messages, tools=None, response_format=None):
        raise RuntimeError("model down")


class _Answers:
    def __init__(self, arguments):
        self.arguments = arguments

    async def generate(self, messages, tools=None, response_format=None):
        calls = [] if self.arguments is None else [ToolCall(name=tools[0]["name"], arguments=self.arguments)]
        return AIResponse(content="", tool_calls=calls)


FAILURES = [
    _Broken(),
    _Answers(None),
    _Answers({"comment": "  ", "pace_adherence": "on_target", "hr_adherence": "on_target", "load_adherence": "on_target"}),
    _Answers({"comment": "x", "pace_adherence": "fine", "hr_adherence": "on_target", "load_adherence": "on_target"}),
    _Answers({"comment": "x"}),
]


async def test_a_failed_call_leaves_the_run_and_an_earlier_comment_unchanged(client, seeded_plan):
    await plan_workout(seeded_plan)
    run_id = await upload(client, INTERVAL_LAPS)

    async def failing():
        before = await detail(client, run_id)
        for broken in FAILURES:
            use(broken)
            resp = await client.post(f"/runs/{run_id}/comment")
            assert (resp.status_code, resp.json()["detail"]) == (502, "comment_failed")
            assert await detail(client, run_id) == before

    await failing()
    use(CommentAI("giữ lại"))
    await comment(client, run_id)
    await failing()


async def test_pace_is_judged_on_the_reps_when_they_are_identified(client, seeded_plan):
    ai = use(CommentAI())
    await plan_workout(seeded_plan)
    await comment(client, await upload(client, INTERVAL_LAPS))

    assert "pace_adherence" in ai.asked
    assert "rep 1: 0.80 km in 216 s, 4:30/km; I target 4:42/km, 12 s/km faster" in ai.data
    assert "judge pace_adherence from the reps against their targets" in ai.data


async def test_pace_is_judged_on_the_whole_run_when_nothing_fast_was_planned(client, seeded_plan):
    ai = use(CommentAI())
    await plan_workout(seeded_plan, "easy", [{"intensity": "E", "km": 8}], 8)
    await comment(client, await upload(client, AUTO_LAPS))

    assert "pace_adherence" in ai.asked
    assert "judge pace_adherence on the whole run" in ai.data
    assert "reps" not in ai.data.split("LAPS", 1)[1].split("HOW TO JUDGE", 1)[0]
    assert "lap 2: 1.00 km in 300 s, 5:00/km" in ai.data


async def test_pace_is_not_judged_when_the_planned_reps_cannot_be_identified(client, seeded_plan):
    ai = use(CommentAI())
    await plan_workout(seeded_plan)
    body = await comment(client, await upload(client, AUTO_LAPS))

    assert "pace_adherence" not in ai.asked
    assert labels(body) == ("unavailable", None, "underloaded")  # no profile: no heart-rate label
    assert "lap 2: 1.00 km in 300 s, 5:00/km" in ai.data  # still given the Laps
    assert "rep 1" not in ai.data and "target 4:42" not in ai.data
    assert "give no rep figures" in ai.data


def _assert_reps_listed_but_pace_not_judged(ai):
    assert "pace_adherence" not in ai.asked
    assert "rep 1: 0.80 km in 216 s, 4:30/km" in ai.data
    judged = ai.data.split("HOW TO JUDGE PACE", 1)[1]
    assert "no target pace" in judged
    assert "cannot be identified" not in judged
    assert "rep figures" not in judged and "call no lap a rep" not in judged


async def test_reps_of_a_quality_workout_without_segments_are_still_reps(client, seeded_plan):
    ai = use(CommentAI())
    await plan_workout(seeded_plan, segments=None)
    body = await comment(client, await upload(client, INTERVAL_LAPS))

    assert body["match"]["paceAdherence"] == "unavailable"
    _assert_reps_listed_but_pace_not_judged(ai)


async def test_reps_without_a_vdot_are_still_reps():
    # A stored Goal always has a VDOT, so this goes in through the agent rather than the API.
    ai = CommentAI()
    run = Run(id=1, day=date(2026, 3, 1), distance_m=6800, moving_s=2368)
    laps = [Lap(distance_m=m, moving_s=s, elapsed_s=s, average_heartrate=hr) for m, s, hr in INTERVAL_LAPS]
    planned = PlannedWorkout(
        id=uuid4(), date=run.day, workout_type="interval", distance_km=6.8, pace_zone="Z4", week_number=1,
        phase="base", segments=SEGMENTS,
    )
    _, labels = await write_comment(ai, run, laps, planned, None, None, None)

    assert labels["pace_adherence"] == "unavailable"
    _assert_reps_listed_but_pace_not_judged(ai)


async def test_no_rep_figures_are_asked_for_when_no_lap_stands_out_as_a_rep(client, seeded_plan):
    ai = use(CommentAI())
    await plan_workout(seeded_plan)
    await comment(client, await upload(client, [(2000, 760, 135), (3000, 1140, 138)]))

    assert "pace_adherence" not in ai.asked
    assert "give no rep figures" in ai.data.split("HOW TO JUDGE PACE", 1)[1]


def _interval(warm_up_seconds, warm_up=True):
    laps = list(INTERVAL_LAPS)
    laps[0] = (2000, warm_up_seconds, 135)
    return laps if warm_up else laps[1:]


FASTER_THAN_EASY = "faster than the fast end of E pace"
NO_WARM_UP = "no warm-up before the first rep"


@pytest.mark.parametrize("laps, flagged, unflagged", [
    (_interval(760), [], [FASTER_THAN_EASY, NO_WARM_UP]),  # 6:20 /km: slow is fine
    (_interval(580), [FASTER_THAN_EASY], [NO_WARM_UP]),  # 4:50 /km, E starts at 5:30 or so
    (_interval(0, warm_up=False), [NO_WARM_UP], [FASTER_THAN_EASY]),
])
async def test_the_coach_is_told_what_it_may_say_about_warm_up_and_recoveries(
    client, seeded_plan, laps, flagged, unflagged,
):
    ai = use(CommentAI())
    await plan_workout(seeded_plan)
    await comment(client, await upload(client, laps))

    for text in flagged:
        assert text in ai.data
    for text in unflagged:
        assert text not in ai.data
    assert "Never criticise a slow warm-up, recovery or cool-down" in ai.prompt


async def test_an_invented_pace_costs_one_correction_call(client, seeded_plan):
    ai = use(CommentAI("Lần sau chạy 3:05/km.", "Các rep đạt 4:30/km."))
    await plan_workout(seeded_plan)
    body = await comment(client, await upload(client, INTERVAL_LAPS))

    assert body["comment"] == "Các rep đạt 4:30/km."
    assert len(ai.calls) == 2 and "3:05/km" in ai.calls[1][0][-1]["content"]


async def test_a_pace_that_stays_is_stored_with_the_warning(client, seeded_plan):
    ai = use(CommentAI("Chạy 3:05/km.", "Vẫn 3:05/km."))
    await plan_workout(seeded_plan)
    body = await comment(client, await upload(client, INTERVAL_LAPS))

    assert len(ai.calls) == 2
    assert body["comment"].startswith("Vẫn 3:05/km.\n\n⚠️")


async def test_an_unknown_run_is_a_404(client, runner_id):
    use(CommentAI())
    assert (await client.post("/runs/999999/comment")).status_code == 404
