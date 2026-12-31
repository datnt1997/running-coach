"""Label a run's laps and compute what the coach may say about each rep (pure Python).

A run recorded with a workout on the watch says itself which laps are the reps. Otherwise nothing does,
and the labels are an estimate from the laps' paces and the planned segments. Every figure the coach may quote is computed here, so the model never works one out itself.
"""

import statistics
from dataclasses import dataclass, replace

from app.models.lap import Lap
from app.segments import km_segments, planned_rests
from app.vdot import INTENSITY_PACE_KEYS, format_pace

REST_SLACK = 0.25  # a lap is a planned rest when its moving time is within this share of the rest
REST_MAX_SHARE = 0.5  # ... and shorter than this share of the shortest planned rep
REST_SLACK_MIN_S = 10  # ... or this many seconds, for a short rest
MIN_WORK_M = 130  # shorter laps are a stray button press or a stride, never a rep
GPS_SLACK_M = 60  # a short rep measured by GPS can be this far off its planned distance
MERGE_SLACK = 1.15  # adjacent work laps join while they stay within the planned segment plus this
FAR_TOO_LONG = 1.5  # a bout this many times the longest planned segment is not a rep
WARM_UP_SLOWER = 1.05  # a first or last fast bout this much slower than the median bout is warm-up or cool-down
REST_STOP_S = 15  # a lap with this much stopped time ends a bout
WATCH_ROLES = {"warmup": "warm-up", "active": "work", "interval": "work", "rest": "recovery",
               "recovery": "recovery", "cooldown": "cool-down"}
TARGET_SLACK = 5  # s/km a planned pace may sit outside the watch's target and still be that step's
GROUP_GAP = 1.15  # without planned paces, reps must be this much faster than the next running lap
SPRINT_M = 500  # without a Plan, one lap shorter than this and far faster than the rest is a sprint, not the set
WALK_PACE = 540  # s/km; walking laps say nothing about which running laps are the fast ones
AUTO_LAP_M = (1000.0, 1609.34)  # the distances a watch laps at by itself
AUTO_LAP_TOLERANCE_M = 15
BOUNDARY_TOLERANCE_M = 50  # how far a planned segment's edge may sit from a distance lap's edge
MAX_LAP_LINES = 40  # per run, so the prompt stays bounded
# Reasons for status no_lap_per_rep, as the prompt states them
NO_LAP_PER_REP = "the watch did not record a lap for each rep"
EXTRA_BOUTS = "the laps show more fast bouts than the plan has reps, so which laps are the reps is unclear"
UNFIT_BOUT = "a fast stretch in the middle of the laps is far longer than any planned rep"
UNALIGNED = "the watch lapped by distance and those laps do not clearly line up with the reps"
# The same reasons as the API gives them, for the SPA to say in the Runner's language.
REASON_CODES = {NO_LAP_PER_REP: "no_lap_per_rep", EXTRA_BOUTS: "extra_bouts", UNFIT_BOUT: "unfit_bout",
                UNALIGNED: "unaligned"}


@dataclass(frozen=True)
class Part:
    """One or more adjacent laps under one label."""

    label: str  # warm-up, work, recovery, cool-down, or lap when nothing was detected
    distance_m: float
    moving_s: int
    elapsed_s: int
    average_heartrate: float | None = None
    max_heartrate: float | None = None
    cadence_spm: float | None = None  # steps per minute, averaged over moving time
    laps: int = 1
    intensity: str | None = None  # the planned segment this bout answers to
    target: int | None = None  # seconds per km
    watch_target: tuple[int, int] | None = None  # the watch workout's pace range for this bout, fast then slow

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
    reason: str = ""  # why there is no per-rep data, for status no_lap_per_rep
    from_watch: bool = False  # the reps are the watch workout's own steps
    differs: bool = False  # the watch's reps are not the Plan's in number or length

    @property
    def reps(self) -> list[Part]:
        return [p for p in self.parts if p.label == "work"]


