"""A Garmin Personal API held in memory."""
from datetime import date

from app.garmin.client import GarminClient, GarminError, get_garmin_client
from app.main import app


class FakeGarminClient(GarminClient):
    """`files` by activity id, newest first (the order Garmin lists them). `fail` is the code every
    call raises; `fail_download` maps an activity id to the code its download raises."""

    def __init__(self, files: dict[int, bytes] | None = None, fail: str | None = None,
                 fail_download: dict[int, str] | None = None):
        self.files = files or {}
        self.fail = fail
        self.fail_download = fail_download or {}
        self.listed_since: list[date] = []
        self.downloads: list[int] = []

    async def running_activities(self, since: date) -> list[int]:
        self.listed_since.append(since)
        if self.fail:
            raise GarminError(self.fail)
        return list(self.files)

    async def download(self, activity_id: int) -> bytes:
        self.downloads.append(activity_id)
        if activity_id in self.fail_download:
            raise GarminError(self.fail_download[activity_id])
        return self.files[activity_id]


def use_garmin(client: GarminClient) -> GarminClient:
    """Serve `client` as the configured key's client; the client fixtures clear the override."""
    app.dependency_overrides[get_garmin_client] = lambda: client
    return client
