"""Week progress (#95): what of this Plan week's targets the runs have done. Pure: no AI, no I/O.

It ignores which day a run happened on, and is independent of Match and Adherence.
"""
from datetime import date

from app.agent.validation import has_fast_segment, is_quality_type
from app.models.record import RunRecord
from app.models.run import Run
from app.vdot import INTENSITY_PACE_KEYS, training_paces

DONE_SHARE = 0.9  # of a target distance: a starting value, to be checked against real runs
KM_SLACK = 1e-6  # float rounding, so that 90% exactly counts
PACE_SLACK_SEC = 5  # per km over the training pace that still counts; also a starting value
# GPS distance jumps from one record to the next, so a stretch's pace is read over at least this long around it.
PACE_WINDOW_SEC = 10
LONG_RUN_TYPES = {"long", "long_run", "long run"}
HARDEST_FIRST = ("R", "I", "T", "M")  # fastest pace first; E is not checked


def week_on(start_date: date, total_weeks: int, today: date) -> int | None:
    """The Plan week holding `today`; None before the Plan starts or after it ends."""
    week = (today - start_date).days // 7 + 1
    return week if 1 <= week <= total_weeks else None


def _met(done_km: float, target_km: float) -> bool:
    return done_km + KM_SLACK >= DONE_SHARE * target_km


def _stretches(records: list[RunRecord]) -> list[tuple[float, float]]:
    """(km, sec per km) of each stretch between two records; the pace is read over a window around it."""
    points = [(0, 0.0)] + [(r.time_s, r.distance_m) for r in records]
    last = len(points) - 1
    out = []
    for i in range(1, len(points)):
        metres = points[i][1] - points[i - 1][1]
        if metres <= 0:
            continue
        a, b = i - 1, i
        while points[b][0] - points[a][0] < PACE_WINDOW_SEC and (a > 0 or b < last):
            a, b = max(a - 1, 0), min(b + 1, last)
        span = points[b][1] - points[a][1]
        out.append((metres / 1000, (points[b][0] - points[a][0]) * 1000 / span))
    return out


def _fast_km(workout: dict) -> dict[str, float]:
    """Planned km per M, T, I and R intensity, hardest first."""
    totals = {
        i: sum(s["km"] for s in workout.get("segments") or () if s["intensity"] == i) for i in HARDEST_FIRST
    }
    return {i: km for i, km in totals.items() if km > 0}


def _hardness(workout: dict) -> tuple[int, float]:
    """Sorts the hardest workout first: its fastest intensity, then the km at it."""
    intensity, km = next(iter(_fast_km(workout).items()))
    return HARDEST_FIRST.index(intensity), -km


def _paces_met(workout: dict, records: list[RunRecord], paces: dict[str, int]) -> bool:
    """Whether the run holds, for every planned intensity, enough distance at its pace or faster. A stretch
    counts for one intensity only: the fastest is served first, and what it takes is gone for the slower ones,
    whose pace those stretches meet too."""
    stretches = _stretches(records)
    used = 0.0
    for intensity, km in _fast_km(workout).items():
        slowest = paces[INTENSITY_PACE_KEYS[intensity]] + PACE_SLACK_SEC
        at_pace = sum(d for d, pace in stretches if pace <= slowest + 1e-6)
        if not _met(at_pace - used, km):
            return False
        used += DONE_SHARE * km
    return True


def _satisfies(records: list[RunRecord], workout: dict, paces: dict[str, int]) -> bool:
    """A workout without planned fast segments asks for no pace."""
    return not _fast_km(workout) or _paces_met(workout, records, paces)


def week_progress(
    *, week_number: int, volume_km: float, workouts: list[dict], vdot: float,
    runs: list[tuple[Run, list[RunRecord]]], has_runs: bool,
) -> dict:
    """`workouts` are the week's Planned workouts (none for a Skeleton week); `runs` every stored run of the
    week with its records. One run satisfies one workout: Quality workouts choose first, hardest first, each
    the shortest run that satisfies it, so that longer runs stay for the Long run."""
    out = {
        "weekNumber": week_number, "noRunsStored": not has_runs, "distance": None, "quality": None,
        "longRun": None, "met": False, "runsWithoutRecords": 0,
    }
    if not has_runs:
        return out
    done_km = sum(run.distance_m for run, _ in runs) / 1000
    out["distance"] = {
        "targetKm": round(volume_km, 2), "doneKm": round(done_km, 2), "met": _met(done_km, volume_km),
    }
    out["runsWithoutRecords"] = sum(not records for _, records in runs)

    paces = training_paces(vdot)
    workouts = [w for w in workouts if w["distanceKm"] > 0 and w["type"].strip().lower() != "rest"]
    long_run = max(
        (w for w in workouts if w["type"].strip().lower() in LONG_RUN_TYPES),
        key=lambda w: w["distanceKm"], default=None,
    )
    quality = [
        w for w in workouts
        if w is not long_run and (is_quality_type(w["type"]) or has_fast_segment(w))
    ]
    free = sorted(runs, key=lambda pair: pair[0].distance_m)

    if quality:
        # Without planned fast segments (older Plans) there is nothing to judge a Quality workout by.
        judged = [w for w in quality if _fast_km(w)]
        done = 0
        for workout in sorted(judged, key=_hardness):
            found = next((pair for pair in free if _satisfies(pair[1], workout, paces)), None)
            if found is not None:
                free.remove(found)
                done += 1
        out["quality"] = {
            "target": len(quality), "done": done if judged else None, "met": done == len(quality),
            "cannotJudge": len(judged) < len(quality),
        }

    if long_run is not None:
        done = any(
            _met(run.distance_m / 1000, long_run["distanceKm"]) and _satisfies(records, long_run, paces)
            for run, records in free
        )
        out["longRun"] = {"target": 1, "targetKm": long_run["distanceKm"], "done": int(done), "met": done}

    out["met"] = all(out[name]["met"] for name in ("distance", "quality", "longRun") if out[name])
    return out
