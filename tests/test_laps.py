"""Labeling a run's laps as warm-up, work bouts, recoveries and cool-down (app/agent/laps.py)."""

import re

import pytest

from app.agent.laps import analyze_laps, laps_text
from app.agent.pace_check import unknown_paces
from app.models.lap import Lap

# Seconds per km, written out so the expected differences below are worked by hand.
PACES = {"easy_fast": 320, "easy_slow": 360, "marathon": 290, "threshold": 275, "interval": 255, "repetition": 235}


def lap(distance_m, moving_s, elapsed_s=None, hr=None):
    return Lap(distance_m=distance_m, moving_s=moving_s, elapsed_s=elapsed_s or moving_s, average_heartrate=hr)


def seg(intensity, km):
    return {"intensity": intensity, "km": km}


THREE_REPS = [seg("E", 2), seg("I", 1), seg("E", 0.4), seg("I", 1), seg("E", 0.4), seg("I", 1), seg("E", 1)]
THREE_REPS_RUN = [
    lap(2000, 700),          # warm-up
    lap(1000, 250, hr=170),
    lap(400, 180),
    lap(1000, 260, hr=174),
    lap(400, 182),
    lap(1000, 255, hr=176),
    lap(1000, 390),          # cool-down
]


def labels(analysis):
    return [p.label for p in analysis.parts]


def test_a_structured_interval_run_is_labeled_and_each_rep_compared_with_its_target():
    a = analyze_laps(THREE_REPS_RUN, THREE_REPS, PACES)

    assert a.status == "ok"
    assert labels(a) == ["warm-up", "work", "recovery", "work", "recovery", "work", "cool-down"]
    assert [(r.pace, r.target, r.diff) for r in a.reps] == [(250, 255, -5), (260, 255, 5), (255, 255, 0)]
    assert (a.planned_reps, a.found_reps) == (3, 3)
    assert (a.total.km, a.total.moving_s, a.total.pace) == (6.8, 2217, 326)
    assert a.total.average_heartrate is not None


def test_auto_lap_splitting_a_tempo_bout_is_joined_back():
    run = [lap(2000, 700), lap(1000, 272), lap(1000, 278), lap(1000, 275), lap(2000, 720)]
    a = analyze_laps(run, [seg("E", 2), seg("T", 3), seg("E", 2)], PACES)

    assert labels(a) == ["warm-up", "work", "cool-down"]
    [bout] = a.reps
    assert (bout.km, bout.moving_s, bout.pace, bout.laps, bout.diff) == (3.0, 825, 275, 3, 0)


def test_reps_stay_apart_when_a_paused_watch_left_no_recovery_lap():
    run = [lap(2000, 700), lap(1000, 250, elapsed_s=340), lap(1000, 252, elapsed_s=345), lap(1000, 254), lap(1000, 390)]
    a = analyze_laps(run, THREE_REPS, PACES)

    assert [r.moving_s for r in a.reps] == [250, 252, 254]


def test_a_missed_or_cut_short_rep_keeps_the_targets_on_the_right_bouts():
    segments = [seg("E", 2), seg("T", 3), seg("E", 1), seg("R", 0.4), seg("E", 0.4), seg("R", 0.4), seg("E", 1)]
    run = [lap(2000, 700), lap(400, 94), lap(400, 200), lap(400, 95), lap(1000, 390)]  # the tempo was skipped
    a = analyze_laps(run, segments, PACES)

    assert [(r.intensity, r.target) for r in a.reps] == [("R", 235), ("R", 235)]
    assert (a.planned_reps, a.found_reps) == (3, 2)


@pytest.mark.parametrize("segments, paces", [
    (None, PACES),
    (THREE_REPS, None),
    (None, None),
])
def test_without_segments_or_paces_clearly_faster_laps_are_the_reps(segments, paces):
    a = analyze_laps(THREE_REPS_RUN, segments, paces)

    assert labels(a) == ["warm-up", "work", "recovery", "work", "recovery", "work", "cool-down"]
    assert [r.pace for r in a.reps] == [250, 260, 255]
    assert [r.target for r in a.reps] == [None, None, None]
    assert a.planned_reps == (3 if segments else 0)


def test_walking_recoveries_do_not_turn_the_warm_up_into_work():
    run = [lap(2000, 700), lap(1000, 250), lap(200, 130), lap(1000, 255), lap(2000, 720)]
    a = analyze_laps(run)

    assert labels(a) == ["warm-up", "work", "recovery", "work", "cool-down"]


def test_without_segments_auto_lap_splitting_a_bout_counts_it_once():
    run = [lap(2000, 700), lap(1000, 272), lap(1000, 278), lap(2000, 720)]
    a = analyze_laps(run)

    assert labels(a) == ["warm-up", "work", "cool-down"]


def test_laps_at_much_the_same_pace_show_no_structure():
    run = [lap(1500, 500), lap(2500, 850), lap(1200, 395)]
    a = analyze_laps(run, None, PACES)

    assert a.status == "no_structure"
    assert labels(a) == ["lap", "lap", "lap"]
    assert a.reps == []


