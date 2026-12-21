"""Pulls the key owner's new runs from Garmin into the same ingest step as an upload."""
import asyncio
import logging
from datetime import date, timedelta, tzinfo
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from psycopg import AsyncConnection

from app import config
from app.ai.client import AIClient
from app.ai.factory import get_ai_client_dep
from app.api.ingest import IngestResult, analyse_waiting, ingest_run
from app.auth import normalize_email, require_runner, require_session
from app.db.connection import get_db
from app.db.repositories import GarminSyncRepository
from app.garmin.client import GarminClient, GarminError, get_garmin_client
from app.runs.fit import RunFileError, parse_run_file
from app.timezone import runner_timezone, runner_today

logger = logging.getLogger(__name__)

router = APIRouter()

SYNC_DAYS = 28  # how far back a pull looks, so the first one does not analyse years of history
SYNC_MAX_NEW = 10  # activities taken in per call; the SPA calls again while any remain
SYNC_INTERVAL_SECONDS = 5 * 60
RETRY_SECONDS = {"rate_limited": 30 * 60}  # other outcomes wait SYNC_INTERVAL_SECONDS
_LEASE_SECONDS = 10 * 60  # a pull that died frees the next one after this


def _owner_email() -> str:
    first = next((e for e in (config.ALLOWED_EMAILS or "").split(",") if e.strip()), "")
    return normalize_email(config.GARMIN_OWNER_EMAIL or first)


def owner_garmin(
    email: str = Depends(require_session), client: GarminClient | None = Depends(get_garmin_client)
) -> GarminClient | None:
    """The key's client for its owner, None for every other Runner. The only way to reach the key."""
    return client if normalize_email(email) == _owner_email() else None


async def _status(repo: GarminSyncRepository, garmin: GarminClient | None) -> dict:
    if garmin is None:
        return {"available": False, "error": None, "syncedAt": None}
    error, synced_at = await repo.state()
    return {"available": True, "error": error, "syncedAt": synced_at.isoformat() if synced_at else None}


@router.get("/garmin/status")
async def status(
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    garmin: GarminClient | None = Depends(owner_garmin),
) -> dict:
    return await _status(GarminSyncRepository(db, runner_id), garmin)


async def _take_in(
    db: AsyncConnection, runner_id: UUID, garmin: GarminClient, activity_id: int, tz: tzinfo, ai_client: AIClient
) -> IngestResult:
    data = await garmin.download(activity_id)
    return await ingest_run(db, runner_id, await asyncio.to_thread(parse_run_file, data, tz), ai_client)


@router.post("/garmin/sync")
async def sync(
    request: Request,
    db: AsyncConnection = Depends(get_db),
    runner_id: UUID = Depends(require_runner),
    garmin: GarminClient | None = Depends(owner_garmin),
    ai_client: AIClient = Depends(get_ai_client_dep),
    today: date = Depends(runner_today),
) -> dict:
    repo = GarminSyncRepository(db, runner_id)
    synced = matched = remaining = 0  # remaining: never tried, and a call now would take them
    if garmin is not None and await repo.claim(_LEASE_SECONDS):
        await db.commit()
        error = None
        try:
            ids = await garmin.running_activities(today - timedelta(days=SYNC_DAYS))
            attempted = await repo.attempted(ids)
            await db.commit()  # no transaction stays open while downloading
            untried = [i for i in reversed(ids) if i not in attempted]  # oldest first
            # What failed before comes last, so it cannot hold back what was never tried.
            failed = sorted((i for i in ids if attempted.get(i)), key=attempted.get)
            remaining = max(len(untried) - SYNC_MAX_NEW, 0)
            for activity_id in (untried + failed)[:SYNC_MAX_NEW]:
                try:
                    result = await _take_in(db, runner_id, garmin, activity_id, runner_timezone(request), ai_client)
                except GarminError as exc:
                    if exc.code != "unavailable":
                        raise
                    error = exc.code  # this file only; the rest are still worth a try
                    await repo.fail(activity_id)
                    await db.commit()
                    continue
                except RunFileError as exc:  # it will not read any better next time
                    logger.info("Garmin activity %s is not a run we can read: %s", activity_id, exc.code)
                    await repo.take(activity_id)
                    await db.commit()
                    continue
                except Exception:  # not taken, so a later pull downloads and analyses it
                    logger.exception("Could not take in Garmin activity %s", activity_id)
                    await db.rollback()
                    await repo.fail(activity_id)
                    await db.commit()
                    continue
                await repo.take(activity_id)
                await db.commit()
                synced += 1
                matched += result.matched
        except GarminError as exc:
            logger.warning("Garmin pull stopped: %s", exc.code)
            error = exc.code
            remaining = 0  # the rest wait like the pull itself
        await db.commit()
        # Runs taken in before there was a Plan are not downloaded again, only analysed.
        matched += await analyse_waiting(db, runner_id, ai_client)
        # the rest may follow at once
        await repo.finish(error, 0 if remaining else RETRY_SECONDS.get(error, SYNC_INTERVAL_SECONDS))
    answer = await _status(repo, garmin)
    await db.commit()
    return {**answer, "synced": synced, "matched": matched, "remaining": remaining}
