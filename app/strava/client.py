from datetime import datetime, timezone
from uuid import UUID

import httpx
from psycopg import AsyncConnection

from app.config import STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, STRAVA_REDIRECT_URI
from app.models.lap import Lap
from app.strava.models import ActivityDetail, AthleteProfile, RecentActivity, TokenSet

STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_API_BASE = "https://www.strava.com/api/v3"


class StravaClient:
    async def exchange_code(self, code: str) -> TokenSet:
        async with httpx.AsyncClient() as http:
            resp = await http.post(
                STRAVA_TOKEN_URL,
                data={
                    "client_id": STRAVA_CLIENT_ID,
                    "client_secret": STRAVA_CLIENT_SECRET,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": STRAVA_REDIRECT_URI,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return TokenSet(
                access_token=data["access_token"],
                refresh_token=data["refresh_token"],
                expires_at=data["expires_at"],
                athlete_id=data["athlete"]["id"],
            )

    async def refresh_token(self, refresh_token_value: str) -> TokenSet:
        async with httpx.AsyncClient() as http:
            resp = await http.post(
                STRAVA_TOKEN_URL,
                data={
                    "client_id": STRAVA_CLIENT_ID,
                    "client_secret": STRAVA_CLIENT_SECRET,
                    "refresh_token": refresh_token_value,
                    "grant_type": "refresh_token",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return TokenSet(
                access_token=data["access_token"],
                refresh_token=data["refresh_token"],
                expires_at=data["expires_at"],
            )

    async def get_activity(self, activity_id: int, access_token: str) -> ActivityDetail:
        async with httpx.AsyncClient() as http:
            resp = await http.get(
                f"{STRAVA_API_BASE}/activities/{activity_id}",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            return ActivityDetail(
                id=data["id"],
                start_date_local=data["start_date_local"],
                distance=data["distance"],
                moving_time=data["moving_time"],
                average_heartrate=data.get("average_heartrate"),
                type=data["type"],
            )

    async def get_activity_laps(self, activity_id: int, access_token: str) -> list[Lap]:
        async with httpx.AsyncClient() as http:
            resp = await http.get(
                f"{STRAVA_API_BASE}/activities/{activity_id}/laps",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            # Heart rate is not in Strava's documented Lap, so every field but distance and time is optional.
            return [
                Lap(
                    distance_m=lap["distance"],
                    moving_s=lap["moving_time"],
                    elapsed_s=lap.get("elapsed_time") or lap["moving_time"],
                    average_heartrate=lap.get("average_heartrate"),
                )
                for lap in sorted(resp.json(), key=lambda lap: lap.get("lap_index") or 0)
                if lap.get("distance") is not None and lap.get("moving_time") is not None
            ]

    async def get_athlete(self, access_token: str) -> AthleteProfile:
        async with httpx.AsyncClient() as http:
            resp = await http.get(
                f"{STRAVA_API_BASE}/athlete",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            name = " ".join(p for p in (data.get("firstname"), data.get("lastname")) if p) or None
            profile = data.get("profile")
            return AthleteProfile(name=name, profile_url=profile if profile and profile.startswith("http") else None)

    async def list_activities(self, access_token: str, limit: int = 10) -> list[RecentActivity]:
        async with httpx.AsyncClient() as http:
            resp = await http.get(
                f"{STRAVA_API_BASE}/athlete/activities",
                params={"per_page": limit},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            resp.raise_for_status()
            return [
                RecentActivity(
                    id=a["id"],
                    name=a.get("name", ""),
                    start_date_local=a["start_date_local"],
                    distance=a["distance"],
                    moving_time=a["moving_time"],
                    average_heartrate=a.get("average_heartrate"),
                    type=a["type"],
                    workout_type=a.get("workout_type"),
                )
                for a in resp.json()
            ]


def get_strava_client() -> StravaClient:
    return StravaClient()


async def get_valid_access_token(conn: AsyncConnection, runner_id: UUID, strava_client: "StravaClient | None" = None) -> str:
    """Load the stored connection, refresh if expired, return a valid access token."""
    from app.db.repositories import StravaConnectionRepository

    if strava_client is None:
        strava_client = StravaClient()

    repo = StravaConnectionRepository(conn, runner_id)
    connection = await repo.get()
    if connection is None:
        raise RuntimeError("No Strava connection found")

    now = datetime.now(timezone.utc)
    if connection["expires_at"] <= now:
        new_tokens = await strava_client.refresh_token(connection["refresh_token"])
        await repo.update_tokens(
            access_token=new_tokens.access_token,
            refresh_token=new_tokens.refresh_token,
            expires_at=datetime.fromtimestamp(new_tokens.expires_at, tz=timezone.utc),
        )
        return new_tokens.access_token

    return connection["access_token"]
