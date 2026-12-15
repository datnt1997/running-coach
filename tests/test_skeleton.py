"""Skeleton generator (#77): week-level arc of a Plan, pure Python."""
from datetime import date, timedelta

import pytest

from app.agent.skeleton import build_skeleton
from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from tests.availability import week_with_days

TODAY = date(2026, 1, 5)


def skeleton(weeks_to_race=16, distance="half_marathon", weekly_km=30, longest=12, vdot=45.0, availability=None):
    return build_skeleton(
        distance=distance,
        race_date=TODAY + timedelta(weeks=weeks_to_race),
        vdot=vdot,
        weekly_availability=availability or week_with_days(4),
        weekly_km=weekly_km,
        longest_run_km=longest,
        today=TODAY,
    )


def test_one_row_per_week_ending_with_the_race_week():
    rows = skeleton(16)
    assert [r.week_number for r in rows] == list(range(1, 18))  # race falls in week 17
    assert rows[-1].kind == "race"
    assert [r.kind for r in rows].count("race") == 1


def test_volume_never_rises_more_than_10_percent_over_the_load_so_far():
    rows = skeleton(20, weekly_km=25)
    seen = 25.0
    for r in rows:
        assert r.weekly_volume_km <= seen * 1.10 + 1e-9, r
        seen = max(seen, r.weekly_volume_km)


def test_cutbacks_come_every_3rd_or_4th_week_and_drop_volume():
    rows = skeleton(20)
    cut = [r.week_number for r in rows if r.kind == "cutback"]
    assert cut, "a 20-week plan needs cutbacks"
    gaps = [b - a for a, b in zip([0] + cut, cut)]
    assert all(g in (3, 4) for g in gaps), gaps
    by_week = {r.week_number: r for r in rows}
    for w in cut:
        assert by_week[w].weekly_volume_km < by_week[w - 1].weekly_volume_km


@pytest.mark.parametrize("distance,taper_weeks", [("half_marathon", 2), ("full_marathon", 3)])
def test_taper_reaches_the_race_date(distance, taper_weeks):
    rows = skeleton(16, distance=distance)
    tail = rows[-(taper_weeks + 1):-1]
    assert [r.kind for r in tail] == ["taper"] * taper_weeks
    vols = [r.weekly_volume_km for r in tail] + [rows[-1].weekly_volume_km]
    assert vols == sorted(vols, reverse=True) and len(set(vols)) == len(vols)
    peak = max(r.weekly_volume_km for r in rows)
    assert tail[0].weekly_volume_km <= 0.85 * peak


def test_shortest_plan_still_works():
    rows = skeleton(6, weekly_km=20, longest=8)
    assert len(rows) == 7
    assert rows[-1].kind == "race"
    assert all(r.weekly_volume_km > 0 for r in rows)
    assert [r.week_number for r in rows] == list(range(1, 8))


def test_volume_stays_within_what_weekly_availability_can_hold():
    avail = week_with_days(3)
    for d in avail:
        if d["slots"]:
            d["maxKm"] = 8
    rows = skeleton(20, weekly_km=15, longest=8, availability=avail)
    assert max(r.weekly_volume_km for r in rows) <= 24
    # a runner already above what the days hold is not pushed higher
    rows = skeleton(10, weekly_km=40, longest=15, availability=avail)
    assert max(r.weekly_volume_km for r in rows) <= 24


def test_long_run_limit_uses_the_shared_rule_and_phases_advance():
    rows = skeleton(16, vdot=45.0)
    pace = long_run_pace_sec_per_km(45.0)
    for r in rows:
        assert r.long_run_limit_km == long_run_limit_km(r.weekly_volume_km, pace)
    phases = [r.phase for r in rows]
    assert phases == sorted(phases) and phases[0] == 1 and phases[-1] == 4


def test_a_runner_at_zero_km_gets_a_small_positive_start():
    rows = skeleton(12, weekly_km=0, longest=0)
    assert 0 < rows[0].weekly_volume_km <= 11


@pytest.mark.parametrize("distance,weeks_to_race", [
    ("full_marathon", 0), ("full_marathon", 1), ("full_marathon", 2), ("full_marathon", 3),
    ("half_marathon", 0), ("half_marathon", 1), ("half_marathon", 2),
])
def test_never_more_rows_than_weeks_to_the_race(distance, weeks_to_race):
    rows = skeleton(weeks_to_race, distance=distance)
    assert len(rows) == weeks_to_race + 1  # the last week holds the race date
    assert [r.week_number for r in rows] == list(range(1, weeks_to_race + 2))
    assert rows[-1].kind == "race" and [r.kind for r in rows].count("race") == 1
