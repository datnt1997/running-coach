"""Label a run's laps and compute what the coach may say about each rep (pure Python).

Nothing says which lap is a rep, so the labels are an estimate from the laps' paces and the planned
segments. Every figure the coach may quote is computed here, so the model never works one out itself.
"""

from dataclasses import dataclass, replace

from app.models.lap import Lap
from app.vdot import format_pace

_TARGET_KEY = {"M": "marathon", "T": "threshold", "I": "interval", "R": "repetition"}

MIN_WORK_M = 150  # shorter laps are a stray button press or a stride, never a rep
MERGE_SLACK = 1.15  # adjacent work laps join while they stay within the planned segment plus this
REST_STOP_S = 15  # a lap with this much stopped time ends a bout
GROUP_GAP = 1.15  # without planned paces, reps must be this much faster than the next running lap
WALK_PACE = 540  # s/km; walking laps say nothing about which running laps are the fast ones
AUTO_LAP_M = (1000.0, 1609.34)  # the distances a watch laps at by itself
AUTO_LAP_TOLERANCE_M = 15
MAX_LAP_LINES = 40  # per run, so the prompt stays bounded


@dataclass(frozen=True)
class Part:
    """One or more adjacent laps under one label."""

    label: str  # warm-up, work, recovery, cool-down, or lap when nothing was detected
    distance_m: float
    moving_s: int
    elapsed_s: int
    average_heartrate: float | None = None
    laps: int = 1
    intensity: str | None = None  # the planned segment this bout answers to
    target: int | None = None  # seconds per km

    @property
    def km(self) -> float:
        return round(self.distance_m / 1000, 2)

    @property
    def pace(self) -> int | None:
        """Seconds per km over the moving time."""
        return round(self.moving_s / (self.distance_m / 1000)) if self.distance_m else None

    @property
    def diff(self) -> int | None:
        """Seconds per km off the target; positive is slower."""
        return None if self.target is None or self.pace is None else self.pace - self.target


@dataclass(frozen=True)
class LapAnalysis:
    status: str  # ok, no_lap_per_rep or no_structure
    parts: list[Part]
    total: Part
    planned_reps: int = 0
    found_reps: int = 0

    @property
    def reps(self) -> list[Part]:
        return [p for p in self.parts if p.label == "work"]


def _join(parts: list[Part], label: str) -> Part:
    timed = [p for p in parts if p.average_heartrate is not None]
    hr_time = sum(p.moving_s for p in timed)
    return Part(
        label=label,
        distance_m=sum(p.distance_m for p in parts),
        moving_s=sum(p.moving_s for p in parts),
        elapsed_s=sum(p.elapsed_s for p in parts),
        average_heartrate=sum(p.average_heartrate * p.moving_s for p in timed) / hr_time if hr_time else None,
        laps=sum(p.laps for p in parts),
    )


def _part(lap: Lap) -> Part:
    return Part("lap", lap.distance_m, lap.moving_s, lap.elapsed_s, lap.average_heartrate)


def analyze_laps(
    laps: list[Lap], segments: list[dict] | None = None, paces: dict[str, int] | None = None,
) -> LapAnalysis:
    """Label `laps` against the planned `segments` (may be None) and `training_paces` (may be None).

    Status `no_lap_per_rep`: the watch's laps do not follow the reps, so there are no parts, only the total.
    Status `no_structure`: no lap stands out as work; the parts are the laps as recorded.
    """
    parts = [_part(lap) for lap in laps]
    total = _join(parts, "total")
    planned = [s for s in segments or () if s["intensity"] != "E"]
    threshold = _work_threshold(parts, planned, paces)
    fast = [
        threshold is not None and p.distance_m >= MIN_WORK_M and p.pace <= threshold for p in parts
    ]
    auto_lap = _auto_lap(laps)
    groups = _bouts(parts, fast, planned, auto_lap)
    bouts = [_join(group, "work") for work, group in groups if work]

    def result(status: str, labeled: list[Part]) -> LapAnalysis:
        return LapAnalysis(status, labeled, total, len(planned), sum(p.label == "work" for p in labeled))

    if len(parts) < 2 or _laps_miss_the_reps(bouts, planned, auto_lap):
        return result("no_lap_per_rep", [])
    if not bouts:
        return result("no_structure", parts)
    return result("ok", _label(groups, planned, paces))


