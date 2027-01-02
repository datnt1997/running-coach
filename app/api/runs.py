"""The Runner's stored runs: upload a FIT file (or a ZIP holding one) and list them."""
import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import AsyncConnection

from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.agent.run_comment import lap_table, read_laps
from app.api.ingest import ingest_run
from app.api.plans import target_paces
from app.api.run_comment import comment_on_run, day_match, load_run
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import ActivityAnalysisRepository, PlanRepository, RunRepository
from app.models.run import Run
from app.models.weather import RunWeather
from app.runs.fit import MAX_FILE_BYTES, RunFileError, parse_run_file
from app.timezone import runner_timezone
from app.weather.client import WeatherClient, get_weather_client

logger = logging.getLogger(__name__)

router = APIRouter()

RUNS_LISTED = 20


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise RunFileError("too_large")
    return bytes(data)


@router.post("/runs/upload")
async def upload_run(
    request: Request,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    weather: WeatherClient | None = Depends(get_weather_client),
) -> dict:
    """The request body is the file itself."""
    try:
        data = await _body(request)
        parsed = await asyncio.to_thread(parse_run_file, data, runner_timezone(request))
    except RunFileError as exc:
        raise HTTPException(status_code=422, detail=exc.code)
    result = await ingest_run(db, runner_id, parsed, weather)
    return {"duplicate": result.duplicate, "matched": result.matched, "added": result.added}


def _weather(weather: RunWeather) -> dict:
    return {
        "temperatureStartC": weather.temperature_start_c,
        "temperatureEndC": weather.temperature_end_c,
        "humidityStartPct": weather.humidity_start_pct,
        "humidityEndPct": weather.humidity_end_pct,
        "windKmh": weather.wind_kmh,
        "windFromDeg": weather.wind_from_deg,
        "apparentStartC": weather.apparent_start_c,
        "apparentEndC": weather.apparent_end_c,
    }


def _match(analysis: dict | None) -> dict | None:
    if analysis is None or analysis["matched_workout_id"] is None:
        return None
    return {
        "workoutType": analysis["workout_type"],
        "paceAdherence": analysis["pace_adherence"],
        "hrAdherence": analysis["hr_adherence"],
        "loadAdherence": analysis["load_adherence"],
        "mismatch": analysis["mismatch"],
    }


def _summary(run: Run, analysis: dict | None) -> dict:
    return {
        "id": run.id,
        "date": run.day.isoformat(),
        "distanceKm": round(run.distance_m / 1000, 2),
        "paceSecPerKm": None if run.pace_sec_per_km is None else round(run.pace_sec_per_km),
        "avgHrBpm": run.average_heartrate,
        "weather": None if run.weather is None else _weather(run.weather),
        "match": _match(analysis),
    }


@router.get("/runs")
async def list_runs(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    runs = await RunRepository(db, runner_id).list_recent(RUNS_LISTED)
    analyses = await ActivityAnalysisRepository(db, runner_id).by_run_ids([r.id for r in runs])
    plans = PlanRepository(db, runner_id)
    plan_id = await plans.get_latest_plan_id()
    plan_start = await plans.get_start_date(plan_id) if plan_id else None
    shown = {r.id: (await day_match(plans, plan_id, r, analyses.get(r.id)))[1] for r in runs}
    return {"runs": [
        {
            **_summary(run, shown[run.id]),
            "commented": run.comment is not None,
            "beforePlan": plan_start is not None and run.day < plan_start,
        }
        for run in runs
    ]}


async def _detail(db: AsyncConnection, runner_id: UUID, run_id: int) -> dict:
    context = await load_run(db, runner_id, run_id)
    planned = context.match.workout
    return {
        **_summary(context.run, context.shown),
        "movingSeconds": context.run.moving_s,
        "comment": context.run.comment,
        "planned": None if planned is None else {
            "type": planned.workout_type,
            "distanceKm": planned.distance_km,
            "paceZone": planned.pace_zone,
            "targetPaces": target_paces(planned.segments, context.vdot),
        },
        "laps": lap_table(context.laps, read_laps(context.laps, planned, context.vdot)),
    }


@router.get("/runs/{run_id}")
async def get_run(
    run_id: int, db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    """One run with the day's Planned workout, its Lap table and its stored comment. No AI call."""
    try:
        return await _detail(db, runner_id, run_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="run_not_found")


@router.post("/runs/{run_id}/comment")
async def comment_run(
    run_id: int,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> dict:
    """Comment on a run from its Laps ("Nhận xét buổi này"), judging its Adherence when the day has a Planned
    workout; asking again replaces both. 404 for a run that is not the Runner's, 502 `comment_failed`, with
    the run unchanged."""
    try:
        await comment_on_run(db, runner_id, run_id, ai_client)
    except LookupError:
        raise HTTPException(status_code=404, detail="run_not_found")
    except Exception:
        logger.exception("Could not comment on stored run %s", run_id)
        raise HTTPException(status_code=502, detail="comment_failed")
    return await _detail(db, runner_id, run_id)
