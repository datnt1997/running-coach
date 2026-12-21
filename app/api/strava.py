import logging
import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from pydantic import BaseModel

from app.agent.analyzer import build_weekly_summary
from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.api.run_analysis import store_analysis
from app import config
from app.auth import require_runner, require_session
from app.config import STRAVA_CLIENT_ID, STRAVA_REDIRECT_URI, STRAVA_WEBHOOK_VERIFY_TOKEN
from app.db.connection import get_db
from app.db.repositories import (
    ActivityAnalysisRepository,
    PlanRepository,
    RunnerRepository,
    StravaConnectionRepository,
    WeeklySummaryRepository,
)
from app.strava.client import StravaClient, get_strava_client, get_valid_access_token
from app.strava.source import RUN_TYPES, StravaRunSource, to_run

logger = logging.getLogger(__name__)

router = APIRouter()

_CSRF_COOKIE = "strava_oauth_state"
_CSRF_MAX_AGE = 600  # seconds


# ---------------------------------------------------------------------------
# OAuth
# ---------------------------------------------------------------------------


@router.get("/strava/connect", dependencies=[Depends(require_session)])
async def strava_connect() -> RedirectResponse:
    state = secrets.token_urlsafe(32)
    params = {
        "client_id": STRAVA_CLIENT_ID,
        "redirect_uri": STRAVA_REDIRECT_URI,
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": "activity:read_all",
        "state": state,
    }
    url = f"https://www.strava.com/oauth/authorize?{urlencode(params)}"
    response = RedirectResponse(url=url, status_code=302)
    response.set_cookie(_CSRF_COOKIE, state, httponly=True, max_age=_CSRF_MAX_AGE, samesite="lax")
    return response


@router.get("/strava/callback", dependencies=[Depends(require_session)])
async def strava_callback(
    request: Request,
    code: str,
    state: str,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    strava_client: StravaClient = Depends(get_strava_client),
) -> RedirectResponse:
    expected = request.cookies.get(_CSRF_COOKIE)
    if not expected or not secrets.compare_digest(expected, state):
        raise HTTPException(status_code=403, detail="Invalid OAuth state")

    tokens = await strava_client.exchange_code(code)
    repo = StravaConnectionRepository(db, runner_id)
    try:
        await repo.upsert(
            athlete_id=tokens.athlete_id,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_at=datetime.fromtimestamp(tokens.expires_at, tz=timezone.utc),
        )
        await db.commit()
    except UniqueViolation:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This Strava athlete is connected to another runner")

    # The SPA only exists after `npm run build`; fall back to the plain page at "/".
    spa_built = (config.FRONTEND_DIST / "index.html").is_file()
    response = RedirectResponse(url="/app/strava?connected=1" if spa_built else "/?connected=1", status_code=302)
    response.delete_cookie(_CSRF_COOKIE)
    return response