def _join(parts: list[Part], label: str) -> Part:
    timed = [p for p in parts if p.average_heartrate is not None]
    hr_time = sum(p.moving_s for p in timed)
    stepping = [p for p in parts if p.cadence_spm is not None]
    step_time = sum(p.moving_s for p in stepping)
    return Part(
        label=label,
        distance_m=sum(p.distance_m for p in parts),
        moving_s=sum(p.moving_s for p in parts),
        elapsed_s=sum(p.elapsed_s for p in parts),
        average_heartrate=sum(p.average_heartrate * p.moving_s for p in timed) / hr_time if hr_time else None,
        max_heartrate=max((p.max_heartrate for p in parts if p.max_heartrate is not None), default=None),
        cadence_spm=sum(p.cadence_spm * p.moving_s for p in stepping) / step_time if step_time else None,
        laps=sum(p.laps for p in parts),
    )


def _part(lap: Lap) -> Part:
    return Part(
        "lap", lap.distance_m, lap.moving_s, lap.elapsed_s, lap.average_heartrate,
        lap.max_heartrate, lap.average_cadence_spm,
    )


def recorded_parts(laps: list[Lap]) -> list[Part]:
    """The laps as the watch recorded them, unlabelled."""
    return [_part(lap) for lap in laps]


def analyze_laps(
    laps: list[Lap], segments: list[dict] | None = None, paces: dict[str, int] | None = None,
) -> LapAnalysis:
    """Label `laps` against the planned `segments` (may be None) and `training_paces` (may be None).

    Status `no_lap_per_rep`: the laps do not clearly show the reps, so there are no parts, only the total
    and the reason.
    Status `no_structure`: no lap stands out as work; the parts are the laps as recorded.
    """
    parts = recorded_parts(laps)
    total = _join(parts, "total")
    rests = planned_rests(segments)
    segments = km_segments(segments)  # timed rests cover no distance; they only recognise rest laps below
    planned = [s for s in segments if s["intensity"] != "E"]
    if any(WATCH_ROLES.get(lap.intensity) == "work" for lap in laps):
        return _from_watch(laps, planned, paces, total)
    fastest, slowest = _work_paces(parts, planned, paces)
    fast = [
        p.distance_m >= MIN_WORK_M and fastest <= p.pace <= slowest and not _is_planned_rest(p, rests, planned)
        for p in parts
    ]
    unit = _auto_lap_unit(laps)
    groups = _not_slower_than_the_reps(_not_far_too_long(_bouts(parts, fast, planned), planned), planned)
    bouts = [_join(group, "work") for work, group in groups if work]

    def result(status: str, labeled: list[Part], reason: str = "") -> LapAnalysis:
        return LapAnalysis(
            status, labeled, total, len(planned), sum(p.label == "work" for p in labeled), reason,
        )

    reason = NO_LAP_PER_REP if len(parts) < 2 else _why_no_reps(parts, bouts, segments or [], unit)
    if reason:
        return result("no_lap_per_rep", [], reason)
    if not bouts:
        return result("no_structure", parts)
    return result("ok", _label(groups, planned, paces))


