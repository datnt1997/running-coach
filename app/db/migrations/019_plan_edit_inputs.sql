-- What the edit model was given for this edit, in the Plan edit eval's case `input` format
-- (evals/plan_edit/cases): the Plan, locked days, Weekly volumes, overrides used, goal, today,
-- request and runner message. The rest of the row stores the outcome; this stores the situation,
-- so a real edit replays exactly. NULL for edits made before this column, or when reading the
-- rule inputs itself failed.
ALTER TABLE plan_edits ADD COLUMN inputs JSONB;