@router.get("/strava/status", dependencies=[Depends(require_session)])
async def strava_status(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    row = await StravaConnectionRepository(db, runner_id).get()
    if row is None:
        return {"connected": False, "athlete_id": None}
    return {"connected": True, "athlete_id": row["strava_athlete_id"]}


@router.get("/strava/overview", dependencies=[Depends(require_session)])
async def strava_overview(
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    strava_client: StravaClient = Depends(get_strava_client),
) -> dict:
    """The athlete and their latest runs, fetched live from Strava, with our analysis where one exists."""
    row = await StravaConnectionRepository(db, runner_id).get()
    if row is None:
        return {"connected": False, "athlete": None, "activities": []}
    athlete = {"id": row["strava_athlete_id"], "name": None, "profile_url": None}
    try:
        token = await get_valid_access_token(db, runner_id, strava_client)
        await db.commit()  # a refreshed token is stored
        try:
            profile = await strava_client.get_athlete(token)
            athlete.update(name=profile.name, profile_url=profile.profile_url)
        except Exception:
            logger.warning("Could not read the Strava athlete profile", exc_info=True)
        recent = await strava_client.list_activities(token, limit=20)
    except Exception:
        logger.exception("Strava overview failed")
        raise HTTPException(status_code=502, detail="Could not reach Strava.")
    runs = [a for a in recent if a.type in RUN_TYPES][:10]
    analyses = await ActivityAnalysisRepository(db, runner_id).by_strava_ids([a.id for a in runs])
    activities = []
    for a in runs:
        analysis = analyses.get(a.id)
        km = a.distance / 1000
        activities.append({
            "id": a.id,
            "name": a.name,
            "date": a.start_date_local[:10],
            "distance_km": round(km, 2),
            "pace_sec_per_km": round(a.moving_time / km) if km > 0 else None,
            "avg_hr_bpm": a.average_heartrate,
            "match": None if analysis is None or analysis["matched_workout_id"] is None else {
                "workout_type": analysis["workout_type"],
                "pace_adherence": analysis["pace_adherence"],
                "hr_adherence": analysis["hr_adherence"],
                "load_adherence": analysis["load_adherence"],
            },
        })
    return {"connected": True, "athlete": athlete, "activities": activities}


@router.post("/strava/disconnect", dependencies=[Depends(require_session)])
async def strava_disconnect(
    db: AsyncConnection = Depends(get_db), runner_id: UUID = Depends(require_runner)
) -> dict:
    await StravaConnectionRepository(db, runner_id).delete()
    await db.commit()
    return {"connected": False}


# ---------------------------------------------------------------------------
# Webhook
# ---------------------------------------------------------------------------


@router.get("/strava/webhook")
async def strava_webhook_validate(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
) -> dict:
    if hub_verify_token != STRAVA_WEBHOOK_VERIFY_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid verify token")
    return {"hub.challenge": hub_challenge}


class _WebhookEvent(BaseModel):
    object_type: str
    object_id: int
    aspect_type: str
    owner_id: int
    subscription_id: int | None = None
    event_time: int | None = None
    updates: dict = {}


@router.post("/strava/webhook")
async def strava_webhook_event(
    event: _WebhookEvent,
    background_tasks: BackgroundTasks,
    strava_client: StravaClient = Depends(get_strava_client),
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> Response:
    if event.aspect_type == "create" and event.object_type == "activity":
        background_tasks.add_task(
            _process_activity, event.object_id, event.owner_id, strava_client, ai_client
        )
    return Response(status_code=200)


SYNC_MAX_NEW = 10  # runs analysed per sync call; run it again for more


@router.post("/strava/sync", dependencies=[Depends(require_session)])
async def strava_sync(
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    strava_client: StravaClient = Depends(get_strava_client),
    ai_client: AIClient = Depends(get_ai_client_dep),
) -> dict:
    """Match and analyse the latest runs that are not stored yet (the webhook only sees new ones)."""
    if await StravaConnectionRepository(db, runner_id).get() is None:
        raise HTTPException(status_code=409, detail="Strava is not connected.")
    plan_id = await PlanRepository(db, runner_id).get_latest_plan_id()
    if plan_id is None:
        raise HTTPException(status_code=409, detail="There is no Plan to match runs against.")
    try:
        token = await get_valid_access_token(db, runner_id, strava_client)
        await db.commit()
        recent = await strava_client.list_activities(token, limit=50)
    except Exception:
        logger.exception("Strava sync failed to read activities")
        raise HTTPException(status_code=502, detail="Could not reach Strava.")
    runs = [a for a in recent if a.type in RUN_TYPES]
    repo = ActivityAnalysisRepository(db, runner_id)
    known = await repo.by_strava_ids([a.id for a in runs])
    todo = [a for a in runs if a.id not in known]
    synced = matched = 0
    for a in todo[:SYNC_MAX_NEW]:
        try:
            match = await store_analysis(db, runner_id, plan_id, to_run(a), ai_client, strava=True)
            await db.commit()
        except UniqueViolation:
            await db.rollback()  # the webhook stored it first
            continue
        except Exception:
            logger.exception("Sync could not store activity %s", a.id)
            await db.rollback()
            continue
        synced += 1
        matched += 1 if match.matched else 0
    return {"synced": synced, "matched": matched, "remaining": max(len(todo) - SYNC_MAX_NEW, 0)}


async def _process_activity(
    activity_id: int,
    athlete_id: int,
    strava_client: StravaClient,
    ai_client: AIClient,
) -> None:
    from app.db.connection import get_pool

    pool = get_pool()
    async with pool.connection() as conn:
        try:
            runner_id = await RunnerRepository(conn).find_runner_id_by_strava_athlete(athlete_id)
            if runner_id is None:
                # Acknowledged to Strava, but no Runner owns this athlete: change nothing.
                logger.warning("Ignoring event for unknown Strava athlete %s", athlete_id)
                return
            run = await StravaRunSource(conn, runner_id, strava_client).get(activity_id)
            plan_id = await PlanRepository(conn, runner_id).get_latest_plan_id()
            if plan_id is None:
                logger.warning("No training plan found; skipping activity %s", activity_id)
                return

            match = await store_analysis(conn, runner_id, plan_id, run, ai_client, strava=True)

            if match.matched and match.workout is not None:
                try:
                    summary = await build_weekly_summary(
                        plan_id, match.workout.week_number, conn, runner_id, ai_client, strava=True
                    )
                    await WeeklySummaryRepository(conn, runner_id).upsert(
                        plan_id, match.workout.week_number, summary
                    )
                except Exception as exc:
                    logger.error("Weekly summary failed: %s", exc)

            await conn.commit()

        except Exception as exc:
            logger.error("Error processing activity %s: %s", activity_id, exc, exc_info=True)
