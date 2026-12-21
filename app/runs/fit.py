"""Reads a run from a FIT activity file, or a ZIP holding one (as Garmin Connect exports it).

FIT is read with fitdecode (MIT licence, pure Python, decode only)."""
import io
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo

import fitdecode

from app.models.lap import Lap

MAX_FILE_BYTES = 10 * 1024 * 1024  # of the upload, and of the FIT file inside a ZIP
_MAX_DISTANCE_M = 999_000  # what an Activity analysis can hold
MAX_LAPS = 1000  # a file with more keeps none: some of them would misrepresent the run

# Only these decompress within the size asked for; a bzip2 or LZMA entry can expand without bound.
_ZIP_COMPRESSIONS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)

logger = logging.getLogger(__name__)


class RunFileError(ValueError):
    """The file is not a run we can read. `code` names why, for the UI."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class ParsedRun:
    started_at: datetime  # aware; identifies the run, so the same file twice is one run
    day: date  # in the runner's local time
    distance_m: float
    moving_s: int
    average_heartrate: float | None = None
    laps: list[Lap] = field(default_factory=list)


def _unzip(data: bytes) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".fit") and not n.startswith("__MACOSX/")]
            if len(names) != 1:
                raise RunFileError("zip_without_one_fit")
            if archive.getinfo(names[0]).compress_type not in _ZIP_COMPRESSIONS:
                raise RunFileError("unreadable")
            with archive.open(names[0]) as entry:
                content = entry.read(MAX_FILE_BYTES + 1)  # never trust the declared size
    except RunFileError:
        raise
    except Exception as exc:  # damaged, encrypted or an unsupported compression
        raise RunFileError("unreadable") from exc
    if len(content) > MAX_FILE_BYTES:
        raise RunFileError("too_large")
    return content


def _messages(data: bytes) -> dict[str, list]:
    found: dict[str, list] = {"session": [], "lap": [], "activity": []}
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.RAISE) as fit:
            for frame in fit:
                if isinstance(frame, fitdecode.FitDataMessage) and frame.name in found:
                    if frame.name == "lap" and len(found["lap"]) > MAX_LAPS:
                        continue
                    found[frame.name].append(frame)
    except Exception as exc:
        logger.info("Unreadable FIT file: %s", exc)
        raise RunFileError("unreadable") from exc
    return found


def _value(message, name: str):
    return message.get_value(name, fallback=None)


def _lap(message) -> Lap | None:
    distance, moving = _value(message, "total_distance"), _value(message, "total_timer_time")
    if distance is None or moving is None:
        return None
    elapsed = _value(message, "total_elapsed_time")
    return Lap(distance_m=distance, moving_s=round(moving), elapsed_s=round(moving if elapsed is None else elapsed),
               average_heartrate=_value(message, "avg_heart_rate"))


def parse_run_file(data: bytes, default_tz: tzinfo) -> ParsedRun:
    """The run in `data`. `default_tz` dates it when the watch did not record its local time."""
    if len(data) > MAX_FILE_BYTES:
        raise RunFileError("too_large")
    if data.startswith(b"PK"):
        data = _unzip(data)
    messages = _messages(data)
    session = next((s for s in messages["session"] if _value(s, "sport") == "running"), None)
    if session is None:
        raise RunFileError("not_a_run" if messages["session"] else "unreadable")

    started_at = _value(session, "start_time")
    distance = _value(session, "total_distance")
    moving = _value(session, "total_timer_time")
    if not isinstance(started_at, datetime) or not distance or not moving or not 0 < distance <= _MAX_DISTANCE_M:
        raise RunFileError("no_distance")

    laps = messages["lap"]
    if len(laps) > MAX_LAPS:
        laps = []
    first, count = _value(session, "first_lap_index"), _value(session, "num_laps")
    if first is not None and count is not None:  # a multisport file holds other sports' laps too
        laps = laps[first:first + count]

    return ParsedRun(
        started_at=started_at,
        day=_local_day(started_at, messages["activity"], default_tz),
        distance_m=distance,
        moving_s=round(moving),
        average_heartrate=_value(session, "avg_heart_rate"),
        laps=[lap for lap in map(_lap, laps) if lap is not None],
    )


def _local_day(started_at: datetime, activities: list, default_tz: tzinfo) -> date:
    for activity in activities:
        utc = _value(activity, "timestamp")
        local = _value(activity, "local_timestamp")
        if isinstance(utc, datetime) and isinstance(local, datetime):
            offset = local.replace(tzinfo=None) - utc.replace(tzinfo=None)
            if abs(offset) <= timedelta(hours=14):
                return (started_at + offset).date()
    return started_at.astimezone(default_tz).date()
