"""Synthetic FIT activity files for tests, written byte by byte: no real Runner data.

Only the messages and fields the app reads. Layout: FIT protocol 2.0, little endian.
"""
import io
import struct
import zipfile
from datetime import datetime, timedelta, timezone

_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
_ENUM, _UINT8, _UINT16, _UINT32 = (0x00, 1, "B"), (0x02, 1, "B"), (0x84, 2, "H"), (0x86, 4, "I")
_SINT32 = (0x85, 4, "i")
_NO_HR = 0xFF
RUNNING, CYCLING = 1, 2
_TIMER, _START, _STOP_ALL = 0, 0, 4


def _message(global_number: int, fields: list[tuple[int, tuple, int]]) -> bytes:
    """A definition of local message 0 followed by one data message."""
    definition = struct.pack("<BBBHB", 0x40, 0, 0, global_number, len(fields))
    definition += b"".join(struct.pack("<BBB", number, kind[1], kind[0]) for number, kind, _ in fields)
    return definition + b"\x00" + b"".join(struct.pack("<" + kind[2], value) for _, kind, value in fields)


def _crc(data: bytes) -> int:
    table = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
             0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)
    crc = 0
    for byte in data:
        for nibble in (byte & 0xF, byte >> 4):
            crc = (crc >> 4) ^ table[crc & 0xF] ^ table[nibble]
    return crc


def _ts(moment: datetime) -> int:
    return int((moment - _FIT_EPOCH).total_seconds())


def _semicircles(degrees: float) -> int:
    return round(degrees * 2**31 / 180)


def fit_file(start: datetime, laps: list[tuple] | None = None, sport: int = RUNNING,
             utc_offset_hours: float | None = 7, distance_m: float | None = None,
             moving_s: int | None = None, heart_rate: int | None = 150,
             records: list[tuple[int, float]] = (), pauses: list[tuple[int, int]] = (),
             steps: list[tuple] = (), position: tuple[float, float] | None = None) -> bytes:
    """One activity. `start` is aware; `laps` are (metres, seconds, heart rate or None), optionally followed by
    the lap's maximum heart rate and its cadence of one foot, as a watch records them, then its FIT intensity
    (0 active, 1 rest, 2 warmup, 3 cooldown, 4 recovery) and workout step index. `steps` are the workout's
    (step index, slowest m/s, fastest m/s) speed targets. `position` is the (latitude, longitude)
    in degrees where the run started; without one the file holds none, like an indoor run's.

    Without `laps` there is one lap holding the whole run. `utc_offset_hours` None leaves out
    the local time the watch records. `records` are (seconds after `start` on the clock, metres so
    far); `pauses` are (stopped at, restarted at) on the same clock, and make the session's elapsed time that
    much longer than its timer time."""
    laps = laps or [(distance_m if distance_m is not None else 8000,
                     moving_s if moving_s is not None else 2400, heart_rate)]
    total_m = distance_m if distance_m is not None else sum(lap[0] for lap in laps)
    total_s = moving_s if moving_s is not None else sum(lap[1] for lap in laps)
    body = b""
    moment = start
    for index, slow, fast in steps:
        body += _message(27, [(254, _UINT16, index), (3, _ENUM, 0), (5, _UINT32, round(slow * 1000)),
                              (6, _UINT32, round(fast * 1000))])
    for metres, seconds, hr, *extra in laps:
        max_hr, cadence, intensity, step = (extra + [None] * 4)[:4]
        body += _message(19, [
            (253, _UINT32, _ts(moment + timedelta(seconds=seconds))), (2, _UINT32, _ts(moment)),
            (7, _UINT32, seconds * 1000), (8, _UINT32, seconds * 1000),
            (9, _UINT32, round(metres * 100)), (15, _UINT8, _NO_HR if hr is None else hr),
            *([(16, _UINT8, max_hr)] if max_hr is not None else []),
            *([(17, _UINT8, cadence)] if cadence is not None else []),
            *([(23, _ENUM, intensity)] if intensity is not None else []),
            *([(71, _UINT16, step)] if step is not None else []),
        ])
        moment += timedelta(seconds=seconds)
    end = _ts(moment)
    for stopped, restarted in pauses:
        for seconds, event_type in ((stopped, _STOP_ALL), (restarted, _START)):
            body += _message(21, [(253, _UINT32, _ts(start) + seconds), (0, _ENUM, _TIMER), (1, _ENUM, event_type)])
    for seconds, metres in records:
        body += _message(20, [(253, _UINT32, _ts(start) + seconds), (5, _UINT32, round(metres * 100))])
    body += _message(18, [
        (253, _UINT32, end), (2, _UINT32, _ts(start)), (5, _ENUM, sport),
        (7, _UINT32, (total_s + sum(restarted - stopped for stopped, restarted in pauses)) * 1000),
        (8, _UINT32, total_s * 1000), (9, _UINT32, round(total_m * 100)),
        (16, _UINT8, _NO_HR if heart_rate is None else heart_rate),
        (25, _UINT16, 0), (26, _UINT16, len(laps)),
        *([(3, _SINT32, _semicircles(position[0])), (4, _SINT32, _semicircles(position[1]))] if position else []),
    ])
    if utc_offset_hours is not None:
        body += _message(34, [(253, _UINT32, end), (5, _UINT32, end + int(utc_offset_hours * 3600))])
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    return header + body + struct.pack("<H", _crc(header + body))


def zipped(*files: tuple[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in files:
            archive.writestr(name, data)
    return buffer.getvalue()
