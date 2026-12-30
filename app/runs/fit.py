"""Reads a run from a FIT activity file, or a ZIP holding one (as Garmin Connect exports it).

FIT is read with fitdecode (MIT licence, pure Python, decode only)."""
import io
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo

import fitdecode

from app.models.lap import Lap
from app.models.record import RunRecord

MAX_FILE_BYTES = 10 * 1024 * 1024  # of the upload, and of the FIT file inside a ZIP
_MAX_DISTANCE_M = 999_000  # what an Activity analysis can hold
_MAX_ELAPSED_S = 7 * 24 * 3600  # a longer elapsed time is damage: the moving time ends the run instead
_POSITION_DECIMALS = 2  # about 1 km: the exact start never leaves this module
MAX_LAPS = 1000  # a file with more keeps none: some of them would misrepresent the run
MAX_RECORDS = 100_000  # likewise; more than a day at one record a second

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
    ended_at: datetime  # on the clock, pauses included
    average_heartrate: float | None = None
    laps: list[Lap] = field(default_factory=list)
    records: list[RunRecord] = field(default_factory=list)
    # (latitude, longitude) rounded to about 1 km, for the weather only: it is never stored
    start_position: tuple[float, float] | None = None


def _start_position(session) -> tuple[float, float] | None:
    """FIT counts degrees in semicircles; an indoor run has no position."""
    position = [_value(session, "start_position_lat"), _value(session, "start_position_long")]
    if None in position:
        return None
    latitude, longitude = (round(semicircles * 180 / 2**31, _POSITION_DECIMALS) for semicircles in position)
    return (latitude, longitude) if abs(latitude) <= 90 and abs(longitude) <= 180 else None


def _ended_at(session, started_at: datetime, moving_s: float) -> datetime:
    elapsed = _value(session, "total_elapsed_time")
    return started_at + timedelta(seconds=elapsed if elapsed and 0 < elapsed <= _MAX_ELAPSED_S else moving_s)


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
    found: dict[str, list] = {"session": [], "lap": [], "activity": [], "record": [], "event": [], "workout_step": []}
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.RAISE) as fit:
            for frame in fit:
                if isinstance(frame, fitdecode.FitDataMessage) and frame.name in found:
                    if frame.name == "lap" and len(found["lap"]) > MAX_LAPS:
                        continue
                    if frame.name == "record":  # thousands of them: keep two values, not the frame
                        point = (_value(frame, "timestamp"), _value(frame, "distance"))
                        if isinstance(point[0], datetime) and point[1] is not None and len(found["record"]) <= MAX_RECORDS:
                            found["record"].append(point)
                        continue
                    if frame.name == "event":
                        kind = _value(frame, "event_type")
                        moment = _value(frame, "timestamp")
                        if (_value(frame, "event") == "timer" and isinstance(moment, datetime)
                                and len(found["event"]) <= MAX_RECORDS):
                            found["event"].append((moment, kind == "start"))
                        continue
                    found[frame.name].append(frame)
    except Exception as exc:
        logger.info("Unreadable FIT file: %s", exc)
        raise RunFileError("unreadable") from exc
    return found


def _value(message, name: str):
    return message.get_value(name, fallback=None)


def _spm(one_foot_rpm) -> float | None:
    """A running FIT file counts the cadence of one foot; watches show steps of both."""
    return None if one_foot_rpm is None else one_foot_rpm * 2


def _pace(speed) -> int | None:
    """Seconds per km of a speed in m/s."""
    return round(1000 / speed) if speed else None


def _workout(lap, steps: dict) -> dict:
    """What the watch's workout says about a lap. Without one a watch still marks every lap "active"."""
    index = _value(lap, "wkt_step_index")
    if index is None:
        return {}
    intensity, step = _value(lap, "intensity"), steps.get(index)
    return {
        "intensity": intensity if isinstance(intensity, str) else None,
        "workout_step": index,
        "target_fast": _pace(_value(step, "custom_target_speed_high")) if step else None,
        "target_slow": _pace(_value(step, "custom_target_speed_low")) if step else None,
    }


def _lap(message, steps: dict) -> Lap | None:
    distance, moving = _value(message, "total_distance"), _value(message, "total_timer_time")
    if distance is None or moving is None:
        return None
    elapsed = _value(message, "total_elapsed_time")
    return Lap(distance_m=distance, moving_s=round(moving), elapsed_s=round(moving if elapsed is None else elapsed),
               average_heartrate=_value(message, "avg_heart_rate"), max_heartrate=_value(message, "max_heart_rate"),
               average_cadence_spm=_spm(_value(message, "avg_cadence")), **_workout(message, steps))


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

    steps = {_value(step, "message_index"): step for step in messages["workout_step"]}
    return ParsedRun(
        started_at=started_at,
        day=_local_day(started_at, messages["activity"], default_tz),
        distance_m=distance,
        moving_s=round(moving),
        average_heartrate=_value(session, "avg_heart_rate"),
        laps=[lap for lap in (_lap(message, steps) for message in laps) if lap is not None],
        records=_records(session, started_at, messages["record"], messages["event"]),
        ended_at=_ended_at(session, started_at, moving),
        start_position=_start_position(session),
    )


def _records(session, started_at: datetime, points: list, timer: list) -> list[RunRecord]:
    """The session's (moving time, distance so far). Time the watch's timer was stopped is left out."""
    if len(points) > MAX_RECORDS:
        return []
    elapsed = _value(session, "total_elapsed_time")
    ended_at = started_at + timedelta(seconds=elapsed) if elapsed else None
    records, paused, stopped_at, next_event, before = [], timedelta(), None, 0, 0.0
    timer = sorted((event for event in timer if event[0] >= started_at), key=lambda event: event[0])
    for moment, metres in points:
        if moment < started_at:  # another sport of a multisport file: its distance is not this run's
            before = metres
            continue
        if ended_at is not None and moment > ended_at + timedelta(seconds=1):  # elapsed has fractions
            break
        while next_event < len(timer) and timer[next_event][0] <= moment:
            at, restarted = timer[next_event]
            next_event += 1
            if not restarted:
                stopped_at = stopped_at or at
            elif stopped_at is not None:
                paused, stopped_at = paused + (at - stopped_at), None
        moving = (stopped_at or moment) - started_at - paused
        records.append(RunRecord(time_s=round(moving.total_seconds()), distance_m=metres - before))
    return records


def _local_day(started_at: datetime, activities: list, default_tz: tzinfo) -> date:
    for activity in activities:
        utc = _value(activity, "timestamp")
        local = _value(activity, "local_timestamp")
        if isinstance(utc, datetime) and isinstance(local, datetime):
            offset = local.replace(tzinfo=None) - utc.replace(tzinfo=None)
            if abs(offset) <= timedelta(hours=14):
                return (started_at + offset).date()
    return started_at.astimezone(default_tz).date()
