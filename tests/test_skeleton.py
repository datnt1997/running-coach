"""Skeleton generator (#77): week-level arc of a Plan, pure Python."""
from datetime import date, timedelta

import pytest

from app.agent.skeleton import RACE_KM, build_skeleton
from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from tests.availability import week_with_days

TODAY = date(2026, 1, 5)


def skeleton(weeks_to_race=16, distance="half_marathon", weekly_km=30, longest=12, vdot=45.0, availability=None, recent_peak=None, proven=None):
    return build_skeleton(
        distance=distance,
        race_date=TODAY + timedelta(weeks=weeks_to_race),
        vdot=vdot,
        weekly_availability=availability or week_with_days(4),
        weekly_km=weekly_km,
        longest_run_km=longest,
        today=TODAY,
        recent_peak_km=recent_peak,
        proven_long_run_km=proven,
    )


def test_one_row_per_week_ending_with_the_race_week():
    rows = skeleton(16)
    assert [r.week_number for r in rows] == list(range(1, 18))  # race falls in week 17
    assert rows[-1].kind == "race"
    assert [r.kind for r in rows].count("race") == 1


def test_week_one_is_the_current_weekly_distance():
    assert skeleton(16, weekly_km=33, longest=12)[0].weekly_volume_km == 33


def build_volumes(rows):
    return [r.weekly_volume_km for r in rows if r.kind == "build"]


def test_half_marathon_above_the_recent_peak_holds_4_weeks_then_rises_1_6_km_per_weekly_run():
    rows = skeleton(16, weekly_km=30)  # 4 runs a week: steps of 6.4 km
    assert build_volumes(rows)[:9] == [30, 30, 30, 30, 36.4, 36.4, 36.4, 36.4, 42.8]


def test_full_marathon_above_the_recent_peak_holds_3_build_weeks():
    rows = skeleton(16, distance="full_marathon", weekly_km=30)
    assert build_volumes(rows)[:7] == [30, 30, 30, 36.4, 36.4, 36.4, 42.8]


def test_half_marathon_has_no_cutback_weeks():
    assert {r.kind for r in skeleton(20)} == {"build", "race"}


def test_up_to_the_recent_peak_volume_returns_10_percent_a_week_then_is_held():
    rows = skeleton(16, weekly_km=40, recent_peak=46)
    assert build_volumes(rows)[:7] == [40, 44, 46, 46, 46, 46, 52.4]


def test_the_users_7_week_half_marathon_plan():
    avail = week_with_days(7)
    rows = skeleton(6, weekly_km=55, longest=21, recent_peak=70, availability=avail)
    assert [r.weekly_volume_km for r in rows] == [55, 60.5, 65, 65, 65, 65, 50.3]  # race week: 29.2 km of runs + the 21.1 km race


def test_one_step_is_at_most_16_km():
    avail = week_with_days(7)
    for d in avail:
        d["slots"] = 2  # 14 runs a week would be 22.4 km
    rows = skeleton(16, distance="full_marathon", weekly_km=50, availability=avail)
    assert build_volumes(rows)[2:4] == [50, 66]


def test_full_marathon_cutbacks_come_every_3rd_or_4th_week_and_drop_volume():
    rows = skeleton(20, distance="full_marathon")
    cut = [r.week_number for r in rows if r.kind == "cutback"]
    assert cut, "a 20-week plan needs cutbacks"
    gaps = [b - a for a, b in zip([0] + cut, cut)]
    assert all(g in (3, 4) for g in gaps), gaps
    by_week = {r.week_number: r for r in rows}
    for w in cut:
        assert by_week[w].weekly_volume_km < by_week[w - 1].weekly_volume_km


@pytest.mark.parametrize("distance,taper_weeks", [("half_marathon", 0), ("full_marathon", 3)])
def test_taper_reaches_the_race_date(distance, taper_weeks):
    rows = skeleton(16, distance=distance)
    tail = rows[-(taper_weeks + 1):-1]
    assert sum(r.kind == "taper" for r in rows) == taper_weeks
    assert [r.kind for r in tail] == ["taper"] * taper_weeks
    race_week_runs = rows[-1].weekly_volume_km - RACE_KM[distance]  # the race week also holds the race itself
    vols = [r.weekly_volume_km for r in tail] + [race_week_runs]
    assert vols == sorted(vols, reverse=True) and len(set(vols)) == len(vols)
    peak = max(r.weekly_volume_km for r in rows if r.kind != "race")
    assert (tail[0].weekly_volume_km if tail else race_week_runs) <= 0.85 * peak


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
    # the race week holds the race itself on top of the runs around it, so it is not counted here
    assert max(r.weekly_volume_km for r in rows if r.kind != "race") <= 24
    # a runner already above what the days hold is not pushed higher
    rows = skeleton(10, weekly_km=40, longest=15, availability=avail)
    assert max(r.weekly_volume_km for r in rows if r.kind != "race") <= 24


