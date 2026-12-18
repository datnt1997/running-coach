"""Python checks the paces in the coach's reply against the ones it was given."""
import pytest

from app.agent.pace_check import goal_pace, unknown_paces

CONTEXT = [
    "TRAINING PACES: E 5:55-6:38/km; T 5:06/km. Goal: half_marathon in 2:00:00",
    "can I hold 4:45/km?",
]


@pytest.mark.parametrize("reply", [
    "Chạy E 5:55-6:38/km.",
    "E 5:55/km đến 6:38/km, rồi T 5:06 /km.",
    "pace 5:06 cho đoạn T",
    "4:45/km là quá nhanh.",
    "Khởi động 10:00 phút, mục tiêu 2:00:00, dậy lúc 5:30.",
])
def test_listed_paces_and_other_times_pass(reply):
    assert unknown_paces(reply, CONTEXT) == []


@pytest.mark.parametrize(("reply", "bad"), [
    ("Chạy T ở 4:58/km.", ["4:58"]),
    ("E 5:55-6:20/km", ["6:20"]),
    ("E 5:40 – 6:38 /km", ["5:40"]),
    ("Giữ pace: 5:15 nhé", ["5:15"]),
    ("5:00 min/km, sau đó 5:00/km và 4:10 phút/km", ["5:00", "4:10"]),
])
def test_a_pace_that_was_not_given_is_reported_once(reply, bad):
    assert unknown_paces(reply, CONTEXT) == bad


def test_goal_pace_is_computed_from_the_goal():
    assert goal_pace({"distance": "half_marathon", "target_time": "2:00:00"}) == "5:41"
    assert goal_pace({"distance": "full_marathon", "target_time": "4:00:00"}) == "5:41"
    assert goal_pace({"distance": "half_marathon", "target_time": "soon"}) is None
    assert goal_pace(None) is None
