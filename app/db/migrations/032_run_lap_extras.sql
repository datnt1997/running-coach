-- Per-lap maximum heart rate and average cadence (steps per minute, both feet) from the FIT lap
-- messages, for the lap table the coach shows. Laps stored before have none until the same file is
-- received again.
ALTER TABLE run_laps ADD COLUMN max_heartrate DOUBLE PRECISION;
ALTER TABLE run_laps ADD COLUMN average_cadence_spm DOUBLE PRECISION;