def test_long_run_limit_uses_the_shared_rule_and_phases_advance():
    rows = skeleton(16, vdot=45.0)
    pace = long_run_pace_sec_per_km(45.0)
    for r in rows:
        runs_km = r.weekly_volume_km - RACE_KM["half_marathon"] if r.kind == "race" else r.weekly_volume_km
        assert r.long_run_limit_km == long_run_limit_km(runs_km, pace, "half_marathon")
    phases = [r.phase for r in rows]
    assert phases == sorted(phases) and phases[0] == 1 and phases[-1] == 4


def test_a_runner_at_zero_km_gets_a_small_positive_start():
    rows = skeleton(12, weekly_km=0, longest=0)
    assert 0 < rows[0].weekly_volume_km <= 11


@pytest.mark.parametrize("distance,weeks_to_race", [
    ("full_marathon", 0), ("full_marathon", 1), ("full_marathon", 2), ("full_marathon", 3),
    ("half_marathon", 0), ("half_marathon", 1), ("half_marathon", 0),
])
def test_never_more_rows_than_weeks_to_the_race(distance, weeks_to_race):
    rows = skeleton(weeks_to_race, distance=distance)
    assert len(rows) == weeks_to_race + 1  # the last week holds the race date
    assert [r.week_number for r in rows] == list(range(1, weeks_to_race + 2))
    assert rows[-1].kind == "race" and [r.kind for r in rows].count("race") == 1


AVAILABILITY_3KM_DAYS = [
    {"day": d, "slots": 1, "maxKm": m, "qualityAllowed": True}
    for d, m in [("Mon", 3.0), ("Tue", 3.0), ("Wed", 10.0), ("Thu", 3.0), ("Fri", 3.0), ("Sat", None), ("Sun", None)]
]


def test_volume_never_exceeds_what_the_days_and_the_long_run_limit_hold():
    rows = skeleton(6, vdot=40.2, weekly_km=55, longest=21, availability=AVAILABILITY_3KM_DAYS)
    pace = long_run_pace_sec_per_km(40.2)
    for r in rows:
        limit = long_run_limit_km(r.weekly_volume_km, pace, "half_marathon")
        held = sum(min(d["maxKm"] or 99, limit) for d in AVAILABILITY_3KM_DAYS)
        assert held + 0.1 >= r.weekly_volume_km
    assert rows[0].weekly_volume_km < 55  # 12 km on the short days + 3 runs at 25% cannot hold 55


def test_a_runner_who_has_run_21_km_keeps_a_long_run_that_holds_the_full_week():
    rows = skeleton(6, vdot=40.2, weekly_km=55, longest=21, availability=AVAILABILITY_3KM_DAYS, proven=21)
    assert rows[0].weekly_volume_km == 55  # a 19 km long run (35% of 55) plus the short days holds it
    assert rows[0].long_run_limit_km > long_run_limit_km(55, long_run_pace_sec_per_km(40.2), "half_marathon")


def test_a_runner_at_48_km_on_5_days_skips_phase_one_and_phase_one_is_shortest_otherwise():
    qualified = skeleton(6, weekly_km=55, longest=21, availability=week_with_days(7))
    assert 1 not in {r.phase for r in qualified}
    assert [r.phase for r in qualified] == [2, 2, 2, 3, 3, 3, 4]
    novice = skeleton(8, weekly_km=30, longest=12, availability=week_with_days(4))
    counts = [[r.phase for r in novice].count(p) for p in (1, 2, 3)]
    assert counts[0] <= counts[1] <= counts[2] and counts[0] > 0


def test_race_week_volume_includes_the_race_and_its_limit_leaves_it_out():
    rows = skeleton(6, weekly_km=55, longest=21, recent_peak=70, availability=week_with_days(7))
    race = rows[-1]
    assert race.weekly_volume_km == 50.3
    assert race.long_run_limit_km == long_run_limit_km(29.2, long_run_pace_sec_per_km(45.0), "half_marathon")  # 29.2 km of other runs
