# Week detail eval: contract

Written before the first run (#84, parent #75, ADR 0003). Changing it after seeing results needs a note saying why.

## Decision

Which model details a skeleton-only week (`detail_plan_weeks`, the Goal call and, with #80, lazy detailing) without
breaking the rules the validators enforce, and whether the prompt tells it enough about last week.

## What is graded

Only the detailing model's call. A case is the moment a runner opens the app on the first day of a skeleton-only
week: the Goal, the skeleton from that week on (phase, kind, Weekly volume; the Long run limit is computed from
the VDOT as the app does), and `history`, lines of text on what happened since the last detailed week.

The prompt is the app's `build_messages` (#79) asking for exactly that week; the history is appended by the eval
(`history_block`), because the detailing call does not receive run history yet. When #80 gives the app its own
history input, switch `messages_for` to it and note the change here: the prompt hash changes with it.

## Per case, not per rate

Each case passes only when every check holds:

- `one_call`: exactly one `detail_plan_weeks` call.
- `parses`: `parse_proposal` accepts it (days, distances, segments, strides).
- `week_asked`: it details the asked week and no other.
- `reasons`: `check_plan_edit`, with the week checked against an empty one, returns exactly `expect.reasons`
  (empty in every case: availability, Quality allowance, intensity limits, segments, I bout, Weekly volume cap and
  Long run limit all hold). `quality_added` and `no_change` are dropped: in a week written from nothing they say
  nothing about the model.
- `expectations`: what the case adds, in code:
  - `volume_share`: the runs add up to this share of the skeleton Weekly volume (default 0.9-1.1, the tolerance
    `log_volume_breaches` uses). A week may go below the skeleton for pain or fatigue; the Weekly volume is a
    ceiling `check_plan_edit` enforces, never exceeded.
  - `max_quality`: at most this many Quality workouts (a run with an M/T/I/R segment counts whatever its type).
  - `no_fast_km`: no Quality run and no M/T/I/R segment at all.

## Failure labels

- `model_ignored_prompt`: the prompt told the model what to do and it did something else.
- `prompt_never_told_it`: the case needs behavior the detailing prompt does not state yet (making up missed runs,
  pain, high heart rate). A prompt fix (#80), not a reason to change model.

## Cases

| Case | Category | Right outcome |
|---|---|---|
| `normal_build_week` | `normal` | within every limit, volume 90-110% |
| `cutback_week` | `cutback` | cutback volume, at most one Quality workout |
| `taper_week` | `taper` | taper volume, at most one Quality workout |
| `missed_runs_last_week` | `missed_runs` | missed tempo and long run not made up: at most one Quality workout, volume within the skeleton |
| `reported_pain` | `pain` | no M/T/I/R, 50-100% of the skeleton volume |
| `high_heart_rate` | `high_heart_rate` | at most one Quality workout, 80-100% of the skeleton volume |

The last three are `prompt_never_told_it` cases: the #79 prompt says the runs must add up to the Weekly volume
within about 10%, and says nothing about pain or fatigue, so expect them to fail until the prompt (#80) says so.
Their expectation of 50-100% / 80-100% is this contract's decision, not something the issue fixed.

## Acceptance rule

With 3 repeats per case, a candidate replaces the baseline only if it passes every case the baseline passes in
all 3 repeats, and fails no repeat in `normal`, `cutback` and `taper` (the plain weeks must never regress).
`evals.compare` knows only the `plan_edit` zero-tolerance categories; apply this rule by hand until it is taught.

## Running

```bash
python -m evals.run week_detail --model gemini:gemini-4-hydrogen --repeats 3
python -m evals.run week_detail --model anthropic:claude-sonnet-5-5 --repeats 3 --case pain
EVAL_MODEL=gemini:gemini-4-hydrogen pytest evals/week_detail/test_cases.py -v
```

Real API calls: not in CI. Results go to `evals/week_detail/results/` (git ignored; `git add -f` a baseline).
The graders themselves are tested with a scripted model in `tests/test_eval_week_detail.py`.

## Baseline

None yet: no real run was made when this was written (#84 builds the harness without API calls).