def _from_watch(laps: list[Lap], planned: list[dict], paces: dict[str, int] | None, total: Part) -> LapAnalysis:
    """Label laps by the watch workout's steps; adjacent laps of one step are one bout."""
    groups: list[tuple[str, int | None, list[Lap]]] = []
    work_at = [i for i, lap in enumerate(laps) if WATCH_ROLES.get(lap.intensity) == "work"]
    for i, lap in enumerate(laps):
        # A lap run outside the workout has no role: before the reps it is warm-up, after them cool-down.
        outside = "warm-up" if i < work_at[0] else "cool-down" if i > work_at[-1] else "lap"
        label = WATCH_ROLES.get(lap.intensity, outside)
        step = lap.workout_step if label == "work" else None
        if groups and groups[-1][:2] == (label, step):
            groups[-1][2].append(lap)
        else:
            groups.append((label, step, [lap]))
    parts = [_join([_part(lap) for lap in group], label) for label, _, group in groups]
    bouts = [p for p in parts if p.label == "work"]
    targets = [
        (first.target_fast, first.target_slow) if first.target_fast and first.target_slow else None
        for label, _, (first, *_) in groups if label == "work"
    ]
    kinds = {s["intensity"] for s in planned}
    intensities = list(kinds) * len(bouts) if len(kinds) == 1 else _intensities(bouts, planned)
    reps = iter(zip(intensities, targets))
    for i, p in enumerate(parts):
        if p.label != "work":
            continue
        intensity, watch = next(reps)
        target = paces[INTENSITY_PACE_KEYS[intensity]] if intensity and paces else None
        if target and watch and not watch[0] - TARGET_SLACK <= target <= watch[1] + TARGET_SLACK:
            intensity, target = None, None  # the watch asked for another effort than the Plan's
        parts[i] = replace(p, intensity=intensity, target=target, watch_target=watch)
    differs = bool(planned) and (
        len(bouts) != len(planned) or not all(_fits(b.distance_m, s) for b, s in zip(bouts, planned))
    )
    return LapAnalysis("ok", parts, total, len(planned), len(bouts), from_watch=True, differs=differs)


def _is_planned_rest(part: Part, rests: list[int], planned: list[dict]) -> bool:
    """Whether a lap lasts about as long as a planned timed rest (#111) and is far shorter than any planned
    rep, so a rest jogged faster or further than usual is still a rest, not a rep."""
    if planned and part.distance_m >= min(s["km"] for s in planned) * 1000 * REST_MAX_SHARE:
        return False
    return any(abs(part.moving_s - r) <= max(REST_SLACK_MIN_S, REST_SLACK * r) for r in rests)


def _work_paces(parts: list[Part], planned: list[dict], paces: dict[str, int] | None) -> tuple[float, float]:
    """The fastest and slowest pace that count as work; nothing does when nothing sets work apart.

    With planned work and paces: up to half way between the fast end of easy and the slowest planned pace.
    Otherwise the laps must fall into clearly separated speed groups; the fastest one is the work, after
    setting aside a lone short lap (a sprint) that stands above a group of several.
    """
    if planned and paces:
        return 0, (paces["easy_fast"] + max(paces[INTENSITY_PACE_KEYS[s["intensity"]]] for s in planned)) / 2
    running = sorted((p for p in parts if p.distance_m >= MIN_WORK_M and p.pace < WALK_PACE), key=lambda p: p.pace)
    gaps = [i for i in range(1, len(running)) if running[i].pace >= running[i - 1].pace * GROUP_GAP]
    if not gaps:
        return 0, 0
    first = gaps[0]
    if (first == 1 and running[0].distance_m < SPRINT_M
            and len(gaps) > 1 and gaps[1] - first > 1):
        return running[first].pace, running[gaps[1] - 1].pace
    return 0, running[first - 1].pace


def _is_length(distance_m: float, lap_m: float) -> bool:
    return abs(distance_m - lap_m) <= AUTO_LAP_TOLERANCE_M


def _auto_lap_unit(laps: list[Lap]) -> float | None:
    """The distance the watch lapped at by itself (every lap but the last is that kilometre or mile), or None."""
    if len(laps) < 3:
        return None
    return next((
        m for m in AUTO_LAP_M
        if all(_is_length(lap.distance_m, m) for lap in laps[:-1]) and laps[-1].distance_m <= m + AUTO_LAP_TOLERANCE_M
    ), None)


def _on_lap_boundaries(segments: list[dict], unit: float) -> bool:
    """Whether every planned non-E segment starts and ends where the watch lapped by itself."""
    done = 0.0
    for s in segments:
        start, done = done, done + s["km"] * 1000
        if s["intensity"] != "E" and any(
            abs(at - round(at / unit) * unit) > BOUNDARY_TOLERANCE_M for at in (start, done)
        ):
            return False
    return True


