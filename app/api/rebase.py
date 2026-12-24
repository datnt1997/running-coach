"""Rebase of the remaining skeleton weeks (#83, ADR 0003), run when the Plan is read and after a VDOT refresh."""
import hashlib
import json
import logging
from datetime import date, timedelta
from uuid import UUID

from psycopg import AsyncConnection

from app.agent.skeleton import week_start
from app.agent.rebase import adherence_diverged, completed_detailed_weeks, rebase_reasons, rebase_weeks
from app.db.repositories import GoalRepository, PlanRepository
from app.api.long_run import proven_long_run_km
from app.runs.source import RunSource

logger = logging.getLogger(__name__)

VDOT_EPSILON = 0.001  # the VDOT is stored as REAL: anything beyond float noise is a change


async def _trigger(
    db: AsyncConnection, runner_id: UUID, plan: dict, goal: dict, run_source: RunSource, today: date
) -> dict | None:
    """Which rule fires now, with the current weekly distance to rebase from; None when neither does."""
    vdot, built_on = goal["vdot"], plan["skeleton_vdot"]
    if vdot is not None and (built_on is None or abs(vdot - built_on) > VDOT_EPSILON):
        return {"trigger": "vdot", "through_week": None, "weekly_km": float(goal["weekly_km"] or 0),
                "details": {"from_vdot": built_on, "to_vdot": vdot}}
    done = completed_detailed_weeks(plan["weeks"], plan["start_date"], today)
    if not done or done[-1]["week_number"] <= await PlanRepository(db, runner_id).last_adherence_week(plan["id"]):
        return None
    if not await run_source.has_runs():  # no runs known at all: actual km cannot be measured
        return None
    actual = 0.0
    for w in done:
        first = week_start(plan["start_date"], w["week_number"])
        actual += await run_source.km_between(first, first + timedelta(days=6))
    diverged, ratio = adherence_diverged(done, actual)
    if not diverged:
        return None
    return {"trigger": "adherence", "through_week": done[-1]["week_number"], "weekly_km": actual / len(done),
            "details": {"weeks": [w["week_number"] for w in done], "actual_km": round(actual, 1),
                        "planned_km": round(sum(w["weekly_volume_km"] for w in done), 1), "ratio": round(ratio, 3)}}


def _fingerprint(plan: dict, goal: dict, fired: dict, proven: float | None) -> str:
    """Everything that decides a Rebase's verdict: what fired and the Goal and weeks it is built from. A refused
    Rebase stores it, so a read on the same inputs can skip the lock and the rebuild (the verdict is the same)."""
    inputs = {
        "trigger": fired["trigger"], "through_week": fired["through_week"], "weekly_km": round(fired["weekly_km"], 3),
        "goal": [goal["distance"], str(goal["race_date"]), goal["vdot"], goal["longest_run_km"],
                 goal["weekly_availability"], goal["recent_peak_weekly_km"]],
        "weeks": [[w["week_number"], w["kind"], w["detailed"], w["weekly_volume_km"], w["long_run_limit_km"]]
                  for w in plan["weeks"]],
        "start": str(plan["start_date"]), "proven_long_run_km": proven,
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()


async def rebase_if_diverged(
    db: AsyncConnection, runner_id: UUID, plan: dict, run_source: RunSource, today: date
) -> dict:
    """Rebase the Plan's skeleton-only weeks when the Goal's VDOT was refreshed or the recent actual km drifted
    from the Weekly volume, then return the Plan as it is now. Never fails the read; a failure is logged."""
    if all(w["detailed"] for w in plan["weeks"]):
        return plan
    plans = PlanRepository(db, runner_id)
    try:
        goal = await GoalRepository(db, runner_id).get(plan["goal_id"])
        fired = await _trigger(db, runner_id, plan, goal, run_source, today) if goal is not None else None
        if fired is None:
            return plan
        proven = await proven_long_run_km(run_source, today)
        last = await plans.last_rebase(plan["id"])
        if last and last["status"] == "refused" and last["details"].get("fingerprint") == _fingerprint(plan, goal, fired, proven):
            return plan  # refused on these very inputs: the verdict cannot differ, so no lock and no rebuild
        await db.rollback()  # end the read's transaction; decide again under the Plan's lock
        await plans.lock_plan(plan["id"])
        plan = await plans.get_plan(plan["id"])
        goal = await GoalRepository(db, runner_id).get(plan["goal_id"])
        fired = await _trigger(db, runner_id, plan, goal, run_source, today)
        if fired is not None:
            await _apply(plans, plan, goal, fired, proven)
        await db.commit()
        return await plans.get_plan(plan["id"])
    except Exception:
        logger.error("Rebase of plan %s failed; the Plan is left as it was", plan["id"], exc_info=True)
        await db.rollback()
        return await plans.get_plan(plan["id"]) or plan


async def _apply(plans: PlanRepository, plan: dict, goal: dict, fired: dict, proven: float | None) -> None:
    new = rebase_weeks(
        distance=goal["distance"], race_date=goal["race_date"], vdot=goal["vdot"],
        weekly_availability=goal["weekly_availability"], weekly_km=fired["weekly_km"],
        longest_run_km=float(goal["longest_run_km"] or 0), weeks=plan["weeks"], plan_start=plan["start_date"],
        recent_peak_km=goal["recent_peak_weekly_km"], proven_long_run_km=proven,
    )
    old = {w["week_number"]: w for w in plan["weeks"]}
    changed = [
        w for w in new
        if abs(w.weekly_volume_km - old[w.week_number]["weekly_volume_km"]) > 1e-6
        or w.long_run_limit_km != old[w.week_number]["long_run_limit_km"]
    ]
    details = {**fired["details"], "weekly_km": round(fired["weekly_km"], 1),
               "changes": {str(w.week_number): {"from": old[w.week_number]["weekly_volume_km"], "to": w.weekly_volume_km}
                           for w in changed}}
    reasons = rebase_reasons(new, goal["weekly_availability"], plan["weeks"], weekly_km=fired["weekly_km"],
                             longest_run_km=float(goal["longest_run_km"] or 0),
                             recent_peak_km=goal["recent_peak_weekly_km"])
    if reasons:
        # Refused like an edit that breaks a limit: nothing changes, and skeleton_vdot stays so the next read
        # tries again. The refusal is logged once per distinct cause, not on every read.
        last = await plans.last_rebase(plan["id"])
        if last and (last["status"], last["trigger"], last["through_week"], last["details"].get("reasons")) == (
            "refused", fired["trigger"], fired["through_week"], reasons,
        ):
            await plans.refresh_last_rebase_fingerprint(plan["id"], _fingerprint(plan, goal, fired, proven))
            return
        logger.warning("Rebase of plan %s refused: %s", plan["id"], reasons)
        await plans.log_rebase(plan["id"], fired["trigger"], "refused", fired["through_week"],
                               {**details, "reasons": reasons, "fingerprint": _fingerprint(plan, goal, fired, proven)})
        return
    await plans.apply_rebase(plan["id"], goal["vdot"], [(w.week_number, w.weekly_volume_km, w.long_run_limit_km) for w in changed])
    if changed:
        logger.info("Rebased plan %s (%s): weeks %s", plan["id"], fired["trigger"], [w.week_number for w in changed])
        await plans.log_rebase(plan["id"], fired["trigger"], "applied", fired["through_week"], details)
    elif fired["through_week"] is not None:
        # Evaluated, nothing to change: record the week so it is not evaluated on every read, and tell nobody.
        await plans.log_rebase(plan["id"], fired["trigger"], "applied", fired["through_week"], details, seen=True)
