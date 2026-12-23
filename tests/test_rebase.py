"""Rebase of the remaining skeleton weeks (#83, ADR 0003): the pure rule."""
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.agent.rebase import (
    ADHERENCE_HIGH, ADHERENCE_LOW, adherence_diverged, completed_detailed_weeks, rebase_reasons, rebase_weeks,
)
from app.agent.skeleton import build_skeleton
from tests.availability import week_with_days

START = date(2026, 1, 5)  # a Monday
RACE = START + timedelta(weeks=16)
AVAIL = week_with_days(4)


def plan_rows(detailed_through=4, vdot=40.0, weekly_km=30):
    sk = build_skeleton(distance="half_marathon", race_date=RACE, vdot=vdot, weekly_availability=AVAIL,
                        weekly_km=weekly_km, longest_run_km=12, today=START)
    return [
        {"week_number": r.week_number, "phase": str(r.phase), "weekly_volume_km": r.weekly_volume_km,
         "long_run_limit_km": r.long_run_limit_km, "kind": r.kind, "detailed": r.week_number <= detailed_through}
        for r in sk
    ]


def rebase(rows, vdot=50.0, weekly_km=30):
    return rebase_weeks(distance="half_marathon", race_date=RACE, vdot=vdot, weekly_availability=AVAIL,
                        weekly_km=weekly_km, longest_run_km=12, weeks=rows, plan_start=START)


def test_only_skeleton_only_weeks_are_returned_and_kinds_are_kept():
    rows = plan_rows(detailed_through=4)
    new = rebase(rows)
    assert [w.week_number for w in new] == [r["week_number"] for r in rows if not r["detailed"]]
    assert [w.kind for w in new] == [r["kind"] for r in rows if not r["detailed"]]


def test_a_higher_vdot_changes_the_long_run_limit_of_the_remaining_weeks_only():
    rows = plan_rows(vdot=40.0)
    old = {r["week_number"]: r for r in rows if not r["detailed"]}
    new = {w.week_number: w for w in rebase(rows, vdot=55.0)}
    # a faster long-run pace allows a longer long run for the same volume cap (150 min rule)
    assert any(new[n].long_run_limit_km != old[n]["long_run_limit_km"] for n in new)


def test_a_lower_starting_load_lowers_the_remaining_volumes_and_the_taper_still_ends_at_the_race():
    rows = plan_rows(detailed_through=4, weekly_km=40)
    new = rebase(rows, weekly_km=20)
    assert new[-1].kind == "race" and new[-1].week_number == len(rows)
    assert max(w.weekly_volume_km for w in new) < max(r["weekly_volume_km"] for r in rows if not r["detailed"])


def test_rebased_volumes_pass_the_rebase_reasons_check():
    rows = plan_rows()
    assert rebase_reasons(rebase(rows), AVAIL, rows, weekly_km=30, longest_run_km=12) == []


def test_a_volume_over_the_weekly_availability_is_refused():
    rows = plan_rows()
    new = rebase(rows)
    new[0] = replace(new[0], weekly_volume_km=500.0)
    codes = [r["code"] for r in rebase_reasons(new, AVAIL, rows, weekly_km=30, longest_run_km=12)]
    assert "over_capacity" in codes


@pytest.mark.parametrize("extra,refused", [(6.4, False), (6.5, True)])  # 4 runs a week x 1.6 km, above the recent peak
def test_a_jump_over_one_step_is_refused(extra, refused):
    rows = plan_rows()
    new = rebase(rows)
    seen = max(30, *(r["weekly_volume_km"] for r in rows if r["detailed"]))
    new[0] = replace(new[0], weekly_volume_km=seen + extra)
    codes = [r["code"] for r in rebase_reasons(new, AVAIL, rows, weekly_km=30, longest_run_km=12)]
    assert ("ramp" in codes) is refused


def test_up_to_the_recent_peak_a_10_percent_step_is_allowed_and_not_more():
    rows = plan_rows()
    new = rebase(rows)
    seen = max(30, *(r["weekly_volume_km"] for r in rows if r["detailed"]))
    for km, refused in ((seen * 1.10, False), (seen * 1.10 + 0.2, True)):
        new[0] = replace(new[0], weekly_volume_km=km)
        reasons = rebase_reasons(new[:1], week_with_days(1), rows, weekly_km=30, longest_run_km=12, recent_peak_km=80)
        assert ("ramp" in [r["code"] for r in reasons]) is refused


def test_completed_detailed_weeks_are_the_last_two_that_ended_before_today():
    rows = plan_rows(detailed_through=6)
    today = START + timedelta(weeks=5, days=2)  # in week 6: weeks 1-5 are over
    assert [w["week_number"] for w in completed_detailed_weeks(rows, START, today)] == [4, 5]


def test_fewer_than_two_completed_weeks_gives_none():
    rows = plan_rows(detailed_through=6)
    assert completed_detailed_weeks(rows, START, START + timedelta(days=9)) == []  # only week 1 is over


def test_an_undetailed_week_does_not_count_as_completed():
    rows = plan_rows(detailed_through=2)
    assert [w["week_number"] for w in completed_detailed_weeks(rows, START, START + timedelta(weeks=9))] == [1, 2]


def planned(a, b):
    return [{"week_number": 1, "weekly_volume_km": a}, {"week_number": 2, "weekly_volume_km": b}]


def test_adherence_thresholds():
    assert (ADHERENCE_LOW, ADHERENCE_HIGH) == (0.75, 1.15)
    weeks = planned(40, 40)  # 80 km planned
    assert adherence_diverged(weeks, 59.9)[0] is True    # 74.9%
    assert adherence_diverged(weeks, 60.0)[0] is False   # exactly 75%
    assert adherence_diverged(weeks, 92.0)[0] is False   # exactly 115%
    assert adherence_diverged(weeks, 92.1)[0] is True


def test_adherence_is_measured_over_both_weeks_together_not_each():
    assert adherence_diverged(planned(40, 40), 40 + 40)[0] is False
    ok, ratio = adherence_diverged(planned(40, 40), 80 * 0.5)
    assert ok and ratio == 0.5
