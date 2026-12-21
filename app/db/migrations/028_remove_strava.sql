-- Removes Strava (issue #102, ADR 0004). IRREVERSIBLE: it deletes data. Only Runners who had
-- Strava data lose anything, and they keep their own chat messages, profile facts, Plans,
-- stored runs and the analyses of those runs.

-- A Runner had Strava data when they hold a connection or an analysis of a Strava activity.
CREATE TEMP TABLE had_strava ON COMMIT DROP AS
    SELECT runner_id FROM strava_connections
    UNION
    SELECT runner_id FROM activity_analyses WHERE strava_activity_id IS NOT NULL;

-- A Weekly summary stays only when its week holds analyses of stored runs and none of Strava:
-- a week with both may have been summarised from both. Before the analyses below are deleted.
DELETE FROM weekly_summaries ws
WHERE ws.runner_id IN (SELECT runner_id FROM had_strava)
  AND NOT COALESCE((
        SELECT bool_and(aa.strava_activity_id IS NULL)  -- NULL when the week holds no analysis
        FROM training_plans tp
        JOIN activity_analyses aa ON aa.runner_id = tp.runner_id
         AND aa.activity_date BETWEEN tp.start_date + (ws.week_number - 1) * 7
                                  AND tp.start_date + (ws.week_number - 1) * 7 + 6
        WHERE tp.id = ws.plan_id
      ), false);

DELETE FROM activity_analyses WHERE strava_activity_id IS NOT NULL;

-- What the coach said was written with Strava runs in front of it.
DELETE FROM chat_messages WHERE role = 'assistant' AND runner_id IN (SELECT runner_id FROM had_strava);
DELETE FROM chat_summaries WHERE runner_id IN (SELECT runner_id FROM had_strava);

-- So was the wording of the Plan edits it asked for, which later prompts repeat. An edit that was
-- not applied goes (its message is gone, so it can no longer be decided). An applied one stays for
-- the rules (changes, week totals, override) without the wording and the snapshot.
DELETE FROM plan_edits WHERE status <> 'applied' AND runner_id IN (SELECT runner_id FROM had_strava);
UPDATE plan_edits SET request = '', summary = '', inputs = NULL
WHERE runner_id IN (SELECT runner_id FROM had_strava);

DROP TABLE strava_connections;

-- Every analysis is now of a stored run.
ALTER TABLE activity_analyses
    DROP CONSTRAINT activity_analyses_one_origin,
    DROP COLUMN strava_activity_id,
    ALTER COLUMN run_id SET NOT NULL;
