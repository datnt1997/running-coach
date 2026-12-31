from uuid import UUID

from psycopg import AsyncConnection

from app.agent.prompt import build_weekly_summary_messages
from app.ai.client import AIClient
from app.ai.factory import get_ai_client


async def build_weekly_summary(
    plan_id: UUID,
    week_number: int,
    conn: AsyncConnection,
    runner_id: UUID,
    client: AIClient | None = None,
) -> str:
    """Generate a human-readable weekly summary by calling Claude once.

    Fetches all activity_analyses rows for the given week and rolls them up
    into a 2-3 sentence coaching summary.
    """
    from app.db.repositories import ActivityAnalysisRepository

    if client is None:
        client = get_ai_client()

    repo = ActivityAnalysisRepository(conn, runner_id)
    analyses = await repo.list_for_week(plan_id, week_number)

    messages = build_weekly_summary_messages(week_number, analyses)
    response = await client.generate(messages)
    return response.content