def _not_far_too_long(groups: list[tuple[bool, list[Part]]], planned: list[dict]) -> list[tuple[bool, list[Part]]]:
    """A fast first or last bout far longer than any planned segment is a warm-up or cool-down, not a rep,
    provided other bouts are of a rep's length."""
    if not planned:
        return groups
    far_m = max(s["km"] for s in planned) * 1000 * FAR_TOO_LONG
    work_at = [i for i, (work, _) in enumerate(groups) if work]
    long_at = {i for i in work_at if _join(groups[i][1], "work").distance_m > far_m}
    if len(long_at) == len(work_at):
        return groups
    ends = {work_at[0], work_at[-1]}
    return [(work and i not in (long_at & ends), parts) for i, (work, parts) in enumerate(groups)]


def _not_slower_than_the_reps(groups: list[tuple[bool, list[Part]]], planned: list[dict]) -> list[tuple[bool, list[Part]]]:
    """A warm-up or cool-down run a little under the work pace passes the work-pace cut-off. Taken from the
    ends, a fast bout clearly slower than the median one is not a rep, as long as another bout remains."""
    if not planned:
        return groups

    def pace(group: tuple[bool, list[Part]]) -> float:
        part = _join(group[1], "work")
        return part.moving_s / part.distance_m

    groups = list(groups)
    work_at = [i for i, g in enumerate(groups) if g[0]]
    if len(work_at) < 2:
        return groups
    limit = statistics.median(pace(groups[i]) for i in work_at) * WARM_UP_SLOWER
    while len(work_at) > 1 and pace(groups[work_at[0]]) > limit:
        i = work_at.pop(0)
        groups[i] = (False, groups[i][1])
    while len(work_at) > 1 and pace(groups[work_at[-1]]) > limit:
        i = work_at.pop()
        groups[i] = (False, groups[i][1])
    return groups


def _one_block_holds_the_reps(parts: list[Part], bouts: list[Part], segments: list[dict]) -> bool:
    """Whether one lap is about as long as everything from the first planned rep to the last."""
    at = [i for i, s in enumerate(segments) if s["intensity"] != "E"]
    if len(at) < 2 or len(bouts) > 1:
        return False
    span_m = sum(s["km"] for s in segments[at[0]:at[-1] + 1]) * 1000
    return any(p.distance_m >= span_m / MERGE_SLACK for p in parts)


def _why_no_reps(parts: list[Part], bouts: list[Part], segments: list[dict], unit: float | None) -> str:
    """Why the laps' boundaries cannot be taken for the reps' boundaries, or "" when they can."""
    planned = [s for s in segments if s["intensity"] != "E"]
    if planned:
        if unit:
            lines_up = (
                _on_lap_boundaries(segments, unit)
                and len(bouts) == len(planned)
                and all(_fits(b.distance_m, s) for b, s in zip(bouts, planned))
            )
            return "" if lines_up else UNALIGNED
        if _one_block_holds_the_reps(parts, bouts, segments):
            return NO_LAP_PER_REP
        longest = max(s["km"] for s in planned) * 1000 * MERGE_SLACK
        if bouts and all(b.distance_m > longest for b in bouts):
            return NO_LAP_PER_REP
        if len(bouts) > len(planned):
            return EXTRA_BOUTS
        far_m = max(s["km"] for s in planned) * 1000 * FAR_TOO_LONG
        return UNFIT_BOUT if any(b.distance_m > far_m for b in bouts) else ""
    # With no Plan to compare, per-km laps only show reps when they alternate with easy ones.
    return UNALIGNED if unit and (len(bouts) < 2 or any(b.laps > 1 for b in bouts)) else ""


