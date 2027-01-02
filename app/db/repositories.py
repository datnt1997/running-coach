from datetime import date, datetime, timedelta
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import class_row, dict_row
from psycopg.types.json import Jsonb

from app.models.goal import GoalRequest
from app.models.lap import Lap
from app.models.record import RunRecord
from app.models.run import Run
from app.models.weather import RunWeather
from app.models.plan import PlannedWorkout


def _parse_target_time(target_time: str) -> timedelta:
    parts = [int(p) for p in target_time.split(":")]
    if len(parts) == 3:
        hours, minutes, seconds = parts
    elif len(parts) == 2:
        hours, minutes, seconds = 0, parts[0], parts[1]
    else:
        raise ValueError(f"Invalid target_time format: {target_time!r}")
    return timedelta(hours=hours, minutes=minutes, seconds=seconds)


class GoalRepository:
    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def insert(self, goal: GoalRequest) -> UUID:
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO user_goals
                    (distance, target_time, race_date,
                     weekly_availability, injury_history, vdot,
                     weekly_km, longest_run_km, runner_id, recent_peak_weekly_km)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    goal.distance,
                    _parse_target_time(goal.target_time),
                    goal.race_date,
                    Jsonb([d.model_dump(by_alias=True) for d in goal.weekly_availability]),
                    goal.injury_history,
                    goal.vdot,
                    goal.weekly_km,
                    goal.longest_run_km,
                    self.runner_id,
                    goal.recent_peak_weekly_km,
                ),
            )
            row = await cur.fetchone()
            return row[0]

    async def get(self, goal_id: UUID) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM user_goals WHERE id = %s AND runner_id = %s",
                (goal_id, self.runner_id),
            )
            return await cur.fetchone()

    async def update_fitness(self, goal_id: UUID, vdot: float, weekly_km: float, longest_run_km: float) -> bool:
        """A runner-initiated VDOT refresh (fitness chat): new VDOT and current load. False when not this runner's."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE user_goals SET vdot = %s, weekly_km = %s, longest_run_km = %s WHERE id = %s AND runner_id = %s",
                (vdot, weekly_km, longest_run_km, goal_id, self.runner_id),
            )
            return cur.rowcount == 1

    async def update_status(self, goal_id: UUID, status: str) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE user_goals SET plan_status = %s WHERE id = %s AND runner_id = %s",
                (status, goal_id, self.runner_id),
            )

    async def list_all(self) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, distance, target_time, race_date, vdot,
                       weekly_availability, plan_status, created_at
                FROM user_goals
                WHERE runner_id = %s
                ORDER BY created_at DESC
                """,
                (self.runner_id,),
            )
            return await cur.fetchall()

    async def delete(self, goal_id: UUID) -> bool:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM user_goals WHERE id = %s AND runner_id = %s",
                (goal_id, self.runner_id),
            )
            if await cur.fetchone() is None:
                return False
            # Null out FK references from activity_analyses to workouts being deleted
            await cur.execute(
                """
                UPDATE activity_analyses SET matched_workout_id = NULL
                WHERE runner_id = %s AND matched_workout_id IN (
                    SELECT ws.id FROM workout_sessions ws
                    JOIN training_plans tp ON ws.plan_id = tp.id
                    WHERE tp.goal_id = %s AND tp.runner_id = %s
                )
                """,
                (self.runner_id, goal_id, self.runner_id),
            )
            await cur.execute(
                "DELETE FROM weekly_summaries WHERE runner_id = %s"
                " AND plan_id IN (SELECT id FROM training_plans WHERE goal_id = %s AND runner_id = %s)",
                (self.runner_id, goal_id, self.runner_id),
            )
            await cur.execute(
                "DELETE FROM workout_sessions"
                " WHERE plan_id IN (SELECT id FROM training_plans WHERE goal_id = %s AND runner_id = %s)",
                (goal_id, self.runner_id),
            )
            await cur.execute(
                "DELETE FROM training_plans WHERE goal_id = %s AND runner_id = %s",
                (goal_id, self.runner_id),
            )
            await cur.execute(
                "DELETE FROM user_goals WHERE id = %s AND runner_id = %s RETURNING id",
                (goal_id, self.runner_id),
            )
            row = await cur.fetchone()
            return row is not None


class MatchedDayError(Exception):
    """A Planned day cannot be replaced: a run is matched to it."""

    def __init__(self, week: int, day: str):
        super().__init__(f"week {week} {day} has a matched run")
        self.week, self.day = week, day


REDO_RETRY_AFTER_SECONDS = 300  # a week whose redo failed waits this long before it is tried again

# A Detailed week a VDOT refresh still has to redo (#87), and whether it may be tried now.
_REDO_WAITING = "redo_requested_at IS NOT NULL AND detailed_at IS NOT NULL"
_REDO_DUE = f"(redo_failed_at IS NULL OR redo_failed_at <= now() - interval '{REDO_RETRY_AFTER_SECONDS} seconds')"


def _float_week_rows(rows: list[dict]) -> list[dict]:
    """Turn the NUMERIC Weekly volume and Long run limit of `plan_weeks` rows into floats."""
    for r in rows:
        for k in ("weekly_volume_km", "long_run_limit_km"):
            r[k] = None if r[k] is None else float(r[k])
    return rows


# The calendar date of a workout row (`ws`) in its Plan (`tp`).
_WORKOUT_DATE = """(tp.start_date + (
    (ws.week_number - 1) * 7 +
    CASE ws.day_of_week
        WHEN 'Mon' THEN 0 WHEN 'Tue' THEN 1 WHEN 'Wed' THEN 2
        WHEN 'Thu' THEN 3 WHEN 'Fri' THEN 4 WHEN 'Sat' THEN 5
        WHEN 'Sun' THEN 6 ELSE 0 END
))"""