def test_planned_reps_nobody_ran_fast_enough_for_show_no_structure():
    run = [lap(1500, 500), lap(2500, 850), lap(1200, 395)]
    a = analyze_laps(run, THREE_REPS, PACES)

    assert a.status == "no_structure"
    assert (a.planned_reps, a.found_reps) == (3, 0)


@pytest.mark.parametrize("run", [
    [],
    [lap(8200, 2460)],
    # auto-lap every km through 400 m repeats
    [lap(1000, 330), lap(1000, 282), lap(1000, 285), lap(1000, 280), lap(1000, 330), lap(350, 120)],
    # auto-lap every mile
    [lap(1609, 500), lap(1609, 505), lap(1609, 498), lap(700, 220)],
    # the lap button pressed only around the whole set
    [lap(2000, 700), lap(4200, 1150), lap(1000, 390)],
])
def test_a_watch_with_no_lap_per_rep_gives_no_reps(run):
    a = analyze_laps(run, [seg("E", 2), seg("I", 0.4), seg("E", 0.4), seg("I", 0.4), seg("E", 1)], PACES)

    assert a.status == "no_lap_per_rep"
    assert a.reps == []
    assert a.parts == []
    assert a.total.moving_s == sum(x.moving_s for x in run)


def test_km_reps_under_km_auto_lap_still_count_when_work_and_easy_alternate():
    run = [lap(1000, 350), lap(1000, 250), lap(1000, 390), lap(1000, 252), lap(1000, 392), lap(300, 120)]
    segments = [seg("E", 1), seg("I", 1), seg("E", 1), seg("I", 1), seg("E", 1.3)]

    assert [r.moving_s for r in analyze_laps(run, segments, PACES).reps] == [250, 252]
    assert [r.moving_s for r in analyze_laps(run).reps] == [250, 252]


def test_the_text_gives_every_figure_the_coach_may_quote():
    text = laps_text(analyze_laps(THREE_REPS_RUN, THREE_REPS, PACES))

    assert "planned 3 reps, found 3" in text
    assert "- rep 1: 1.00 km in 250 s, 4:10/km; I target 4:15/km, 5 s/km faster; HR 170" in text
    assert "- rep 2: 1.00 km in 260 s, 4:20/km; I target 4:15/km, 5 s/km slower; HR 174" in text
    assert "- rep 3: 1.00 km in 255 s, 4:15/km; I target 4:15/km, on target; HR 176" in text
    assert "- warm-up: 2.00 km in 11 phút 40 giây, 5:50/km" in text
    assert "I reps: 3, average 4:15/km, fastest rep 1 at 4:10/km, slowest rep 2 at 4:20/km, spread 10 s/km" in text
    assert "Whole session: 6.80 km in 36 phút 57 giây, 5:26/km" in text


def test_every_quoted_pace_passes_the_pace_check_and_no_duration_looks_like_one():
    run = [lap(2000, 700), lap(1000, 250, elapsed_s=295), lap(400, 180), lap(1000, 262), lap(1000, 390)]
    text = laps_text(analyze_laps(run, THREE_REPS, PACES))
    reply = "Rep 1 đạt 4:10/km, trung bình 4:16/km, chậm nhất 4:22/km; mục tiêu 4:15/km."

    assert unknown_paces(reply, [text]) == []
    assert "elapsed 295 s" in text
    assert not re.search(r"\d:\d\d(?!/km)", text)


def test_the_text_says_per_rep_data_is_unavailable_and_gives_only_the_session():
    text = laps_text(analyze_laps([lap(8200, 2460)], THREE_REPS, PACES))

    assert "Per-rep data is unavailable" in text
    assert "never estimate" in text
    assert "Whole session: 8.20 km in 41 phút 0 giây, 5:00/km" in text
    assert "rep 1" not in text


def test_laps_with_no_structure_are_listed_as_recorded():
    text = laps_text(analyze_laps([lap(1500, 500), lap(2500, 850)], None, PACES))

    assert "No work and recovery structure detected" in text
    assert "- lap 2: 2.50 km in 14 phút 10 giây, 5:40/km" in text


def test_a_long_session_keeps_the_work_bouts_within_the_line_cap():
    run = [lap(2000, 700)] + [x for _ in range(30) for x in (lap(400, 95), lap(200, 80))]
    text = laps_text(analyze_laps(run, None, PACES), max_lines=40)
    lines = [line for line in text.splitlines() if line.startswith("- ")]

    assert len(lines) <= 40
    assert sum(line.startswith("- rep ") for line in lines) == 30
    assert "31 warm-up, recovery and cool-down lines left out" in text
    assert "rep 30" in text

    tight = laps_text(analyze_laps(run, None, PACES), max_lines=10)
    assert sum(line.startswith("- rep ") for line in tight.splitlines()) == 10
    assert "reps 11-30 left out" in tight


