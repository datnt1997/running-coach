"""Limits on what reading an uploaded or downloaded file may cost."""
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from app.runs.fit import RunFileError, parse_run_file
from tests.fit_files import fit_file, zipped

START = datetime(2026, 3, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_a_stored_or_deflated_zip_is_read(compression):
    data = zipped(("run.fit", fit_file(START)), compression=compression)

    assert parse_run_file(data, timezone.utc).distance_m == 8000


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_zip_compression_that_cannot_be_decompressed_within_a_bound_is_refused(compression):
    data = zipped(("run.fit", fit_file(START)), compression=compression)

    with pytest.raises(RunFileError) as refused:
        parse_run_file(data, timezone.utc)
    assert refused.value.code == "unreadable"


def test_the_laps_of_one_run_are_capped():
    # More laps than any watch records for a run: the run is kept, without laps rather than with some of them.
    many = parse_run_file(fit_file(START, [(10, 3, None)] * 1001), timezone.utc)
    most = parse_run_file(fit_file(START, [(10, 3, None)] * 1000), timezone.utc)

    assert (many.laps, len(most.laps)) == ([], 1000)
    assert many.distance_m == 10010


def test_the_records_are_moving_time_and_distance_without_the_pauses():
    # Stopped at 60 s, restarted at 160 s: those 100 s are not part of the run.
    data = fit_file(START, records=[(0, 0), (60, 200), (160, 200), (220, 400)], pauses=[(60, 160)])

    records = parse_run_file(data, timezone.utc).records

    assert [(r.time_s, r.distance_m) for r in records] == [(0, 0), (60, 200), (60, 200), (120, 400)]


def test_only_the_records_of_the_running_session_count():
    # A multisport file: 5 km by bike before the run, and a record from the leg after it.
    data = fit_file(START, [(1000, 300, None)], records=[(-60, 5000), (0, 5000), (300, 6000), (900, 9000)])
    records = parse_run_file(data, timezone.utc).records

    assert [(r.time_s, r.distance_m) for r in records] == [(0, 0), (300, 1000)]


def test_a_lap_keeps_its_maximum_heart_rate_and_the_cadence_in_steps_of_both_feet():
    # A running FIT file counts one foot: 86 there is 172 steps per minute on the watch.
    run = parse_run_file(fit_file(START, [(1000, 325, 124, 134, 86), (1000, 320, 136)]), timezone.utc)

    assert [(l.average_heartrate, l.max_heartrate, l.average_cadence_spm) for l in run.laps] == [
        (124, 134, 172), (136, None, None)]


def test_a_lap_of_a_watch_workout_keeps_its_role_step_and_target_pace():
    laps = [(2000, 640, 130, None, None, 2, 0), (1600, 470, 150, None, None, 0, 1), (80, 60, 140, None, None, 4, 2)]
    run = parse_run_file(fit_file(START, laps, steps=[(1, 3.279, 3.39)]), timezone.utc)

    assert [(l.intensity, l.workout_step, l.target_fast, l.target_slow) for l in run.laps] == [
        ("warmup", 0, None, None), ("active", 1, 295, 305), ("recovery", 2, None, None)]


def test_a_lap_outside_a_workout_has_no_role():
    # Without a workout a watch still marks every lap "active".
    (lap,) = parse_run_file(fit_file(START, [(1000, 300, 130, None, None, 0, None)]), timezone.utc).laps

    assert (lap.intensity, lap.workout_step) == (None, None)


def test_the_start_position_is_rounded_to_about_a_kilometre():
    run = parse_run_file(fit_file(START, position=(10.776889, -106.700806)), timezone.utc)

    assert run.start_position == (10.78, -106.7)


def test_a_run_without_a_position_has_none():
    assert parse_run_file(fit_file(START), timezone.utc).start_position is None


def test_the_run_ends_after_its_elapsed_time():
    # Stopped for 300 s: the run ends on the clock, not after its 2400 s of moving time.
    run = parse_run_file(fit_file(START, [(8000, 2400, 150)], pauses=[(600, 900)]), timezone.utc)

    assert run.moving_s == 2400
    assert run.ended_at == START + timedelta(seconds=2700)
