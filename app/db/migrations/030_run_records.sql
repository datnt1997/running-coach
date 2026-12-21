-- Where a run stood over time, from the FIT record messages: moving seconds and metres since the
-- start, as two arrays of the same length, in order. Runs stored before have none until the same
-- file is received again.
CREATE TABLE run_records (
    run_id     BIGINT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    runner_id  UUID NOT NULL REFERENCES runners(id),
    time_s     INT[] NOT NULL,
    distance_m DOUBLE PRECISION[] NOT NULL
);