def _work_threshold(parts: list[Part], planned: list[dict], paces: dict[str, int] | None) -> float | None:
    """The slowest pace that still counts as work, or None when nothing sets work apart.

    With planned work and paces: half way between the fast end of easy and the slowest planned pace.
    Otherwise the laps must fall into two clearly separated speed groups; the faster one is the work.
    """
    if planned and paces:
        return (paces["easy_fast"] + max(paces[_TARGET_KEY[s["intensity"]]] for s in planned)) / 2
    running = sorted(p.pace for p in parts if p.distance_m >= MIN_WORK_M and p.pace < WALK_PACE)
    return next((a for a, b in zip(running, running[1:]) if b >= a * GROUP_GAP), None)


def _is_auto_length(distance_m: float) -> bool:
    return any(abs(distance_m - m) <= AUTO_LAP_TOLERANCE_M for m in AUTO_LAP_M)


def _auto_lap(laps: list[Lap]) -> bool:
    """Whether the watch lapped by distance: every lap but the last is the same kilometre or mile."""
    return len(laps) > 2 and any(
        all(abs(lap.distance_m - m) <= AUTO_LAP_TOLERANCE_M for lap in laps[:-1])
        and laps[-1].distance_m <= m + AUTO_LAP_TOLERANCE_M
        for m in AUTO_LAP_M
    )


def _laps_miss_the_reps(bouts: list[Part], planned: list[dict], auto_lap: bool) -> bool:
    """Whether the laps' boundaries cannot be the reps' boundaries."""
    if planned:
        if auto_lap:
            return not bouts or not all(any(_fits(b.distance_m, s) for s in planned) for b in bouts)
        longest = max(s["km"] for s in planned) * 1000 * MERGE_SLACK
        return bool(bouts) and all(b.distance_m > longest for b in bouts)
    # With no Plan to compare, per-km laps only show reps when they alternate with easy ones.
    return auto_lap and (len(bouts) < 2 or any(b.laps > 1 for b in bouts))


def _bouts(
    parts: list[Part], fast: list[bool], planned: list[dict], auto_lap: bool,
) -> list[tuple[bool, list[Part]]]:
    """Group laps, adjacent work laps making one bout when they look like one effort cut in pieces:
    with a Plan, while they fit the planned segment; without one, after a lap of a kilometre or a mile."""
    groups: list[tuple[bool, list[Part]]] = []
    bouts = 0
    for part, work in zip(parts, fast):
        if work and groups and groups[-1][0]:
            current = groups[-1][1]
            if planned:
                limit_m = planned[min(bouts - 1, len(planned) - 1)]["km"] * 1000 * MERGE_SLACK
                joins = sum(p.distance_m for p in current) + part.distance_m <= limit_m
            else:
                joins = _is_auto_length(current[-1].distance_m)
            if joins and current[-1].elapsed_s - current[-1].moving_s < REST_STOP_S:
                current.append(part)
                continue
        bouts += work
        groups.append((work, [part]))
    return groups


def _fits(distance_m: float, segment: dict) -> bool:
    return abs(distance_m - segment["km"] * 1000) <= (MERGE_SLACK - 1) * segment["km"] * 1000


def _intensities(bouts: list[Part], planned: list[dict]) -> list[str | None]:
    """The planned intensity each bout answers to: in order when the counts agree, otherwise the next
    planned segment of about its length, so a missed or extra rep does not shift the later targets."""
    if len(bouts) == len(planned):
        return [s["intensity"] for s in planned]
    only = {s["intensity"] for s in planned}
    fallback = only.pop() if len(only) == 1 else None
    out, start = [], 0
    for bout in bouts:
        j = next((j for j in range(start, len(planned)) if _fits(bout.distance_m, planned[j])), None)
        out.append(fallback if j is None else planned[j]["intensity"])
        if j is not None:
            start = j + 1
    return out


def _label(groups: list[tuple[bool, list[Part]]], planned: list[dict], paces: dict[str, int] | None) -> list[Part]:
    work_at = [i for i, (work, _) in enumerate(groups) if work]
    intensities = iter(_intensities([_join(parts, "work") for work, parts in groups if work], planned))
    out = []
    for i, (work, parts) in enumerate(groups):
        if work:
            intensity = next(intensities)
            out.append(replace(
                _join(parts, "work"), intensity=intensity,
                target=paces[_TARGET_KEY[intensity]] if intensity and paces else None,
            ))
            continue
        label = "warm-up" if i < work_at[0] else "cool-down" if i > work_at[-1] else "recovery"
        out.append(_join(parts, label))
    return out


