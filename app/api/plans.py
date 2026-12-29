from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection

from datetime import date

from app.agent.skeleton import RACE_KM
from app.agent.week_detail import is_due
from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.api.week_detailing import bring_up_to_date, detail_weeks, redo_weeks
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import PlanRepository, ProfileRepository
from app.hr_zones import profile_zones, target_zone
from app.models.plan import PlanRebase, PlanResponse, PlanWeek, WorkoutSession
from app.runs.stored import get_run_source
from app.runs.source import RunSource
from app.segments import km_segments
from app.timezone import runner_today
from app.vdot import INTENSITY_PACE_KEYS, RACE_METERS, format_pace, training_paces, vdot_from_race

router = APIRouter()


def target_paces(segments: list[dict] | None, vdot: float | None) -> list[dict] | None:
    """The pace of each intensity a workout runs at, from the Goal's VDOT: the quality intensities (M, T, I, R) in
    running order, and the E range only for a run that has nothing faster. Python works them out, as for the prompts."""
    if not vdot or not segments:
        return None
    paces = training_paces(float(vdot))
    quality = list(dict.fromkeys(s["intensity"] for s in km_segments(segments) if s["intensity"] in INTENSITY_PACE_KEYS))
    if quality:
        return [{"intensity": i, "pace": f"{format_pace(paces[INTENSITY_PACE_KEYS[i]])}/km"} for i in quality]
    return [{"intensity": "E", "pace": f"{format_pace(paces['easy_fast'])}–{format_pace(paces['easy_slow'])}/km"}]


def target_vdot(distance: str | None, target_time: str | None) -> float | None:
    """The VDOT a race of `distance` run in `target_time` (h:mm:ss) is worth, to one decimal; None if unknown."""
    if distance not in RACE_METERS or not target_time:
        return None
    try:
        h, m, s = (int(part) for part in str(target_time).split(":"))
    except ValueError:
        return None
    seconds = h * 3600 + m * 60 + s
    return round(vdot_from_race(RACE_METERS[distance], seconds), 1) if seconds > 0 else None


def build_plan_response(plan: dict, zones: list[dict] | None = None) -> PlanResponse:
    """Assemble a PlanResponse from the joined plan/workout rows."""
    weeks_map: dict[int, PlanWeek] = {}
    phase_breakdown: dict[str, int] = {}

    for w in plan.get("weeks") or []:
        weeks_map[w["week_number"]] = PlanWeek(
            week_number=w["week_number"], phase=w["phase"], workouts=[], detailed=w["detailed"], detail_failed=w["detail_failed"],
            redo_pending=w["redo_pending"], redo_failed=w["redo_failed"],
            weekly_volume_km=w["weekly_volume_km"], long_run_limit_km=w["long_run_limit_km"], kind=w["kind"],
            race_km=RACE_KM.get(plan.get("distance")) if w["kind"] == "race" else None,
        )
        phase_breakdown[w["phase"]] = phase_breakdown.get(w["phase"], 0) + 1

    for row in plan["workouts"]:
        week_number = row["week_number"]
        phase = row["phase"]
        week = weeks_map.get(week_number)
        if week is None:
            week = PlanWeek(week_number=week_number, phase=phase, workouts=[])
            weeks_map[week_number] = week
            phase_breakdown[phase] = phase_breakdown.get(phase, 0) + 1

        distance = row["distance_km"]
        week.workouts.append(
            WorkoutSession(
                day=row["day_of_week"],
                type=row["workout_type"],
                distance_km=float(distance) if distance is not None else 0.0,
                pace_zone=row["pace_zone"] or "",
                notes=row["notes"],
                segments=row.get("segments"),
                strides=bool(row.get("strides")),
                target_zone=target_zone(row["workout_type"], zones),
                target_paces=target_paces(row.get("segments"), plan.get("vdot")),
            )
        )

    weeks = [weeks_map[n] for n in sorted(weeks_map)]

    notice = plan.get("rebase_notice")
    return PlanResponse(
        plan_id=str(plan["id"]),
        goal_id=str(plan["goal_id"]),
        summary=plan["summary"],
        start_date=plan["start_date"],
        language=plan["language"],
        total_weeks=plan["total_weeks"],
        phase_breakdown=phase_breakdown,
        weeks=weeks,
        zones_available=zones is not None,
        vdot=round(float(plan["vdot"]), 1) if plan.get("vdot") else None,
        target_vdot=target_vdot(plan.get("distance"), plan.get("target_time")),
        target_time=str(plan["target_time"]) if plan.get("target_time") else None,
        rebase=PlanRebase(
            id=str(notice["id"]), trigger=notice["trigger"], created_at=notice["created_at"],
            weeks=sorted(int(n) for n in notice["details"].get("changes", {})),
        ) if notice else None,
    )


