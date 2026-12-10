-- Intensity segments and strides of a Planned workout (#66).
-- segments: JSON list of {"intensity": "E"|"M"|"T"|"I"|"R", "km": number}, in running order; the km add up
-- to distance_km. NULL for workouts stored before this column, or given without segments.
-- strides: the run includes strides. Their number, length and recovery are fixed in code
-- (app/segments.py), so only the flag is stored.
ALTER TABLE workout_sessions ADD COLUMN segments JSONB;
ALTER TABLE workout_sessions ADD COLUMN strides BOOLEAN NOT NULL DEFAULT false;
