"""Intensity segments and strides of a Planned workout (#66): what is accepted and what is fixed in code."""
import pytest

from app.ai.tools import PROPOSE_PLAN_EDIT_TOOL, TOOLS
from app.segments import STRIDES_RECOVERY_SECONDS, STRIDES_REPS, STRIDES_SECONDS, parse_segments, strides_text


def test_segments_are_kept_as_given_when_they_add_up_to_the_distance():
    raw = [{"intensity": "E", "km": 2}, {"intensity": "T", "km": 6}]
    assert parse_segments(raw, 8) == [{"intensity": "E", "km": 2.0}, {"intensity": "T", "km": 6.0}]


def test_segments_may_be_off_by_a_small_rounding_amount():
    assert parse_segments([{"intensity": "E", "km": 2.04}, {"intensity": "T", "km": 6}], 8)


def test_segments_that_do_not_add_up_are_rejected():
    with pytest.raises(ValueError, match="add up"):
        parse_segments([{"intensity": "E", "km": 2}, {"intensity": "T", "km": 4}], 8)


@pytest.mark.parametrize("bad", [
    [{"intensity": "Z", "km": 8}],
    [{"intensity": "T", "km": 0}],
    [{"intensity": "T", "km": -1}, {"intensity": "E", "km": 9}],
    [{"intensity": "T"}],
    ["T"],
    "T 8",
])
def test_a_malformed_segment_is_rejected(bad):
    with pytest.raises(ValueError):
        parse_segments(bad, 8)


def test_no_segments_means_none_given():
    assert parse_segments(None, 8) is None
    assert parse_segments([], 8) is None


def test_intensity_letters_are_case_insensitive():
    assert parse_segments([{"intensity": "t", "km": 5}], 5) == [{"intensity": "T", "km": 5.0}]


def test_strides_are_six_by_twenty_seconds_with_fifty_seconds_recovery():
    assert (STRIDES_REPS, STRIDES_SECONDS, STRIDES_RECOVERY_SECONDS) == (6, 20, 50)
    assert strides_text() == "6 x 20 s strides, 50 s recovery"


def _workout_props(tool):
    week = tool["parameters"]["properties"]["weeks"]["items"]
    return week["properties"]["workouts"]["items"]["properties"]


@pytest.mark.parametrize("tool", [TOOLS[0], PROPOSE_PLAN_EDIT_TOOL], ids=["generate", "edit"])
def test_the_tool_schema_carries_only_a_strides_flag_and_segments(tool):
    props = _workout_props(tool)
    assert props["strides"]["type"] == "boolean"
    assert set(props["strides"]) <= {"type", "description"}
    seg = props["segments"]["items"]
    assert seg["properties"]["intensity"]["enum"] == ["E", "M", "T", "I", "R"]
    assert set(seg["properties"]) == {"intensity", "km", "rest_s", "mode"}
    assert seg["properties"]["mode"]["enum"] == ["jog", "walk", "stand"]
    assert seg["properties"]["rest_s"]["type"] == "integer"
    assert not {"strides_reps", "strides_seconds", "strides_recovery"} & set(props)


# Timed rest between reps (#111)
CRUISE = [
    {"intensity": "E", "km": 2}, {"intensity": "T", "km": 1.6}, {"rest_s": 60}, {"intensity": "T", "km": 1.6},
    {"rest_s": 60}, {"intensity": "T", "km": 1.6}, {"intensity": "E", "km": 1.2},
]


def test_a_timed_rest_adds_no_km_to_the_sum():
    assert parse_segments(CRUISE, 8)[2] == {"rest_s": 60}


@pytest.mark.parametrize("bad", [
    {"rest_s": 0}, {"rest_s": -5}, {"rest_s": "x"}, {"rest_s": True}, {"rest_s": 99999},
    {"rest_s": 60, "km": 0.1}, {"rest_s": 60, "intensity": "E"}, {"rest_s": 60, "mode": "run"}, {"rest_s": 60, "mode": ""},
])
def test_a_malformed_rest_is_rejected(bad):
    with pytest.raises(ValueError):
        parse_segments([{"intensity": "T", "km": 8}, bad], 8)


def test_segments_without_rest_still_parse():
    assert parse_segments([{"intensity": "E", "km": 8}], 8) == [{"intensity": "E", "km": 8.0}]


def test_changing_the_rest_changes_the_day():
    from app.agent.validation import day_signature, intensity_reasons

    def day(rest):
        segs = [dict(s) for s in CRUISE]
        segs[2] = {"rest_s": rest}
        return [{"type": "interval", "distanceKm": 8, "paceZone": "Z4", "segments": segs}]

    assert day_signature(day(60)) != day(60) and day_signature(day(60)) == day_signature(day(60))
    assert day_signature(day(60)) != day_signature(day(90))


def test_intensity_limits_ignore_rest():
    from app.agent.validation import intensity_reasons

    assert intensity_reasons({"type": "interval", "segments": CRUISE}, 80, None, week=1, day="Tue") == []


def test_a_rest_segment_round_trips_through_the_plan_model_without_null_fields():
    from app.models.plan import WorkoutSession

    w = WorkoutSession(day="Tue", type="interval", distance_km=8, pace_zone="Z4", segments=CRUISE)
    assert w.model_dump(exclude_none=True)["segments"] == parse_segments(CRUISE, 8)
    assert w.model_dump()["segments"][2] == {"rest_s": 60}


def test_a_rest_mode_is_kept_and_part_of_the_day():
    from app.agent.validation import day_signature

    walk = [{"intensity": "T", "km": 4}, {"rest_s": 60, "mode": "walk"}, {"intensity": "T", "km": 4}]
    assert parse_segments(walk, 8)[1] == {"rest_s": 60, "mode": "walk"}

    def day(mode):
        return [{"type": "tempo", "distanceKm": 8, "paceZone": "Z4", "segments": [{"rest_s": 60, "mode": mode}]}]

    assert day_signature(day("walk")) != day_signature(day("jog"))
    assert day_signature(day("walk")) == day_signature(day("walk"))
