"""What the Long run limit may be today, given the runs the Runner really did (pure Python).

The limit of the Daniels share (`long_run_limit_km`) is raised for a Runner whose longest recent run is longer,
but only while their runs prove it. The proof is read from the stored runs, never from the number given when
the Goal was made, and it is checked again every time the Plan is read, so a Runner who stops running loses the
raise without anyone rebuilding the Plan.

Windows come from Daniels' tables on time off (Table 15.1, p. 382; Table 15.2, p. 384): up to 5 days without
running leaves fitness and volume unchanged (group I); from 6 days on the volume to return to drops to 50-75%
(group II, to 28 days). The 28-day window of the longest run is the edge between groups II and III. The window
for the longest run is our choice; the book does not give one.
"""

from datetime import date, timedelta

from app.agent.skeleton import RACE_KM
from app.agent.validation import long_run_limit_km, long_run_pace_sec_per_km
from app.models.run import Run

PROOF_WINDOW_DAYS = 28  # the longest run counts when it was this recent
MAX_DAYS_OFF = 5  # Table 15.1: up to 5 days off changes nothing


def proven_longest_km(runs: list[Run], today: date) -> float | None:
    """The longest run of the last PROOF_WINDOW_DAYS days, or None: no run in the window, or the Runner has
    not run for more than MAX_DAYS_OFF days (a day off is a whole day between the last run and today)."""
    recent = [r for r in runs if today - timedelta(days=PROOF_WINDOW_DAYS - 1) <= r.day <= today]
    if not recent:
        return None
    if max((today - max(r.day for r in recent)).days - 1, 0) > MAX_DAYS_OFF:
        return None
    return round(max(r.distance_m for r in recent) / 1000, 1)


def clamp_week_limits(weeks: list[dict], distance: str, vdot: float | None, proven_km: float | None) -> list[dict]:
    """`weeks` with each stored Long run limit held to what the Runner's runs allow now: the smaller of the
    stored limit and the formula on the week's volume with today's proof. It only ever lowers a limit; a raise
    is stored when the skeleton is built or rebased. A week without a stored limit is left as it is."""
    pace = long_run_pace_sec_per_km(vdot)
    out = []
    for w in weeks:
        stored, volume = w.get("long_run_limit_km"), w.get("weekly_volume_km")
        if stored is None or volume is None:
            out.append(w)
            continue
        basis = volume - RACE_KM[distance] if w.get("kind") == "race" else volume
        out.append({**w, "long_run_limit_km": min(stored, long_run_limit_km(basis, pace, distance, proven_km))})
    return out
