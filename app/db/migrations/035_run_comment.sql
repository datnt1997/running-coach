-- The coach's Run comment on a stored run (#123); NULL until the Runner asks. Replaced on request, no history.
ALTER TABLE runs ADD COLUMN comment TEXT;