class PlanRepository:
    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def insert_plan(
        self,
        goal_id: UUID,
        total_weeks: int,
        summary: str,
        start_date: date | None = None,
        language: str = "vi",
    ) -> UUID:
        if start_date is None:
            start_date = date.today() - timedelta(days=date.today().weekday())
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO training_plans (goal_id, total_weeks, summary, start_date, language, runner_id, skeleton_vdot)
                SELECT g.id, %s, %s, %s, %s, g.runner_id, g.vdot FROM user_goals g
                WHERE g.id = %s AND g.runner_id = %s
                RETURNING id
                """,
                (total_weeks, summary, start_date, language, goal_id, self.runner_id),
            )
            row = await cur.fetchone()
            if row is None:
                raise LookupError("Goal not found for this runner")
            return row[0]

    async def insert_workout(
        self,
        plan_id: UUID,
        week_number: int,
        phase: str,
        day: str,
        workout_type: str,
        distance_km: float | None,
        pace_zone: str | None,
        notes: str | None,
        segments: list[dict] | None = None,
        strides: bool = False,
    ) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO workout_sessions
                    (plan_id, week_number, phase, day_of_week, workout_type,
                     distance_km, pace_zone, notes, segments, strides)
                SELECT tp.id, %s, %s, %s, %s, %s, %s, %s, %s, %s FROM training_plans tp
                WHERE tp.id = %s AND tp.runner_id = %s
                """,
                (
                    week_number,
                    phase,
                    day,
                    workout_type,
                    distance_km,
                    pace_zone,
                    notes,
                    Jsonb(segments) if segments else None,
                    bool(strides),
                    plan_id,
                    self.runner_id,
                ),
            )
            if cur.rowcount != 1:
                raise LookupError("Plan not found for this runner")

    async def insert_week(
        self,
        plan_id: UUID,
        week_number: int,
        phase: str,
        weekly_volume_km: float,
        long_run_limit_km: float | None,
        kind: str,
    ) -> None:
        """Record a week's skeleton; it has no workouts until `mark_detailed`."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO plan_weeks
                    (plan_id, runner_id, week_number, phase, weekly_volume_km, long_run_limit_km, kind)
                SELECT tp.id, tp.runner_id, %s, %s, %s, %s, %s FROM training_plans tp
                WHERE tp.id = %s AND tp.runner_id = %s
                """,
                (week_number, phase, weekly_volume_km, long_run_limit_km, kind, plan_id, self.runner_id),
            )
            if cur.rowcount != 1:
                raise LookupError("Plan not found for this runner")

    async def mark_detailed(self, plan_id: UUID, week_number: int) -> bool:
        """Mark a week's workouts as written. Idempotent; False when the week is not this runner's."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_weeks SET detailed_at = COALESCE(detailed_at, now()), detail_failed_at = NULL,"
                " redo_requested_at = NULL"
                " WHERE plan_id = %s AND week_number = %s AND runner_id = %s",
                (plan_id, week_number, self.runner_id),
            )
            return cur.rowcount == 1

    async def lock_skeleton_weeks(self, plan_id: UUID, week_numbers: list[int]) -> list[dict]:
        """Lock the still skeleton-only weeks among `week_numbers` and return them in order.

        A concurrent caller waits here; when it gets the lock the first caller has detailed the
        week, so the re-checked `detailed_at IS NULL` no longer matches and it gets nothing.
        The lock lasts until the connection commits or rolls back.
        """
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT week_number, phase, weekly_volume_km, long_run_limit_km, kind FROM plan_weeks"
                " WHERE plan_id = %s AND runner_id = %s AND week_number = ANY(%s) AND detailed_at IS NULL"
                " ORDER BY week_number FOR UPDATE",
                (plan_id, self.runner_id, week_numbers),
            )
            rows = await cur.fetchall()
        return _float_week_rows(rows)

    async def mark_detail_failed(self, plan_id: UUID, week_numbers: list[int]) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_weeks SET detail_failed_at = now()"
                " WHERE plan_id = %s AND runner_id = %s AND week_number = ANY(%s) AND detailed_at IS NULL",
                (plan_id, self.runner_id, week_numbers),
            )

    async def request_redo(self, plan_id: UUID, today: date) -> None:
        """Ask for every week that starts after `today` to be rewritten once it is Detailed. A skeleton-only
        week is included so that one being detailed right now, on the old VDOT, is redone too; `mark_detailed`
        clears the request of a week detailed afterwards."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_weeks pw SET redo_requested_at = now(), redo_failed_at = NULL FROM training_plans tp"
                " WHERE tp.id = pw.plan_id AND tp.id = %s AND tp.runner_id = %s"
                " AND tp.start_date + (pw.week_number - 1) * 7 > %s",
                (plan_id, self.runner_id, today),
            )

    async def lock_redo_weeks(self, plan_id: UUID) -> list[dict]:
        """Lock the Detailed weeks waiting to be redone that may be tried now and return them in order.
        A concurrent caller waits here and then finds them redone, or failed and waiting."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT week_number, phase, weekly_volume_km, long_run_limit_km, kind, redo_failed_at FROM plan_weeks"
                f" WHERE plan_id = %s AND runner_id = %s AND {_REDO_WAITING} AND {_REDO_DUE}"
                " ORDER BY week_number FOR UPDATE",
                (plan_id, self.runner_id),
            )
            rows = await cur.fetchall()
        return _float_week_rows(rows)

    async def mark_redo_failed(self, plan_id: UUID, week_numbers: list[int]) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_weeks SET redo_failed_at = clock_timestamp()"
                " WHERE plan_id = %s AND runner_id = %s AND week_number = ANY(%s)",
                (plan_id, self.runner_id, week_numbers),
            )

    async def clear_redo(self, plan_id: UUID, week_numbers: list[int]) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_weeks SET redo_requested_at = NULL"
                " WHERE plan_id = %s AND runner_id = %s AND week_number = ANY(%s)",
                (plan_id, self.runner_id, week_numbers),
            )

    async def edited_weeks(self, plan_id: UUID) -> set[int]:
        """Weeks an applied Plan chat edit changed."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT DISTINCT (c->>'week')::int FROM plan_edits, jsonb_array_elements(changes) c"
                " WHERE plan_id = %s AND runner_id = %s AND status = 'applied'",
                (plan_id, self.runner_id),
            )
            return {row[0] for row in await cur.fetchall()}

    async def _lock_unmatched_workouts(
        self, cur, plan_id: UUID, week: int, day: str | None = None
    ) -> list[UUID] | None:
        """Lock the workout rows of a week, or of one `day` of it, and return their ids; None when one has a
        matched Activity. A run being matched to one of them waits (its foreign key needs the row) or has
        already landed."""
        query = (
            "SELECT ws.id FROM workout_sessions ws JOIN training_plans tp ON tp.id = ws.plan_id"
            " WHERE tp.id = %s AND tp.runner_id = %s AND ws.week_number = %s"
        )
        params = [plan_id, self.runner_id, week]
        if day is not None:
            query += " AND ws.day_of_week = %s"
            params.append(day)
        await cur.execute(query + " FOR UPDATE OF ws", params)
        ids = [row[0] for row in await cur.fetchall()]
        await cur.execute(
            "SELECT 1 FROM activity_analyses WHERE matched_workout_id = ANY(%s) AND runner_id = %s LIMIT 1",
            (ids, self.runner_id),
        )
        return None if await cur.fetchone() is not None else ids

    async def delete_week_workouts(self, plan_id: UUID, week: int) -> bool:
        """Remove a week's Planned workouts to write them again. False, changing nothing, when one has a
        matched Activity."""
        async with self.conn.cursor() as cur:
            ids = await self._lock_unmatched_workouts(cur, plan_id, week)
            if ids is None:
                return False
            await cur.execute(
                "DELETE FROM workout_sessions ws USING training_plans tp"
                " WHERE ws.plan_id = tp.id AND tp.runner_id = %s AND ws.id = ANY(%s)",
                (self.runner_id, ids),
            )
        return True

    async def lock_plan(self, plan_id: UUID) -> bool:
        """Lock the Plan row until commit, so two rebases of one Plan run one after the other."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM training_plans WHERE id = %s AND runner_id = %s FOR UPDATE", (plan_id, self.runner_id)
            )
            return await cur.fetchone() is not None

    async def apply_rebase(self, plan_id: UUID, new_vdot: float | None, volumes: list[tuple[int, float, float | None]]) -> None:
        """Set the VDOT the skeleton is now built on and rewrite the Weekly volume and Long run limit of
        skeleton-only weeks (a Detailed week never changes: the UPDATE is guarded by detailed_at IS NULL)."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE training_plans SET skeleton_vdot = %s WHERE id = %s AND runner_id = %s",
                (new_vdot, plan_id, self.runner_id),
            )
            for week_number, volume, limit in volumes:
                await cur.execute(
                    "UPDATE plan_weeks SET weekly_volume_km = %s, long_run_limit_km = %s, detail_failed_at = NULL"
                    " WHERE plan_id = %s AND runner_id = %s AND week_number = %s AND detailed_at IS NULL",
                    (volume, limit, plan_id, self.runner_id, week_number),
                )

    async def log_rebase(
        self, plan_id: UUID, trigger: str, status: str, through_week: int | None, details: dict,
        seen: bool = False,
    ) -> None:
        """Log a rebase; `seen` records it as already told (no notice), e.g. an evaluation that changed nothing."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO plan_rebases (plan_id, runner_id, trigger, status, through_week, details, seen_at)"
                " SELECT tp.id, tp.runner_id, %s, %s, %s, %s, CASE WHEN %s THEN now() END FROM training_plans tp"
                " WHERE tp.id = %s AND tp.runner_id = %s",
                (trigger, status, through_week, Jsonb(details), seen, plan_id, self.runner_id),
            )
            if cur.rowcount != 1:
                raise LookupError("Plan not found for this runner")

    async def last_rebase(self, plan_id: UUID) -> dict | None:
        """The Plan's latest rebase log row (trigger, status, through_week, details), or None."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT trigger, status, through_week, details FROM plan_rebases"
                " WHERE plan_id = %s AND runner_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
                (plan_id, self.runner_id),
            )
            return await cur.fetchone()

    async def refresh_last_rebase_fingerprint(self, plan_id: UUID, fingerprint: str) -> None:
        """Point the Plan's latest rebase log row at the inputs just evaluated (a repeated refusal is not logged again)."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_rebases SET details = details || jsonb_build_object('fingerprint', %s::text)"
                " WHERE id = (SELECT id FROM plan_rebases WHERE plan_id = %s AND runner_id = %s"
                " ORDER BY created_at DESC, id DESC LIMIT 1)",
                (fingerprint, plan_id, self.runner_id),
            )

    async def last_adherence_week(self, plan_id: UUID) -> int:
        """The latest completed week an adherence rebase (applied or refused) already looked at; 0 if none."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT COALESCE(max(through_week), 0) FROM plan_rebases"
                " WHERE plan_id = %s AND runner_id = %s AND trigger = 'adherence'",
                (plan_id, self.runner_id),
            )
            return (await cur.fetchone())[0]

    async def get_rebase_notice(self, plan_id: UUID) -> dict | None:
        """The latest applied rebase the runner has not been told about (not yet dismissed), or None."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, trigger, details, created_at FROM plan_rebases"
                " WHERE plan_id = %s AND runner_id = %s AND status = 'applied' AND seen_at IS NULL"
                " ORDER BY created_at DESC LIMIT 1",
                (plan_id, self.runner_id),
            )
            return await cur.fetchone()

    async def dismiss_rebase_notices(self, plan_id: UUID) -> int:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE plan_rebases SET seen_at = now()"
                " WHERE plan_id = %s AND runner_id = %s AND status = 'applied' AND seen_at IS NULL",
                (plan_id, self.runner_id),
            )
            return cur.rowcount

    async def get_weeks(self, plan_id: UUID) -> list[dict]:
        """The Plan's weeks in order, each with `detailed`. A week that has workouts but no row
        (a Plan stored before plan_weeks) is reported detailed, with no volume."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"""
                SELECT week_number, phase, weekly_volume_km, long_run_limit_km, kind,
                       detailed_at IS NOT NULL AS detailed, detailed_at,
                       detail_failed_at IS NOT NULL AS detail_failed, detail_failed_at,
                       {_REDO_WAITING} AND {_REDO_DUE} AS redo_pending,
                       {_REDO_WAITING} AND NOT {_REDO_DUE} AS redo_failed
                FROM plan_weeks WHERE plan_id = %s AND runner_id = %s
                UNION ALL
                SELECT ws.week_number, min(ws.phase), NULL, NULL, NULL, true, NULL, false, NULL, false, false
                FROM workout_sessions ws JOIN training_plans tp ON tp.id = ws.plan_id
                WHERE ws.plan_id = %s AND tp.runner_id = %s
                  AND NOT EXISTS (SELECT 1 FROM plan_weeks pw
                                  WHERE pw.plan_id = ws.plan_id AND pw.week_number = ws.week_number)
                GROUP BY ws.week_number
                ORDER BY week_number
                """,
                (plan_id, self.runner_id, plan_id, self.runner_id),
            )
            rows = await cur.fetchall()
        return _float_week_rows(rows)

    async def get_plan(self, plan_id: UUID) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, goal_id, total_weeks, summary, start_date, language, skeleton_vdot,
                       (SELECT distance FROM user_goals g WHERE g.id = goal_id) AS distance,
                       (SELECT target_time FROM user_goals g WHERE g.id = goal_id) AS target_time,
                       (SELECT vdot FROM user_goals g WHERE g.id = goal_id) AS vdot
                FROM training_plans
                WHERE id = %s AND runner_id = %s
                """,
                (plan_id, self.runner_id),
            )
            plan = await cur.fetchone()
            if plan is None:
                return None

            await cur.execute(
                """
                SELECT week_number, phase, day_of_week, workout_type,
                       distance_km, pace_zone, notes, segments, strides
                FROM workout_sessions
                WHERE plan_id = %s
                ORDER BY week_number,
                    CASE day_of_week
                        WHEN 'Mon' THEN 1
                        WHEN 'Tue' THEN 2
                        WHEN 'Wed' THEN 3
                        WHEN 'Thu' THEN 4
                        WHEN 'Fri' THEN 5
                        WHEN 'Sat' THEN 6
                        WHEN 'Sun' THEN 7
                        ELSE 8
                    END
                """,
                (plan_id,),
            )
            workout_rows = await cur.fetchall()

        plan["workouts"] = workout_rows
        plan["weeks"] = await self.get_weeks(plan_id)
        plan["rebase_notice"] = await self.get_rebase_notice(plan_id)
        return plan

    async def get_plan_by_goal_id(self, goal_id: UUID) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, goal_id, total_weeks, summary, start_date, language, skeleton_vdot,"
                " (SELECT distance FROM user_goals g WHERE g.id = goal_id) AS distance,"
                " (SELECT target_time FROM user_goals g WHERE g.id = goal_id) AS target_time,"
                " (SELECT vdot FROM user_goals g WHERE g.id = goal_id) AS vdot FROM training_plans"
                " WHERE goal_id = %s AND runner_id = %s",
                (goal_id, self.runner_id),
            )
            plan = await cur.fetchone()
            if plan is None:
                return None
            await cur.execute(
                """
                SELECT week_number, phase, day_of_week, workout_type,
                       distance_km, pace_zone, notes, segments, strides
                FROM workout_sessions
                WHERE plan_id = %s
                ORDER BY week_number,
                    CASE day_of_week
                        WHEN 'Mon' THEN 1 WHEN 'Tue' THEN 2 WHEN 'Wed' THEN 3
                        WHEN 'Thu' THEN 4 WHEN 'Fri' THEN 5 WHEN 'Sat' THEN 6
                        WHEN 'Sun' THEN 7 ELSE 8
                    END
                """,
                (plan["id"],),
            )
            plan["workouts"] = await cur.fetchall()
        plan["weeks"] = await self.get_weeks(plan["id"])
        plan["rebase_notice"] = await self.get_rebase_notice(plan["id"])
        return plan

    async def get_latest_plan_id(self) -> UUID | None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT id FROM training_plans WHERE runner_id = %s ORDER BY created_at DESC LIMIT 1",
                (self.runner_id,),
            )
            row = await cur.fetchone()
            return row[0] if row else None

    async def get_start_date(self, plan_id: UUID) -> date | None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT start_date FROM training_plans WHERE id = %s AND runner_id = %s", (plan_id, self.runner_id)
            )
            row = await cur.fetchone()
            return row[0] if row else None

    async def get_workouts_for_date(
        self, plan_id: UUID, activity_date: date
    ) -> list[PlannedWorkout]:
        return await self._planned_workouts(f"tp.id = %s AND {_WORKOUT_DATE} = %s", (plan_id, activity_date))

    async def get_workout(self, workout_id: UUID) -> PlannedWorkout | None:
        found = await self._planned_workouts("ws.id = %s", (workout_id,))
        return found[0] if found else None

    async def _planned_workouts(self, where: str, params: tuple) -> list[PlannedWorkout]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"""
                SELECT ws.id, ws.workout_type, ws.distance_km, ws.pace_zone,
                       ws.week_number, ws.phase, ws.segments, ws.strides,
                       {_WORKOUT_DATE} AS workout_date
                FROM workout_sessions ws
                JOIN training_plans tp ON ws.plan_id = tp.id
                WHERE tp.runner_id = %s AND {where}
                """,
                (self.runner_id, *params),
            )
            rows = await cur.fetchall()
        return [
            PlannedWorkout(
                id=row["id"],
                date=row["workout_date"],
                workout_type=row["workout_type"],
                distance_km=float(row["distance_km"]) if row["distance_km"] else 0.0,
                pace_zone=row["pace_zone"] or "",
                week_number=row["week_number"],
                phase=row["phase"],
                segments=row["segments"],
                strides=row["strides"],
            )
            for row in rows
        ]


    async def matched_days(self, plan_id: UUID) -> set[tuple[int, str]]:
        """(week, day) of Planned workouts that already have an Activity matched to them."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT DISTINCT ws.week_number, ws.day_of_week FROM activity_analyses aa"
                " JOIN workout_sessions ws ON ws.id = aa.matched_workout_id"
                " JOIN training_plans tp ON tp.id = ws.plan_id"
                " WHERE tp.id = %s AND tp.runner_id = %s",
                (plan_id, self.runner_id),
            )
            return {(row[0], row[1]) for row in await cur.fetchall()}

    async def lock_plan(self, plan_id: UUID) -> bool:
        """Hold the Plan row until commit so two edits never interleave."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM training_plans WHERE id = %s AND runner_id = %s FOR UPDATE",
                (plan_id, self.runner_id),
            )
            return await cur.fetchone() is not None

    async def replace_day(self, plan_id: UUID, week: int, day: str, workouts: list[dict]) -> None:
        """Replace one day's Planned workouts, keeping the week's phase.

        The day's rows are locked first, so a run being matched to one of them waits
        (its foreign key needs the row) or has already landed; then the day is checked
        for matched runs again. Raises MatchedDayError if one has, changing nothing.
        """
        async with self.conn.cursor() as cur:
            if await self._lock_unmatched_workouts(cur, plan_id, week, day) is None:
                raise MatchedDayError(week, day)
            await cur.execute(
                "SELECT ws.phase FROM workout_sessions ws JOIN training_plans tp ON tp.id = ws.plan_id"
                " WHERE tp.id = %s AND tp.runner_id = %s AND ws.week_number = %s LIMIT 1",
                (plan_id, self.runner_id, week),
            )
            row = await cur.fetchone()
            phase = row[0] if row else "base"
            await cur.execute(
                "DELETE FROM workout_sessions ws USING training_plans tp"
                " WHERE ws.plan_id = tp.id AND tp.id = %s AND tp.runner_id = %s"
                " AND ws.week_number = %s AND ws.day_of_week = %s",
                (plan_id, self.runner_id, week, day),
            )
        for w in workouts:
            await self.insert_workout(
                plan_id, week, phase, day, w["type"], w["distanceKm"], w["paceZone"], w["notes"],
                w.get("segments"), bool(w.get("strides")),
            )


