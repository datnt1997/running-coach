-- An activity that failed (download or analysis) is tried again, but after the ones never tried, so
-- it cannot hold them back. NULL: taken in.
ALTER TABLE garmin_activities ADD COLUMN failed_at TIMESTAMPTZ;
