"""Intensity segments and strides of a Planned workout.

A workout's `segments` split its distance by intensity (Daniels' E, M, T, I, R). Each segment is one
continuous bout; warm-up, cool-down and jogs between repeats are E segments. Strides are a supplementary
drill, not an intensity: a workout only records `strides: true` and the numbers below are fixed here, so
the model cannot set them (10-20 s with 40-60 s rest in the book, pp. 180, 226, 244).
"""

INTENSITIES = ("E", "M", "T", "I", "R")
SEGMENT_KM_TOLERANCE = 0.1  # rounding slack between the segments' sum and the workout's distance

STRIDES_REPS = 6
STRIDES_SECONDS = 20
STRIDES_RECOVERY_SECONDS = 50


def strides_text() -> str:
    return f"{STRIDES_REPS} x {STRIDES_SECONDS} s strides, {STRIDES_RECOVERY_SECONDS} s recovery"


def parse_segments(raw, distance_km: float) -> list[dict] | None:
    """Segments as [{intensity, km}], or None when none were given (absent or empty).

    Raises ValueError when malformed or when the km do not add up to `distance_km`
    within SEGMENT_KM_TOLERANCE.
    """
    if raw is None or raw == []:
        return None
    if not isinstance(raw, list):
        raise ValueError("segments must be a list")
    out = []
    for s in raw:
        if not isinstance(s, dict):
            raise ValueError(f"bad segment {s!r}")
        intensity = str(s.get("intensity") or "").strip().upper()
        if intensity not in INTENSITIES:
            raise ValueError(f"bad intensity {s.get('intensity')!r}")
        try:
            km = float(s["km"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"bad segment km {s.get('km')!r}") from None
        if not 0 < km <= 100:
            raise ValueError(f"bad segment km {km}")
        out.append({"intensity": intensity, "km": round(km, 2)})
    if abs(sum(s["km"] for s in out) - float(distance_km)) > SEGMENT_KM_TOLERANCE:
        raise ValueError(f"segments add up to {round(sum(s['km'] for s in out), 2)} km, not {distance_km} km")
    return out


def parse_strides(raw) -> bool | None:
    """`strides` as given: None when absent, a bool otherwise. Raises ValueError for anything else."""
    if raw is not None and not isinstance(raw, bool):
        raise ValueError(f"bad strides {raw!r}")
    return raw


def segments_text(segments: list[dict] | None, paces: dict[str, str] | None = None) -> str:
    """"E 2 km, T 6 km, E 2 km": the segments as a prompt shows them, empty when there are none.

    `paces` (intensity to pace text) adds "@ pace" to each segment whose intensity it has."""
    paces = paces or {}
    return ", ".join(
        f"{s['intensity']} {s['km']:g} km" + (f" @ {paces[s['intensity']]}" if s["intensity"] in paces else "")
        for s in segments or ()
    )


def extras_text(segments: list[dict] | None, strides: bool | None, paces: dict[str, str] | None = None) -> str:
    """What follows a workout's type, distance and zone in a prompt: its segments and strides, if any."""
    out = f" [{segments_text(segments, paces)}]" if segments else ""
    return out + (f" + strides ({strides_text()})" if strides else "")