class ActivityAnalysisRepository:
    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def insert(
        self,
        run_id: int,
        matched_workout_id: UUID | None,
        activity_date: date,
        distance_km: float,
        avg_pace_per_km: timedelta | None,
        avg_hr_zone: str | None,
        pace_adherence: str | None,
        hr_adherence: str | None,
        load_adherence: str | None,
        mismatch: bool,
        avg_hr_bpm: float | None = None,
    ) -> UUID:
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO activity_analyses
                    (run_id, matched_workout_id, activity_date,
                     distance_km, avg_pace_per_km, avg_hr_zone,
                     pace_adherence, hr_adherence, load_adherence, mismatch, runner_id,
                     avg_hr_bpm)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    run_id,
                    matched_workout_id,
                    activity_date,
                    distance_km,
                    avg_pace_per_km,
                    avg_hr_zone,
                    pace_adherence,
                    hr_adherence,
                    load_adherence,
                    mismatch,
                    self.runner_id,
                    avg_hr_bpm,
                ),
            )
            row = await cur.fetchone()
            return row[0]

    async def delete_for_run(self, run_id: int) -> None:
        """Drop the run's analysis so it can be made again (#110)."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM activity_analyses WHERE run_id = %s AND runner_id = %s", (run_id, self.runner_id)
            )

    async def by_run_ids(self, run_ids: list[int]) -> dict[int, dict]:
        """Analyses of these stored runs, keyed by run id, with the matched workout's type."""
        if not run_ids:
            return {}
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT aa.run_id, aa.pace_adherence, aa.hr_adherence, aa.load_adherence,
                       aa.mismatch, aa.matched_workout_id, ws.workout_type,
                       ws.distance_km AS planned_distance_km
                FROM activity_analyses aa
                LEFT JOIN workout_sessions ws ON aa.matched_workout_id = ws.id
                WHERE aa.runner_id = %s AND aa.run_id = ANY(%s)
                """,
                (self.runner_id, run_ids),
            )
            return {r["run_id"]: r for r in await cur.fetchall()}

    async def list_for_week(self, plan_id: UUID, week_number: int | None = None) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            if week_number is not None:
                await cur.execute(
                    "SELECT start_date FROM training_plans WHERE id = %s AND runner_id = %s",
                    (plan_id, self.runner_id),
                )
                plan_row = await cur.fetchone()
                if plan_row is None:
                    return []
                start_date = plan_row["start_date"]
                week_start = start_date + timedelta(days=(week_number - 1) * 7)
                week_end = week_start + timedelta(days=6)

                await cur.execute(
                    """
                    SELECT aa.id, aa.run_id, aa.matched_workout_id,
                           aa.activity_date, aa.distance_km, aa.avg_pace_per_km,
                           aa.avg_hr_zone, aa.avg_hr_bpm, aa.pace_adherence, aa.hr_adherence,
                           aa.load_adherence, aa.mismatch, aa.created_at,
                           ws.day_of_week, ws.workout_type,
                           ws.distance_km AS planned_distance_km,
                           ws.pace_zone, ws.phase
                    FROM activity_analyses aa
                    LEFT JOIN workout_sessions ws ON aa.matched_workout_id = ws.id
                    WHERE aa.runner_id = %s AND aa.activity_date BETWEEN %s AND %s
                    ORDER BY aa.activity_date
                    """,
                    (self.runner_id, week_start, week_end),
                )
            else:
                await cur.execute(
                    """
                    SELECT aa.id, aa.run_id, aa.matched_workout_id,
                           aa.activity_date, aa.distance_km, aa.avg_pace_per_km,
                           aa.avg_hr_zone, aa.avg_hr_bpm, aa.pace_adherence, aa.hr_adherence,
                           aa.load_adherence, aa.mismatch, aa.created_at,
                           ws.day_of_week, ws.workout_type,
                           ws.distance_km AS planned_distance_km,
                           ws.pace_zone, ws.phase
                    FROM activity_analyses aa
                    LEFT JOIN workout_sessions ws ON aa.matched_workout_id = ws.id
                    WHERE aa.runner_id = %s
                    ORDER BY aa.activity_date DESC
                    """,
                    (self.runner_id,),
                )
            return await cur.fetchall()


class RunRepository:
    """The Runner's stored runs, their laps and records."""

    _COLUMNS = "id, day, distance_m, moving_s, average_heartrate, weather, comment"

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def save(self, parsed) -> tuple[int, bool, bool]:
        """Store a `ParsedRun` with its laps and records. Returns its id, whether it is new, and whether a run
        already stored got data it lacked. A run already stored stays as it is, but gets the records it has none
        of, and the maximum heart rate, cadence and workout step of the laps that have none."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO runs (runner_id, started_at, day, distance_m, moving_s, average_heartrate)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (runner_id, started_at) DO NOTHING
                RETURNING id
                """,
                (self.runner_id, parsed.started_at, parsed.day, parsed.distance_m, parsed.moving_s,
                 parsed.average_heartrate),
            )
            row = await cur.fetchone()
            if row is None:
                await cur.execute(
                    "SELECT id FROM runs WHERE runner_id = %s AND started_at = %s",
                    (self.runner_id, parsed.started_at),
                )
                run_id = (await cur.fetchone())[0]
                added = await self._save_records(run_id, parsed.records)
                added = await self._fill_lap_extras(run_id, parsed.laps) or added
                return run_id, False, added
            run_id = row[0]
            await self._save_records(run_id, parsed.records)
            await cur.executemany(
                "INSERT INTO run_laps (run_id, runner_id, position, distance_m, moving_s, elapsed_s,"
                " average_heartrate, max_heartrate, average_cadence_spm, intensity, workout_step, target_fast, target_slow)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (run_id, self.runner_id, position, lap.distance_m, lap.moving_s, lap.elapsed_s,
                     lap.average_heartrate, lap.max_heartrate, lap.average_cadence_spm,
                     lap.intensity, lap.workout_step, lap.target_fast, lap.target_slow)
                    for position, lap in enumerate(parsed.laps, 1)
                ],
            )
        return run_id, True, False

    async def set_weather(self, run_id: int, weather: RunWeather) -> bool:
        """Whether it was stored: not when the run has its weather already."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE runs SET weather = %s WHERE id = %s AND runner_id = %s AND weather IS NULL",
                (Jsonb(weather.model_dump()), run_id, self.runner_id),
            )
            return cur.rowcount > 0

    async def set_comment(self, run_id: int, comment: str) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE runs SET comment = %s WHERE id = %s AND runner_id = %s", (comment, run_id, self.runner_id)
            )

    async def _fill_lap_extras(self, run_id: int, laps: list[Lap]) -> bool:
        """Give a lap stored without its maximum heart rate and cadence, or without its workout step, the ones
        in the file received again."""
        filled = 0
        async with self.conn.cursor() as cur:
            for position, lap in enumerate(laps, 1):
                if lap.workout_step is not None:
                    await cur.execute(
                        "UPDATE run_laps SET intensity = %s, workout_step = %s, target_fast = %s, target_slow = %s"
                        " WHERE run_id = %s AND runner_id = %s AND position = %s AND workout_step IS NULL",
                        (lap.intensity, lap.workout_step, lap.target_fast, lap.target_slow,
                         run_id, self.runner_id, position),
                    )
                    filled += cur.rowcount
                if lap.max_heartrate is None and lap.average_cadence_spm is None:
                    continue
                await cur.execute(
                    "UPDATE run_laps SET max_heartrate = %s, average_cadence_spm = %s"
                    " WHERE run_id = %s AND runner_id = %s AND position = %s"
                    " AND max_heartrate IS NULL AND average_cadence_spm IS NULL",
                    (lap.max_heartrate, lap.average_cadence_spm, run_id, self.runner_id, position),
                )
                filled += cur.rowcount
        return filled > 0

    async def _save_records(self, run_id: int, records: list[RunRecord]) -> bool:
        """Whether these records were stored: not when the run has records already."""
        if not records:
            return False
        async with self.conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO run_records (run_id, runner_id, time_s, distance_m) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (run_id) DO NOTHING",
                (run_id, self.runner_id, [r.time_s for r in records], [r.distance_m for r in records]),
            )
            return cur.rowcount > 0

    async def records(self, run_id: int) -> list[RunRecord]:
        """In order; empty for a run stored without records."""
        async with self.conn.cursor(row_factory=class_row(RunRecord)) as cur:
            await cur.execute(
                "SELECT t.time_s, t.distance_m FROM run_records,"
                " unnest(time_s, distance_m) WITH ORDINALITY AS t(time_s, distance_m, position)"
                " WHERE run_id = %s AND runner_id = %s ORDER BY t.position",
                (run_id, self.runner_id),
            )
            return await cur.fetchall()

    async def lock(self, run_id: int) -> None:
        """Hold this run until the transaction ends."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM runs WHERE id = %s AND runner_id = %s FOR UPDATE", (run_id, self.runner_id)
            )

    async def stored_before_the_latest_plan_without_analysis(self) -> list[int]:
        """Oldest first."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                SELECT r.id FROM runs r
                WHERE r.runner_id = %s
                  AND r.created_at < (SELECT max(created_at) FROM training_plans WHERE runner_id = r.runner_id)
                  AND NOT EXISTS (SELECT 1 FROM activity_analyses aa WHERE aa.run_id = r.id)
                ORDER BY r.started_at
                """,
                (self.runner_id,),
            )
            return [row[0] for row in await cur.fetchall()]

    async def get(self, run_id: int) -> Run | None:
        async with self.conn.cursor(row_factory=class_row(Run)) as cur:
            await cur.execute(
                f"SELECT {self._COLUMNS} FROM runs WHERE id = %s AND runner_id = %s", (run_id, self.runner_id)
            )
            return await cur.fetchone()

    async def list_recent(self, limit: int) -> list[Run]:
        """The Runner's latest runs, newest first."""
        async with self.conn.cursor(row_factory=class_row(Run)) as cur:
            await cur.execute(
                f"SELECT {self._COLUMNS} FROM runs WHERE runner_id = %s ORDER BY started_at DESC LIMIT %s",
                (self.runner_id, limit),
            )
            return await cur.fetchall()

    async def list_between(self, first: date, last: date) -> list[Run]:
        """The Runner's runs from `first` to `last`, both included, oldest first."""
        async with self.conn.cursor(row_factory=class_row(Run)) as cur:
            await cur.execute(
                f"SELECT {self._COLUMNS} FROM runs WHERE runner_id = %s AND day BETWEEN %s AND %s"
                " ORDER BY started_at",
                (self.runner_id, first, last),
            )
            return await cur.fetchall()

    async def laps(self, run_id: int) -> list[Lap]:
        async with self.conn.cursor(row_factory=class_row(Lap)) as cur:
            await cur.execute(
                "SELECT distance_m, moving_s, elapsed_s, average_heartrate, max_heartrate, average_cadence_spm,"
                " intensity, workout_step, target_fast, target_slow FROM run_laps"
                " WHERE run_id = %s AND runner_id = %s ORDER BY position",
                (run_id, self.runner_id),
            )
            return await cur.fetchall()

    async def has_any(self) -> bool:
        async with self.conn.cursor() as cur:
            await cur.execute("SELECT EXISTS (SELECT 1 FROM runs WHERE runner_id = %s)", (self.runner_id,))
            return (await cur.fetchone())[0]

    async def km_between(self, first: date, last: date) -> float:
        """Total km of the Runner's runs from `first` to `last`, both included."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT COALESCE(sum(distance_m), 0) / 1000 FROM runs"
                " WHERE runner_id = %s AND day BETWEEN %s AND %s",
                (self.runner_id, first, last),
            )
            return float((await cur.fetchone())[0])


class WeeklySummaryRepository:
    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def upsert(self, plan_id: UUID, week_number: int, summary: str) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO weekly_summaries (plan_id, week_number, summary, runner_id)
                SELECT tp.id, %s, %s, tp.runner_id FROM training_plans tp
                WHERE tp.id = %s AND tp.runner_id = %s
                ON CONFLICT (plan_id, week_number) DO UPDATE SET
                    summary = EXCLUDED.summary
                """,
                (week_number, summary, plan_id, self.runner_id),
            )
            if cur.rowcount != 1:
                raise LookupError("Plan not found for this runner")

    async def get_by_week(self, plan_id: UUID, week_number: int) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT * FROM weekly_summaries
                WHERE plan_id = %s AND week_number = %s AND runner_id = %s
                """,
                (plan_id, week_number, self.runner_id),
            )
            return await cur.fetchone()


class ProfileRepository:
    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def get(self) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT max_hr, lactate_threshold_hr, resting_hr"
                " FROM runner_profiles WHERE runner_id = %s",
                (self.runner_id,),
            )
            return await cur.fetchone()

    async def save(self, profile) -> None:
        """Replace this runner's profile with the values in a ProfileRequest."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO runner_profiles
                    (runner_id, max_hr, lactate_threshold_hr, resting_hr)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (runner_id) DO UPDATE SET
                    max_hr = EXCLUDED.max_hr,
                    lactate_threshold_hr = EXCLUDED.lactate_threshold_hr,
                    resting_hr = EXCLUDED.resting_hr,
                    updated_at = now()
                """,
                (self.runner_id, profile.max_hr, profile.lactate_threshold_hr,
                 profile.resting_hr),
            )


_CHAT_COLUMNS = "id, role, content, created_at, proposed_fact, proposal_status, plan_edit_id"


class ChatMessageRepository:
    """The Runner's one Plan chat conversation, oldest first."""

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def add(
        self, role: str, content: str, proposed_fact: str | None = None, plan_edit_id: UUID | None = None
    ) -> dict:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "INSERT INTO chat_messages (runner_id, role, content, proposed_fact, proposal_status, plan_edit_id)"
                " SELECT %s, %s, %s, %s, %s, %s"
                " WHERE %s::uuid IS NULL OR EXISTS (SELECT 1 FROM plan_edits WHERE id = %s AND runner_id = %s)"
                f" RETURNING {_CHAT_COLUMNS}",
                (self.runner_id, role, content, proposed_fact, "pending" if proposed_fact else None, plan_edit_id,
                 plan_edit_id, plan_edit_id, self.runner_id),
            )
            return await cur.fetchone()

    async def decide_proposal(self, message_id: UUID, status: str) -> dict | None:
        """Move a pending proposal to `status`; None when there is no such pending proposal."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "UPDATE chat_messages SET proposal_status = %s"
                " WHERE id = %s AND runner_id = %s AND proposal_status = 'pending'"
                f" RETURNING {_CHAT_COLUMNS}",
                (status, message_id, self.runner_id),
            )
            return await cur.fetchone()

    async def get(self, message_id: UUID) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_CHAT_COLUMNS} FROM chat_messages WHERE id = %s AND runner_id = %s",
                (message_id, self.runner_id),
            )
            return await cur.fetchone()

    async def list_all(self) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_CHAT_COLUMNS} FROM chat_messages"
                " WHERE runner_id = %s ORDER BY seq",
                (self.runner_id,),
            )
            return await cur.fetchall()

    async def list_recent(self, limit: int) -> list[dict]:
        """The last `limit` messages, oldest first."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_CHAT_COLUMNS} FROM ("
                "  SELECT * FROM chat_messages WHERE runner_id = %s ORDER BY seq DESC LIMIT %s"
                ") recent ORDER BY seq",
                (self.runner_id, limit),
            )
            return await cur.fetchall()

    async def list_recent_runner(self, limit: int) -> list[str]:
        """The texts of the Runner's last `limit` own messages (not the coach's), oldest first."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT content FROM ("
                "  SELECT content, seq FROM chat_messages WHERE runner_id = %s AND role = 'user'"
                "  ORDER BY seq DESC LIMIT %s"
                ") recent ORDER BY seq",
                (self.runner_id, limit),
            )
            return [row[0] for row in await cur.fetchall()]

    async def list_after(self, seq: int) -> list[dict]:
        """Messages with a sequence number above `seq`, oldest first (each carries its `seq`)."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_CHAT_COLUMNS}, seq FROM chat_messages"
                " WHERE runner_id = %s AND seq > %s ORDER BY seq",
                (self.runner_id, seq),
            )
            return await cur.fetchall()

    async def recent_declined_facts(self, limit: int) -> list[str]:
        """Texts of the last `limit` declined proposals, newest first."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT proposed_fact FROM chat_messages"
                " WHERE runner_id = %s AND proposal_status = 'declined'"
                " ORDER BY seq DESC LIMIT %s",
                (self.runner_id, limit),
            )
            return [row[0] for row in await cur.fetchall()]

    async def last(self) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_CHAT_COLUMNS} FROM chat_messages"
                " WHERE runner_id = %s ORDER BY seq DESC LIMIT 1",
                (self.runner_id,),
            )
            return await cur.fetchone()


class RollingSummaryRepository:
    """The Runner's Rolling summary of Plan chat messages older than the verbatim window."""

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def get(self) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT content, covered_seq FROM chat_summaries WHERE runner_id = %s",
                (self.runner_id,),
            )
            return await cur.fetchone()

    async def save(self, content: str, covered_seq: int) -> None:
        await self.conn.execute(
            "INSERT INTO chat_summaries (runner_id, content, covered_seq) VALUES (%s, %s, %s)"
            " ON CONFLICT (runner_id) DO UPDATE"
            " SET content = EXCLUDED.content, covered_seq = EXCLUDED.covered_seq, updated_at = now()",
            (self.runner_id, content, covered_seq),
        )