def _slow_stretch_of_one_block(current: list[Part], slow: Part, after: Part, segment: dict) -> bool:
    """Whether a slow distance lap between two fast ones is part of one continuous planned segment."""
    together = sum(p.distance_m for p in current) + slow.distance_m + after.distance_m
    return (
        any(_is_length(slow.distance_m, m) for m in AUTO_LAP_M)
        and together <= segment["km"] * 1000 * MERGE_SLACK
        and slow.pace < WALK_PACE
        and all(p.elapsed_s - p.moving_s < REST_STOP_S for p in (current[-1], slow))
    )


def _bouts(parts: list[Part], fast: list[bool], planned: list[dict]) -> list[tuple[bool, list[Part]]]:
    """Group laps, adjacent work laps making one bout when they look like one effort cut in pieces:
    with a Plan, while they fit the planned segment; without one, after a lap of a kilometre or a mile."""
    groups: list[tuple[bool, list[Part]]] = []
    bouts = 0
    for i, (part, work) in enumerate(zip(parts, fast)):
        if not work and groups and groups[-1][0] and planned and fast[i + 1:i + 2] == [True]:
            current = groups[-1][1]
            if _slow_stretch_of_one_block(current, part, parts[i + 1], planned[min(bouts - 1, len(planned) - 1)]):
                current.append(part)
                continue
        if work and groups and groups[-1][0]:
            current = groups[-1][1]
            if planned:
                limit_m = planned[min(bouts - 1, len(planned) - 1)]["km"] * 1000 * MERGE_SLACK
                joins = sum(p.distance_m for p in current) + part.distance_m <= limit_m
            else:
                joins = any(_is_length(current[-1].distance_m, m) for m in AUTO_LAP_M)
            if joins and current[-1].elapsed_s - current[-1].moving_s < REST_STOP_S:
                current.append(part)
                continue
        bouts += work
        groups.append((work, [part]))
    return groups


def _fits(distance_m: float, segment: dict) -> bool:
    planned_m = segment["km"] * 1000
    return abs(distance_m - planned_m) <= max((MERGE_SLACK - 1) * planned_m, GPS_SLACK_M)


def _intensities(bouts: list[Part], planned: list[dict]) -> list[str | None]:
    """The planned intensity each bout answers to: in order when the counts agree and every bout fits,
    otherwise the next planned segment of about its length, so a missed rep does not shift the later
    targets. A bout that fits none gets none."""
    if len(bouts) == len(planned) and all(_fits(b.distance_m, s) for b, s in zip(bouts, planned)):
        return [s["intensity"] for s in planned]
    out, start = [], 0
    for bout in bouts:
        j = next((j for j in range(start, len(planned)) if _fits(bout.distance_m, planned[j])), None)
        out.append(None if j is None else planned[j]["intensity"])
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
                target=paces[INTENSITY_PACE_KEYS[intensity]] if intensity and paces else None,
            ))
            continue
        label = "warm-up" if i < work_at[0] else "cool-down" if i > work_at[-1] else "recovery"
        out.append(_join(parts, label))
    return out


def _duration(seconds: int) -> str:
    """Never m:ss: the pace check would read it as a pace the model may quote."""
    return f"{seconds} s" if seconds < 600 else f"{seconds // 60} phút {seconds % 60} giây"


def _clock(seconds: int) -> str:
    """m:ss, or h:mm:ss from an hour, for the table's time column: a pace is only read as one with /km or
    "pace" next to it, and the column has neither."""
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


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


TABLE_ROLES = {"warm-up": "Khởi động", "recovery": "Nghỉ", "cool-down": "Thả lỏng", "lap": "Lap"}


def _row(number: str, role: str, p: Part, pace: str) -> str:
    if p.diff is None:
        diff = "-"
    else:
        diff = "đúng mục tiêu" if p.diff == 0 else f"{abs(p.diff)} s/km {'chậm hơn' if p.diff > 0 else 'nhanh hơn'}"
    hr = round(p.average_heartrate) if p.average_heartrate is not None else "-"
    max_hr = round(p.max_heartrate) if p.max_heartrate is not None else "-"
    cadence = round(p.cadence_spm) if p.cadence_spm is not None else "-"
    return f"| {number} | {role} | {p.km:.2f} km | {_clock(p.moving_s)} | {pace} | {diff} | {hr} | {max_hr} | {cadence} |"


