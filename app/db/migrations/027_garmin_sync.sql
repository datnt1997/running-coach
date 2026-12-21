-- The Garmin activities already taken in (or found to be unreadable), so none is downloaded twice.
CREATE TABLE garmin_activities (
    runner_id   UUID NOT NULL REFERENCES runners(id),
    activity_id BIGINT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (runner_id, activity_id)
);

-- How the last pull went and when the next one may start. The API key is never stored.
CREATE TABLE garmin_syncs (
    runner_id    UUID PRIMARY KEY REFERENCES runners(id),
    next_sync_at TIMESTAMPTZ NOT NULL,
    synced_at    TIMESTAMPTZ,
    error        TEXT
);
