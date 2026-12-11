-- One row per Plan week: its skeleton (phase, Weekly volume, Long run limit, kind) and whether the
-- week's workouts have been written yet (#78). A week with detailed_at NULL has no workout_sessions rows.
CREATE TABLE plan_weeks (
    plan_id UUID NOT NULL REFERENCES training_plans(id) ON DELETE CASCADE,
    runner_id UUID NOT NULL REFERENCES runners(id),
    week_number INT NOT NULL,
    phase TEXT NOT NULL,
    weekly_volume_km NUMERIC(6,2) NOT NULL,
    long_run_limit_km NUMERIC(5,2),
    kind TEXT NOT NULL CHECK (kind IN ('build', 'cutback', 'taper', 'race')),
    detailed_at TIMESTAMPTZ,
    PRIMARY KEY (plan_id, week_number)
);
CREATE INDEX plan_weeks_runner_idx ON plan_weeks (runner_id);

-- backfill: existing Plans get every week detailed, volume = the week's total km, kind = 'build' for every
-- week (the real kind is unknown; the SPA shows no badge for 'build') and long_run_limit_km NULL (readers fall
-- back to the formula on the volume).
INSERT INTO plan_weeks (plan_id, runner_id, week_number, phase, weekly_volume_km, kind, detailed_at)
SELECT ws.plan_id, tp.runner_id, ws.week_number, min(ws.phase),
       COALESCE(sum(ws.distance_km) FILTER (WHERE lower(ws.workout_type) <> 'rest'), 0),
       'build', now()
FROM workout_sessions ws JOIN training_plans tp ON tp.id = ws.plan_id
GROUP BY ws.plan_id, tp.runner_id, ws.week_number;