@router.get("/plan/{plan_id}", response_model=PlanResponse)
async def get_plan(
    plan_id: UUID,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> PlanResponse:
    repo = PlanRepository(db, runner_id)
    plan = await repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "plan_not_found", "message": "Plan not found"},
        )
    plan = await bring_up_to_date(db, runner_id, plan, ai_client, run_source, today)
    zones = profile_zones(await ProfileRepository(db, runner_id).get())
    return build_plan_response(plan, zones)


@router.post("/plan/{plan_id}/weeks/{week_number}/detail", response_model=PlanResponse)
async def retry_week_detail(
    plan_id: UUID,
    week_number: int,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> PlanResponse:
    """Retry detailing one skeleton-only week by hand (the runner's Thử lại). A detailed week is left alone."""
    repo = PlanRepository(db, runner_id)
    plan = await repo.get_plan(plan_id)
    week = next((w for w in plan["weeks"] if w["week_number"] == week_number), None) if plan else None
    if week is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "week_not_found", "message": "Plan week not found"},
        )
    if not week["detailed"]:
        if not week["detail_failed"] and not is_due(week, plan["start_date"], today):
            raise HTTPException(
                status_code=409,
                detail={"error": "week_not_due", "message": "This week is not due to be detailed yet."},
            )
        await db.rollback()
        if not await detail_weeks(db, runner_id, plan, [week_number], ai_client, run_source, today):
            raise HTTPException(
                status_code=502,
                detail={"error": "week_detail_failed", "message": "The week could not be detailed. Try again."},
            )
        plan = await repo.get_plan(plan_id)
    zones = profile_zones(await ProfileRepository(db, runner_id).get())
    return build_plan_response(plan, zones)


@router.post("/plan/{plan_id}/redo", response_model=PlanResponse)
async def redo_next_weeks(
    plan_id: UUID,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
    run_source: RunSource = Depends(get_run_source),
    today: date = Depends(runner_today),
) -> PlanResponse:
    """Redo the next weeks a VDOT refresh is waiting on, and nothing else: the Plan page calls this while weeks
    are `redoPending`, without retrying failed detailing on every call."""
    plan = await PlanRepository(db, runner_id).get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail={"error": "plan_not_found", "message": "Plan not found"})
    plan = await redo_weeks(db, runner_id, plan, ai_client, run_source, today)
    zones = profile_zones(await ProfileRepository(db, runner_id).get())
    return build_plan_response(plan, zones)


@router.post("/plan/{plan_id}/rebase/dismiss")
async def dismiss_rebase_notice(
    plan_id: UUID, db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner),
) -> dict:
    """The runner has read the rebase notice; it is not shown again."""
    repo = PlanRepository(db, runner_id)
    if not await repo.lock_plan(plan_id):
        raise HTTPException(status_code=404, detail={"error": "plan_not_found", "message": "Plan not found"})
    dismissed = await repo.dismiss_rebase_notices(plan_id)
    await db.commit()
    return {"dismissed": dismissed}
