"""Check the paces in a coach reply against the paces the model was given (pure Python).

The prompt tells the model to quote paces and never invent one; this is what
catches it when it does anyway. A pace is allowed when it appears anywhere in
what the model was shown, so it does not catch a listed pace used for the wrong
part of a session.
"""

import re

_TIME = r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])"
_UNIT = r"\s*(?:(?:phút|min)\s*)?/\s*km"
_JOIN = rf"(?:{_UNIT})?\s*(?:-|–|—|~|đến|tới|to)\s*"
# A time is a pace in a reply only when it says so: "/km" after it (or after its range), or "pace" before it.
_PACE_WITH_UNIT = re.compile(rf"{_TIME}(?:{_JOIN}{_TIME})?{_UNIT}", re.IGNORECASE)
_PACE_AFTER_WORD = re.compile(rf"\bpace\b\s*:?\s*{_TIME}(?:{_JOIN}{_TIME})?", re.IGNORECASE)
_TIMES = re.compile(_TIME)

_RACE_KM = {"half_marathon": 21.0975, "full_marathon": 42.195}


def goal_pace(goal: dict | None) -> str | None:
    """The average pace of the Goal's race, or None when it cannot be worked out."""
    if not goal or goal.get("distance") not in _RACE_KM:
        return None
    try:
        parts = [int(p) for p in str(goal.get("target_time")).split(":")]
    except ValueError:
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    per_km = round(seconds / _RACE_KM[goal["distance"]])
    return f"{per_km // 60}:{per_km % 60:02d}"


def unknown_paces(reply: str, given: list[str]) -> list[str]:
    """Paces the reply states that appear in none of the `given` texts, in order, each once."""
    allowed = {t for text in given for t in _TIMES.findall(text)}
    found = [m for pattern in (_PACE_WITH_UNIT, _PACE_AFTER_WORD) for m in pattern.finditer(reply)]
    stated = [t for m in sorted(found, key=lambda m: m.start()) for t in _TIMES.findall(m.group())]
    return [t for t in dict.fromkeys(stated) if t not in allowed]
