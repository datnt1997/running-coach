-- Rebase of the remaining skeleton weeks (#83): the VDOT the skeleton was built on (a refresh differs
-- from it) and a log of every rebase tried. `seen_at` NULL on an applied row = the runner has not been told yet.
ALTER TABLE training_plans ADD COLUMN skeleton_vdot REAL;
UPDATE training_plans tp SET skeleton_vdot = g.vdot FROM user_goals g WHERE g.id = tp.goal_id;

CREATE TABLE plan_rebases (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id UUID NOT NULL REFERENCES training_plans(id) ON DELETE CASCADE,
    runner_id UUID NOT NULL REFERENCES runners(id),
    trigger TEXT NOT NULL CHECK (trigger IN ('vdot', 'adherence')),
    status TEXT NOT NULL CHECK (status IN ('applied', 'refused')),
    through_week INT,           -- adherence: the last completed week it looked at
    details JSONB NOT NULL,     -- inputs, per-week old/new volume, refusal reasons
    seen_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX plan_rebases_plan_idx ON plan_rebases (plan_id);
CREATE INDEX plan_rebases_runner_idx ON plan_rebases (runner_id);
