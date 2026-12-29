"""Week progress (#95): what of this Plan week's targets the runs have done. Pure: no AI, no I/O.

It ignores which day a run happened on, and is independent of Match and Adherence.
"""
from dataclasses import dataclass
from datetime import date
from functools import cached_property

from app.agent.validation import has_fast_segment, is_quality_type, is_run
from app.models.record import RunRecord
from app.models.run import Run
from app.vdot import INTENSITY_PACE_KEYS, training_paces

DONE_SHARE = 0.9  # of a target distance: a starting value, to be checked against real runs
KM_SLACK = 1e-6  # float rounding, so that 90% exactly counts
PACE_SLACK_SEC = 5  # per km over the training pace that still counts; also a starting value
# How a run is cut into stretches of even pace and how those are judged: starting values, like the two above.
SEGMENT_PENALTY = 4.0  # (m/s)^2 x s: what a change of pace must explain to start a new stretch
SEGMENT_MAX_SEC = 120  # bounds the search; longer even running becomes several stretches of the same pace
SAME_PACE_SHARE = 0.05  # stretches whose speeds differ by no more than this are the same effort
HARDEST_FIRST = ("R", "I", "T", "M")  # fastest pace first; E is not checked


def week_on(start_date: date, total_weeks: int, today: date) -> int | None:
    """The Plan week holding `today`; None before the Plan starts or after it ends."""
    week = (today - start_date).days // 7 + 1
    return week if 1 <= week <= total_weeks else None


def _met(done_km: float, target_km: float) -> bool:
    return done_km + KM_SLACK >= DONE_SHARE * target_km


def _stretches(records: list[RunRecord]) -> list[tuple[float, float]]:
    """(km, seconds) of each stretch of even pace, in running order.

    GPS distance jumps from one record to the next, so a record's own pace says little, and averaging over a
    fixed window would blur the start and end of a short repeat into the jogs. Instead the speed is fitted as
    a step function: the cuts that minimise the squared speed error plus SEGMENT_PENALTY per stretch, which
    fall where the pace really changes.
    """
    times = [0] + [r.time_s for r in records]
    metres = [0.0] + [r.distance_m for r in records]
    fit = [0.0]  # running sum of each record's distance x speed
    for i in range(1, len(times)):
        seconds = times[i] - times[i - 1]
        fit.append(fit[-1] + ((metres[i] - metres[i - 1]) ** 2 / seconds if seconds else 0.0))
    cost = [-SEGMENT_PENALTY]  # of the best cut of the run up to each record
    cut = [0]
    first = 0  # the earliest record the stretch ending here may start at
    for end in range(1, len(times)):
        while times[end] - times[first] > SEGMENT_MAX_SEC and first < end - 1:
            first += 1
        best, start = float("inf"), first
        for i in range(first, end):
            seconds = times[end] - times[i]
            error = cost[i] + fit[end] - fit[i] - ((metres[end] - metres[i]) ** 2 / seconds if seconds else 0.0)
            if error < best:
                best, start = error, i
        cost.append(best + SEGMENT_PENALTY)
        cut.append(start)
    out, end = [], len(times) - 1
    while end:
        start = cut[end]
        km, seconds = (metres[end] - metres[start]) / 1000, times[end] - times[start]
        if km > 0 and seconds > 0:
            out.append((km, seconds))
        end = start
    return out[::-1]