def test_without_a_plan_the_text_offers_no_target():
    text = laps_text(analyze_laps(THREE_REPS_RUN))

    assert "There are no target paces" in text
    assert "target 4" not in text


FOUR_KM_REPS = [seg("E", 2)] + [seg("I", 1), seg("E", 0.4)] * 4


def test_km_auto_laps_that_cannot_line_up_with_the_planned_reps_give_no_reps():
    # 400 m jogs shift every later kilometre off the reps, so these paces are blends of rep and jog.
    run = [lap(1000, 350), lap(1000, 350), lap(1000, 255), lap(1000, 280), lap(1000, 282),
           lap(1000, 284), lap(1000, 283), lap(600, 210)]
    a = analyze_laps(run, FOUR_KM_REPS, PACES)

    assert (a.status, a.reps) == ("no_lap_per_rep", [])
    text = laps_text(a)
    assert "Per-rep data is unavailable: the watch lapped by distance" in text
    assert "found 0" not in text


def test_a_warm_up_lap_far_longer_than_any_planned_rep_is_not_a_rep():
    run = [lap(2000, 500), lap(400, 190)] + THREE_REPS_RUN[1:]  # the warm-up was run at 4:10
    a = analyze_laps(run, THREE_REPS, PACES)

    assert a.status == "ok"
    assert labels(a)[:3] == ["warm-up", "recovery", "work"] or labels(a)[:3] == ["warm-up", "warm-up", "work"]
    assert [r.pace for r in a.reps] == [250, 260, 255]


def test_more_fast_bouts_than_planned_reps_gives_no_reps():
    run = [lap(1000, 245), lap(400, 190)] + THREE_REPS_RUN[1:]  # a fast kilometre before rep 1
    a = analyze_laps(run, THREE_REPS, PACES)

    assert (a.status, a.reps) == ("no_lap_per_rep", [])
    assert "more fast bouts than the plan has reps" in laps_text(a)


def test_a_bout_that_fits_no_planned_segment_gets_no_target():
    run = [lap(2000, 700), lap(1000, 250), lap(400, 180), lap(1000, 260), lap(400, 182), lap(600, 140), lap(1000, 390)]
    a = analyze_laps(run, THREE_REPS, PACES)

    assert [r.target for r in a.reps] == [255, 255, None]
    assert "I reps: 2, average 4:15/km" in laps_text(a)


def test_one_sprint_without_a_plan_does_not_hide_the_reps():
    run = [lap(2000, 700), lap(200, 40), lap(400, 180), lap(1000, 250), lap(400, 180), lap(1000, 255),
           lap(400, 182), lap(1000, 258), lap(1000, 390)]
    a = analyze_laps(run)

    assert a.status == "ok"
    assert [r.pace for r in a.reps] == [250, 255, 258]


def test_one_long_block_holding_all_the_reps_says_there_is_no_lap_per_rep():
    run = [lap(2000, 700), lap(3800, 1140), lap(1000, 390)]  # recoveries inside bring the block to 5:00/km
    a = analyze_laps(run, THREE_REPS, PACES)

    assert (a.status, a.reps) == ("no_lap_per_rep", [])
    assert "did not record a lap for each rep" in laps_text(a)


def test_short_repetitions_measured_short_by_gps_still_count():
    segments = [seg("E", 2), seg("R", 0.2), seg("E", 0.2), seg("R", 0.2), seg("E", 1)]
    run = [lap(2000, 700), lap(148, 34), lap(200, 90), lap(148, 35), lap(1000, 390)]
    a = analyze_laps(run, segments, PACES)

    assert [(r.intensity, r.target) for r in a.reps] == [("R", 235), ("R", 235)]


def test_a_slow_kilometre_does_not_cut_an_auto_lapped_marathon_pace_block():
    run = [lap(1000, 350), lap(1000, 352)] + [lap(1000, s) for s in (290, 291, 289, 325, 290, 288, 292, 290)]
    run += [lap(1000, 360)]
    a = analyze_laps(run, [seg("E", 2), seg("M", 8), seg("E", 1)], PACES)

    assert a.status == "ok"
    assert [(r.km, r.laps, r.intensity) for r in a.reps] == [(8.0, 8, "M")]


def test_laps_lasting_the_planned_rest_are_recovery_whatever_their_distance():
    segments = [seg("E", 2), seg("T", 1.6), {"rest_s": 60}, seg("T", 1.6), {"rest_s": 60}, seg("T", 1.6), seg("E", 1)]
    run = [
        lap(2000, 700), lap(1600, 440, hr=165), lap(250, 60), lap(1600, 438, hr=168),
        lap(250, 62), lap(1600, 436, hr=170), lap(1000, 390),
    ]
    a = analyze_laps(run, segments, PACES)

    assert a.status == "ok"
    assert labels(a) == ["warm-up", "work", "recovery", "work", "recovery", "work", "cool-down"]
    assert a.planned_reps == 3
