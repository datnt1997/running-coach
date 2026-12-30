"""The Runner's stored runs: upload a FIT file (or a ZIP holding one) and list them."""
import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import AsyncConnection

from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.api.ingest import AnalyseRefused, analyse_stored_run, ingest_run
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import ActivityAnalysisRepository, PlanRepository, RunRepository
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


@router.get("/runs")
async def list_runs(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    runs = await RunRepository(db, runner_id).list_recent(RUNS_LISTED)
    analyses = await ActivityAnalysisRepository(db, runner_id).by_run_ids([r.id for r in runs])
    plans = PlanRepository(db, runner_id)
    plan_id = await plans.get_latest_plan_id()
    plan_start = await plans.get_start_date(plan_id) if plan_id else None
    out = []
    for run in runs:
        analysis = analyses.get(run.id)
        km = run.distance_m / 1000
        # The button is offered when an analysis can be made: none yet (or an empty one) and a Planned workout that day.
        analysed = analysis is not None and analysis["matched_workout_id"] is not None and analysis["pace_adherence"] is not None
        can_analyse = not analysed and plan_id is not None and bool(await plans.get_workouts_for_date(plan_id, run.day))
        # Why not, for a run with no analysis: no Plan, before the Plan began, or no workout on that day.
        block = None if analysed or can_analyse else (
            "no_plan" if plan_id is None else "before_plan" if plan_start and run.day < plan_start else "no_workout"
        )
        out.append({
            "canAnalyse": can_analyse,
            "analyseBlock": block,
            "id": run.id,
            "date": run.day.isoformat(),
            "distanceKm": round(km, 2),
            "paceSecPerKm": None if run.pace_sec_per_km is None else round(run.pace_sec_per_km),
            "avgHrBpm": run.average_heartrate,
            "weather": None if run.weather is None else _weather(run.weather),
            "match": None if analysis is None or analysis["matched_workout_id"] is None else {
                "workoutType": analysis["workout_type"],
                "paceAdherence": analysis["pace_adherence"],
                "hrAdherence": analysis["hr_adherence"],
                "loadAdherence": analysis["load_adherence"],
                "mismatch": analysis["mismatch"],
            },
        })
    return {"runs": out}


@router.post("/runs/{run_id}/analyse")
async def analyse_run(
    run_id: int,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> dict:
    """Analyse a stored run that has no analysis. 404 for a run that is not the Runner's, 409 with `no_plan`,
    `no_matching_workout` or `already_analysed`, 502 `analysis_failed`; the run is unchanged in each case."""
    try:
        await analyse_stored_run(db, runner_id, run_id, ai_client)
    except LookupError:
        raise HTTPException(status_code=404, detail="run_not_found")
    except AnalyseRefused as refused:
        raise HTTPException(status_code=409, detail=refused.code)
    except Exception:
        logger.exception("Could not analyse stored run %s", run_id)
        raise HTTPException(status_code=502, detail="analysis_failed")
    return next(r for r in (await list_runs(db, runner_id))["runs"] if r["id"] == run_id)
