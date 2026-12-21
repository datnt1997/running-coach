"""Limits on what reading an uploaded or downloaded file may cost."""
import zipfile
from datetime import datetime, timezone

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
