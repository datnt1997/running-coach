-- A failed redo (#87) is not tried again for a few minutes, so it cannot starve the other weeks or be retried
-- on every request. A new VDOT refresh clears it.
ALTER TABLE plan_weeks ADD COLUMN redo_failed_at TIMESTAMPTZ;