_FACT_COLUMNS = "id, text, created_at, updated_at"


class ProfileFactRepository:
    """What the coach remembers about the Runner, oldest first."""

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def add(self, text: str) -> dict:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "INSERT INTO profile_facts (runner_id, text) VALUES (%s, %s)"
                f" RETURNING {_FACT_COLUMNS}",
                (self.runner_id, text),
            )
            return await cur.fetchone()

    async def list_all(self) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_FACT_COLUMNS} FROM profile_facts"
                " WHERE runner_id = %s ORDER BY seq",
                (self.runner_id,),
            )
            return await cur.fetchall()

    async def update(self, fact_id: UUID, text: str) -> dict | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "UPDATE profile_facts SET text = %s, updated_at = now()"
                f" WHERE id = %s AND runner_id = %s RETURNING {_FACT_COLUMNS}",
                (text, fact_id, self.runner_id),
            )
            return await cur.fetchone()

    async def delete(self, fact_id: UUID) -> bool:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM profile_facts WHERE id = %s AND runner_id = %s",
                (fact_id, self.runner_id),
            )
            return cur.rowcount > 0


_EDIT_COLUMNS = (
    "id, plan_id, request, summary, status, changes, override, reasons, week_totals, created_at, decided_at"
)


class PlanEditRepository:
    """Plan edits proposed in the Plan chat; the applied ones are the edit log."""

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def add(
        self,
        plan_id: UUID,
        request: str,
        status: str,
        summary: str = "",
        changes: list | None = None,
        override: dict | None = None,
        reasons: list | None = None,
        week_totals: dict | None = None,
        inputs: dict | None = None,
    ) -> dict:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "INSERT INTO plan_edits"
                " (runner_id, plan_id, request, summary, status, changes, override, reasons, week_totals, inputs)"
                " SELECT %s, tp.id, %s, %s, %s, %s, %s, %s, %s, %s FROM training_plans tp"
                " WHERE tp.id = %s AND tp.runner_id = %s"
                f" RETURNING {_EDIT_COLUMNS}",
                (self.runner_id, request, summary, status, Jsonb(changes or []),
                 Jsonb(override) if override else None, Jsonb(reasons) if reasons else None,
                 Jsonb({str(k): v for k, v in (week_totals or {}).items()}),
                 Jsonb(inputs) if inputs else None, plan_id, self.runner_id),
            )
            row = await cur.fetchone()
            if row is None:
                raise LookupError("Plan not found for this runner")
            return row

    async def get(self, edit_id: UUID, for_update: bool = False) -> dict | None:
        lock = " FOR UPDATE" if for_update else ""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_EDIT_COLUMNS} FROM plan_edits WHERE id = %s AND runner_id = %s{lock}",
                (edit_id, self.runner_id),
            )
            return await cur.fetchone()

    async def by_ids(self, edit_ids: list[UUID]) -> dict[UUID, dict]:
        if not edit_ids:
            return {}
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_EDIT_COLUMNS} FROM plan_edits WHERE id = ANY(%s) AND runner_id = %s",
                (edit_ids, self.runner_id),
            )
            return {row["id"]: row for row in await cur.fetchall()}

    async def decide(self, edit_id: UUID, status: str, reasons: list | None = None) -> dict | None:
        """Move a pending edit to `status`; None when it is not pending."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "UPDATE plan_edits SET status = %s, reasons = COALESCE(%s, reasons), decided_at = now()"
                " WHERE id = %s AND runner_id = %s AND status = 'pending'"
                f" RETURNING {_EDIT_COLUMNS}",
                (status, Jsonb(reasons) if reasons else None, edit_id, self.runner_id),
            )
            return await cur.fetchone()

    async def list_applied(self) -> list[dict]:
        """The edit log, newest first."""
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_EDIT_COLUMNS} FROM plan_edits WHERE runner_id = %s AND status = 'applied'"
                " ORDER BY decided_at DESC, seq DESC",
                (self.runner_id,),
            )
            return await cur.fetchall()

    async def list_recent(self, limit: int) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"SELECT {_EDIT_COLUMNS} FROM plan_edits WHERE runner_id = %s ORDER BY seq DESC LIMIT %s",
                (self.runner_id, limit),
            )
            return await cur.fetchall()

    async def plan_history(self, plan_id: UUID) -> tuple[dict[int, float], set[int]]:
        """From the applied edits of a Plan: each edited week's original Weekly volume, and the
        weeks that already used their one-off availability override."""
        volumes: dict[int, float] = {}
        overridden: set[int] = set()
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT week_totals, override FROM plan_edits"
                " WHERE plan_id = %s AND runner_id = %s AND status = 'applied' ORDER BY decided_at, seq",
                (plan_id, self.runner_id),
            )
            for row in await cur.fetchall():
                for week, km in row["week_totals"].items():
                    volumes.setdefault(int(week), float(km))
                if row["override"]:
                    overridden.add(int(row["override"]["week"]))
        return volumes, overridden


class RunnerRepository:
    """Runners themselves are not owned, so this one is not scoped."""

    def __init__(self, conn: AsyncConnection):
        self.conn = conn

    async def get_or_create(self, email: str) -> UUID:
        """The Runner with this (already normalized) email, created on first sign-in."""
        async with self.conn.cursor() as cur:
            await cur.execute("SELECT id FROM runners WHERE email = %s", (email,))
            row = await cur.fetchone()
            if row is None:
                await cur.execute(
                    "INSERT INTO runners (email) VALUES (%s)"
                    " ON CONFLICT (email) DO UPDATE SET email = EXCLUDED.email RETURNING id",
                    (email,),
                )
                row = await cur.fetchone()
            return row[0]

class GarminSyncRepository:
    """The Runner's pulls from Garmin: which activities were taken in, and how the last pull went."""

    def __init__(self, conn: AsyncConnection, runner_id: UUID):
        self.conn = conn
        self.runner_id = runner_id

    async def claim(self, lease_seconds: int) -> bool:
        """Start a pull, unless one is running or the next is not due yet."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO garmin_syncs (runner_id, next_sync_at)
                VALUES (%s, now() + %s * interval '1 second')
                ON CONFLICT (runner_id) DO UPDATE SET next_sync_at = EXCLUDED.next_sync_at
                    WHERE garmin_syncs.next_sync_at <= now()
                RETURNING 1
                """,
                (self.runner_id, lease_seconds),
            )
            return await cur.fetchone() is not None

    async def finish(self, error: str | None, wait_seconds: int) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "UPDATE garmin_syncs SET error = %s, next_sync_at = now() + %s * interval '1 second',"
                " synced_at = CASE WHEN %s::text IS NULL THEN now() ELSE synced_at END WHERE runner_id = %s",
                (error, wait_seconds, error, self.runner_id),
            )

    async def state(self) -> tuple[str | None, datetime | None]:
        """The last pull's error code, and when a pull last worked."""
        async with self.conn.cursor() as cur:
            await cur.execute("SELECT error, synced_at FROM garmin_syncs WHERE runner_id = %s", (self.runner_id,))
            return await cur.fetchone() or (None, None)

    async def attempted(self, activity_ids: list[int]) -> dict[int, datetime | None]:
        """Those of `activity_ids` already tried: when each last failed, None once taken in."""
        async with self.conn.cursor() as cur:
            await cur.execute(
                "SELECT activity_id, failed_at FROM garmin_activities"
                " WHERE runner_id = %s AND activity_id = ANY(%s)",
                (self.runner_id, activity_ids),
            )
            return dict(await cur.fetchall())

    async def take(self, activity_id: int) -> None:
        await self._record(activity_id, failed=False)

    async def fail(self, activity_id: int) -> None:
        await self._record(activity_id, failed=True)

    async def _record(self, activity_id: int, failed: bool) -> None:
        async with self.conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO garmin_activities (runner_id, activity_id, failed_at)"
                " VALUES (%s, %s, CASE WHEN %s THEN clock_timestamp() END)"
                " ON CONFLICT (runner_id, activity_id) DO UPDATE SET failed_at = EXCLUDED.failed_at",
                (self.runner_id, activity_id, failed),
            )
