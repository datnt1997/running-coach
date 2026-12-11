-- Set when lazy detailing of a skeleton-only week failed (#80); cleared once the week is detailed.
-- The SPA shows a retry state for such a week; the next read of the Plan tries again.
ALTER TABLE plan_weeks ADD COLUMN detail_failed_at TIMESTAMPTZ;
