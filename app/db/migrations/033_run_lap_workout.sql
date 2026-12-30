-- What a watch workout says about each lap: its role (FIT lap intensity), its step, and the step's
-- speed target as seconds per km. NULL for laps outside a workout, and for laps stored before until
-- the same file is received again.
ALTER TABLE run_laps ADD COLUMN intensity TEXT;
ALTER TABLE run_laps ADD COLUMN workout_step INTEGER;
ALTER TABLE run_laps ADD COLUMN target_fast INTEGER;
ALTER TABLE run_laps ADD COLUMN target_slow INTEGER;