def _table(analysis: LapAnalysis) -> list[str]:
    """The parts as a Markdown table the coach copies into its reply, one row per part in running order.
    Every cell is a figure computed here, written the way the prompt's other lines write it."""
    rows = ["| Lap | Vai trò | Quãng đường | Thời gian | Pace | Lệch mục tiêu | Nhịp tim TB | Nhịp tim tối đa | Cadence (spm) |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    first, reps = 1, 0
    for p in analysis.parts:
        last = first + p.laps - 1
        number = str(first) if first == last else f"{first}-{last}"
        first = last + 1
        if p.label == "work":
            reps += 1
            role = f"Rep {reps}" + (f" ({p.intensity})" if p.intensity else "")
        else:
            role = TABLE_ROLES[p.label]
        pace = f"{format_pace(p.pace)}/km" if p.pace is not None and p.label in ("work", "lap", "warm-up") else "-"
        rows.append(_row(number, role, p, pace))
    rows.append(_row("**Tổng**", "**Cả buổi**", analysis.total, f"{format_pace(analysis.total.pace)}/km"))
    return rows


def recorded_lines(parts: list[Part], max_lines: int = MAX_LAP_LINES) -> list[str]:
    """Laps as the watch recorded them, one prompt line each."""
    out = [_line(f"lap {number}", p) for number, p in enumerate(parts[:max_lines], 1)]
    if len(parts) > max_lines:
        out.append(f"(laps {max_lines + 1}-{len(parts)} left out)")
    return out


def laps_text(analysis: LapAnalysis, max_lines: int = MAX_LAP_LINES, for_chat: bool = True) -> str:
    """The analysis of one run as a prompt shows it, with at most `max_lines` lap lines. `for_chat` adds what
    only the Plan chat needs: how to read the stored Adherence and the table to copy into the reply."""
    out = []
    if analysis.status == "no_lap_per_rep":
        out.append(
            f"Per-rep data is unavailable: {analysis.reason}. Comment on the session "
            "as a whole and never estimate rep figures. A structured workout on the watch, or the lap button "
            "at each rep, would record them next time."
        )
    elif analysis.status == "no_structure":
        out.append("No work and recovery structure detected in these laps; they are listed as recorded.")
    else:
        out.append(
            ("The reps are the steps of the workout on the runner's watch. " if analysis.from_watch
             else "Labels are the app's estimate from the laps. ")
            + ("Targets are the current training paces. " if any(r.target for r in analysis.reps)
               else "There are no target paces for these reps; give none. ")
            + ("A stored pace Adherence may have come from the run's average pace: judge pace from the reps."
               if for_chat else "")
        )
    if analysis.planned_reps:
        found = "" if analysis.status == "no_lap_per_rep" else f", found {analysis.found_reps}"
        out.append(f"Work bouts: planned {analysis.planned_reps} reps{found}.")
    if analysis.differs:
        out.append("The workout the runner ran differs from the Plan's: say so, and judge the reps as they were run.")
    for fast, slow in dict.fromkeys(p.watch_target for p in analysis.reps if p.watch_target):
        out.append(f"Pace range set on the watch for these reps: {format_pace(fast)}-{format_pace(slow)}/km.")
    out += _part_lines(analysis, max_lines)
    out += _rep_stats(analysis.reps)
    out.append(f"Whole session: {_figures(analysis.total)}" + (
        f"; HR {round(analysis.total.average_heartrate)}" if analysis.total.average_heartrate is not None else ""
    ))
    if for_chat and analysis.parts and len(analysis.parts) <= max_lines:
        out.append(
            "When you comment on this run, start with this table copied exactly as it is (Markdown, every figure "
            "already computed, the last row is the whole session; add, change or recompute none, and end the table "
            "there), then comment on the reps in prose:"
        )
        out += _table(analysis)
    return "\n".join(out)