def _efforts(stretches: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """The stretches grouped by pace, each group fastest first: all the repeats of a session, or all the pieces
    of one steady effort, end up together."""
    groups = [(km, sec, [(km, sec)]) for km, sec in sorted(stretches, key=lambda s: s[1] / s[0])]

    def gap(i: int) -> float:  # how much faster group i is than the next
        return (groups[i + 1][1] / groups[i + 1][0]) / (groups[i][1] / groups[i][0]) - 1

    while len(groups) > 1:
        i = min(range(len(groups) - 1), key=gap)
        if gap(i) > SAME_PACE_SHARE:
            break
        (km, sec, members), (more_km, more_sec, more) = groups[i], groups.pop(i + 1)
        groups[i] = (km + more_km, sec + more_sec, members + more)
    return [sorted(members, key=lambda s: s[1] / s[0]) for _, _, members in groups]


@dataclass
class RecordedRun:
    """A stored run with its records (none for a run stored without)."""

    run: Run
    records: list[RunRecord]

    @cached_property
    def efforts(self) -> list[list[tuple[float, float]]]:
        return _efforts(_stretches(self.records))


def _km_at_pace(efforts: list[list[tuple[float, float]]], slowest: float) -> float:
    """Distance run at `slowest` sec per km or faster. Within one effort it is the average that must hold, so
    that noise does not drop the repeats or pieces that happen to read a little slow."""
    total = 0.0
    for effort in efforts:
        km = sec = 0.0
        for more_km, more_sec in effort:
            if (sec + more_sec) / (km + more_km) > slowest + 1e-6:
                break
            km, sec = km + more_km, sec + more_sec
        total += km
    return total


def _fast_km(workout: dict) -> dict[str, float]:
    """Planned km per M, T, I and R intensity, hardest first."""
    totals = {
        i: sum(s["km"] for s in workout.get("segments") or () if s.get("intensity") == i) for i in HARDEST_FIRST
    }
    return {i: km for i, km in totals.items() if km > 0}


def _hardness(workout: dict) -> tuple[int, float]:
    """Sorts the hardest workout first: its fastest intensity, then the km at it."""
    intensity, km = next(iter(_fast_km(workout).items()))
    return HARDEST_FIRST.index(intensity), -km


def _paces_met(workout: dict, run: RecordedRun, paces: dict[str, int]) -> bool:
    """Whether the run holds, for every planned intensity, enough distance at its pace or faster. A stretch of
    distance counts for one intensity only: the fastest is served first, and what was run for it, up to its
    planned km, is gone for the slower ones, whose pace that distance meets too."""
    used = 0.0
    for intensity, km in _fast_km(workout).items():
        left = _km_at_pace(run.efforts, paces[INTENSITY_PACE_KEYS[intensity]] + PACE_SLACK_SEC) - used
        if not _met(left, km):
            return False
        used += min(km, left)
    return True


def _satisfies(run: RecordedRun, workout: dict, paces: dict[str, int]) -> bool:
    """A workout without planned fast segments asks for no pace."""
    return not _fast_km(workout) or _paces_met(workout, run, paces)


def week_progress(
    *, week_number: int, volume_km: float, workouts: list[dict], vdot: float,
    runs: list[RecordedRun], has_runs: bool,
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
    done_km = sum(r.run.distance_m for r in runs) / 1000
    out["distance"] = {
        "targetKm": round(volume_km, 2), "doneKm": round(done_km, 2), "met": _met(done_km, volume_km),
    }
    out["runsWithoutRecords"] = sum(not r.records for r in runs)

    paces = training_paces(vdot)
    workouts = [w for w in workouts if is_run(w)]
    long_run = max(
        (w for w in workouts if w["type"].strip().lower() == "long"),
        key=lambda w: w["distanceKm"], default=None,
    )
    quality = [
        w for w in workouts
        if w is not long_run and (is_quality_type(w["type"]) or has_fast_segment(w))
    ]
    free = sorted(runs, key=lambda r: r.run.distance_m)

    if quality:
        # Without planned fast segments (older Plans) there is nothing to judge a Quality workout by.
        judged = [w for w in quality if _fast_km(w)]
        done = 0
        for workout in sorted(judged, key=_hardness):
            found = next((r for r in free if _satisfies(r, workout, paces)), None)
            if found is not None:
                free.remove(found)
                done += 1
        out["quality"] = {
            "target": len(quality), "done": done if judged else None, "met": done == len(quality),
            "cannotJudge": len(judged) < len(quality),
        }

    if long_run is not None:
        done = any(
            _met(r.run.distance_m / 1000, long_run["distanceKm"]) and _satisfies(r, long_run, paces)
            for r in free
        )
        out["longRun"] = {"target": 1, "targetKm": long_run["distanceKm"], "done": int(done), "met": done}

    out["met"] = all(out[name]["met"] for name in ("distance", "quality", "longRun") if out[name])
    return out
