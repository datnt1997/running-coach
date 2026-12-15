-- A VDOT refresh redoes the Detailed weeks that have not started (#87). Set when the refresh is made; cleared
-- once the week's workouts are rewritten, or once the week may no longer be (it started, was edited or has a
-- matched Activity). A failed redo leaves it set, so the next read of the Plan tries again.
ALTER TABLE plan_weeks ADD COLUMN redo_requested_at TIMESTAMPTZ;