def _duration(seconds: int) -> str:
    """Never m:ss: the pace check would read it as a pace the model may quote."""
    return f"{seconds} s" if seconds < 600 else f"{seconds // 60} phút {seconds % 60} giây"


def _figures(p: Part) -> str:
    out = f"{p.km:.2f} km in {_duration(p.moving_s)}"
    if p.pace is not None:
        out += f", {format_pace(p.pace)}/km"
    if p.elapsed_s - p.moving_s >= 5:
        out += f" (moving time; elapsed {_duration(p.elapsed_s)})"
    return out


def _line(name: str, p: Part) -> str:
    out = f"- {name}: {_figures(p)}"
    if p.target is not None:
        off = "on target" if p.diff == 0 else f"{abs(p.diff)} s/km {'slower' if p.diff > 0 else 'faster'}"
        out += f"; {p.intensity} target {format_pace(p.target)}/km, {off}"
    if p.average_heartrate is not None:
        out += f"; HR {round(p.average_heartrate)}"
    return out


def _rep_stats(reps: list[Part]) -> list[str]:
    """Average, fastest, slowest and spread, per intensity: T and R reps do not average together."""
    groups: dict[str | None, list[tuple[int, Part]]] = {}
    for number, rep in enumerate(reps, 1):
        groups.setdefault(rep.intensity, []).append((number, rep))
    out = []
    for intensity, group in groups.items():
        if len(group) < 2:
            continue
        fastest = min(group, key=lambda g: g[1].pace)
        slowest = max(group, key=lambda g: g[1].pace)
        average = _join([rep for _, rep in group], "work").pace
        out.append(
            f"{intensity + ' ' if intensity else ''}reps: {len(group)}, average {format_pace(average)}/km, "
            f"fastest rep {fastest[0]} at {format_pace(fastest[1].pace)}/km, "
            f"slowest rep {slowest[0]} at {format_pace(slowest[1].pace)}/km, "
            f"spread {slowest[1].pace - fastest[1].pace} s/km"
        )
    return out


def _part_lines(analysis: LapAnalysis, max_lines: int) -> list[str]:
    """A line per part in running order; over the cap the work bouts stay and the others are only counted."""
    named = []
    reps = 0
    for number, p in enumerate(analysis.parts, 1):
        if p.label == "work":
            reps += 1
            name = f"rep {reps}"
        else:
            name = f"lap {number}" if p.label == "lap" else p.label
        if p.laps > 1:
            name += f" ({p.laps} laps)"
        named.append((name, p))
    if len(named) <= max_lines:
        return [_line(name, p) for name, p in named]
    if analysis.status != "ok":
        return [_line(name, p) for name, p in named[:max_lines]] + [f"(laps {max_lines + 1}-{len(named)} left out)"]
    work = [(name, p) for name, p in named if p.label == "work"]
    out = [_line(name, p) for name, p in work[:max_lines]]
    if len(work) > max_lines:
        out.append(f"(reps {max_lines + 1}-{len(work)} left out; the rep figures below cover them)")
    others = [p for _, p in named if p.label != "work"]
    out.append(
        f"({len(others)} warm-up, recovery and cool-down lines left out, "
        f"{sum(p.distance_m for p in others) / 1000:.2f} km together)"
    )
    return out


def laps_text(analysis: LapAnalysis, max_lines: int = MAX_LAP_LINES) -> str:
    """The analysis of one run as a prompt shows it, with at most `max_lines` lap lines."""
    out = []
    if analysis.status == "no_lap_per_rep":
        out.append(
            "Per-rep data is unavailable: the watch did not record a lap for each rep. Comment on the session "
            "as a whole and never estimate rep figures. A structured workout on the watch, or the lap button "
            "at each rep, would record them next time."
        )
    elif analysis.status == "no_structure":
        out.append("No work and recovery structure detected in these laps; they are listed as recorded.")
    else:
        out.append(
            "Labels are the app's estimate from the laps. "
            + ("Targets are the current training paces. " if any(r.target for r in analysis.reps)
               else "There are no target paces for these reps; give none. ")
            + "A stored pace Adherence for this run came from its average pace: judge pace from the reps."
        )
    if analysis.planned_reps:
        out.append(f"Work bouts: planned {analysis.planned_reps} reps, found {analysis.found_reps}.")
    out += _part_lines(analysis, max_lines)
    out += _rep_stats(analysis.reps)
    out.append(f"Whole session: {_figures(analysis.total)}" + (
        f"; HR {round(analysis.total.average_heartrate)}" if analysis.total.average_heartrate is not None else ""
    ))
    return "\n".join(out)
