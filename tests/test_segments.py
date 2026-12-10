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
    assert set(seg["properties"]) == {"intensity", "km"}
    assert not {"strides_reps", "strides_seconds", "strides_recovery"} & set(props)
