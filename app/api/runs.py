"""The Runner's stored runs: upload a FIT file (or a ZIP holding one) and list them."""
import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import AsyncConnection

from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.api.ingest import ingest_run
from app.auth import require_runner
from app.db.connection import get_db
from app.db.repositories import ActivityAnalysisRepository, RunRepository
from app.runs.fit import MAX_FILE_BYTES, RunFileError, parse_run_file
from app.timezone import runner_timezone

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
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> dict:
    """The request body is the file itself."""
    try:
        data = await _body(request)
        parsed = await asyncio.to_thread(parse_run_file, data, runner_timezone(request))
    except RunFileError as exc:
        raise HTTPException(status_code=422, detail=exc.code)
    try:
        result = await ingest_run(db, runner_id, parsed, ai_client)
    except Exception:
        logger.exception("Could not analyse an uploaded run")
        raise HTTPException(status_code=502, detail="analysis_failed")
    return {"duplicate": result.duplicate, "matched": result.matched, "added": result.added}


@router.get("/runs")
async def list_runs(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    runs = await RunRepository(db, runner_id).list_recent(RUNS_LISTED)
    analyses = await ActivityAnalysisRepository(db, runner_id).by_run_ids([r.id for r in runs])
    out = []
    for run in runs:
        analysis = analyses.get(run.id)
        km = run.distance_m / 1000
        out.append({
            "id": run.id,
            "date": run.day.isoformat(),
            "distanceKm": round(km, 2),
            "paceSecPerKm": None if run.pace_sec_per_km is None else round(run.pace_sec_per_km),
            "avgHrBpm": run.average_heartrate,
            "match": None if analysis is None or analysis["matched_workout_id"] is None else {
                "workoutType": analysis["workout_type"],
                "paceAdherence": analysis["pace_adherence"],
                "hrAdherence": analysis["hr_adherence"],
                "loadAdherence": analysis["load_adherence"],
                "mismatch": analysis["mismatch"],
            },
        })
    return {"runs": out}
