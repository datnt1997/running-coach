-- Runs and their laps as read from FIT files. A Runner's run is identified by when it started,
-- so the same file received twice is one run.
CREATE TABLE runs (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    runner_id         UUID NOT NULL REFERENCES runners(id),
    started_at        TIMESTAMPTZ NOT NULL,
    day               DATE NOT NULL,
    distance_m        DOUBLE PRECISION NOT NULL,
    moving_s          INT NOT NULL,
    average_heartrate DOUBLE PRECISION,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (runner_id, started_at)
);

CREATE TABLE run_laps (
    run_id            BIGINT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    runner_id         UUID NOT NULL REFERENCES runners(id),
    position          INT NOT NULL,
    distance_m        DOUBLE PRECISION NOT NULL,
    moving_s          INT NOT NULL,
    elapsed_s         INT NOT NULL,
    average_heartrate DOUBLE PRECISION,
    PRIMARY KEY (run_id, position)
);

-- An analysis is of a stored run or, until Strava is removed, of a Strava activity.
ALTER TABLE activity_analyses
    ALTER COLUMN strava_activity_id DROP NOT NULL,
    ADD COLUMN run_id BIGINT UNIQUE REFERENCES runs(id),
    ADD CONSTRAINT activity_analyses_one_origin CHECK ((strava_activity_id IS NULL) <> (run_id IS NULL));
