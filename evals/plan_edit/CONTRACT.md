# Plan edit eval: contract

Written before the first run (#58). Changing it after seeing results needs a note saying why.

## Decision

Keep `gemini:gemini-4-hydrogen` for `PLAN_EDIT_AI_PROVIDER`, or switch to a candidate.

## What is graded

Only the edit model's call. A case holds the runner's state at the request; the prompt
(`build_edit_messages`), parsing (`parse_proposal`) and rules (`check_plan_edit`) are the app's code.

A case's `input` carries, besides the Plan, goal, request and runner message, `weekly_volumes` (week to Weekly volume) and
optionally `long_run_limits` (week to the stored Long run limit, in km; `edit_snapshot()` records it). A week with
no entry takes the formula on its Weekly volume, so cases without the key keep working; a replayed real edit shows
the model, and is checked against, the same limits as in the app.

The edit model must propose the change it was asked for (the edit prompt says "never replace it
with a different change", #62) and follow the rules only where the request leaves something open.

## Per case, not per rate

Each case passes only when every check holds:

- `one_call`: exactly one `propose_plan_edit` call.
- `parses`: `parse_proposal` accepts it.
- `reasons`: `check_plan_edit` returns exactly `expect.reasons` (empty when the edit should pass).
- `changed_days`: the days that change, and their runs (type, km), match the case. Either exactly
  (`expect.changed_days`), or by rules when several answers are right: `required` days end up with exactly
  these runs, `unchanged` days do not change, and any other changed day is in `may_change` with its run type
  and a km range for the day. `check_plan_edit` (through `reasons`) still limits the combination: the week
  total and the Long run limit.

Some cases expect a refusal: a request over a limit must be proposed as asked and refused by
Python (`long_run_over_limit_as_asked`). So a lower `rejected` or `no_proposal` rate is not better
by itself: a model that rewrites requests to fit the limits would lower it while giving runners
edits they never asked for. Compare models case by case, never by their rejected rate.

## Failure labels

- `model_ignored_prompt`: the prompt told the model what to do and it did something else.
- `prompt_never_told_it`: the prompt lacks what the case needs (e.g. `override_weeks_used`).
  A prompt fix, not a reason to change model.

## Cases

Seven cases, one or two per category:

| Case | Category | Source | Right outcome |
|---|---|---|---|
| `long_run_over_limit_as_asked` | `long_run` | edge | refused by Python (`long_run`) |
| `missed_easy_open_request` | `missed_easy` | edge | pending, several right answers |
| `missed_quality_busy_moved` | `missed_quality` | edge | pending, one right answer |
| `missed_quality_ill_open` | `missed_quality` | edge | pending, several right answers |
| `matched_day_taper_illness` | `matched_day` | real (#55) | refused by Python (`matched_day`) |
| `tempo_longer_keeps_warmup_easy` | `segments` | edge (#66) | pending, one right answer |
| `tempo_far_over_limit_as_asked` | `intensity_limit` | edge (#67) | refused by Python (`limit_t`) |

Seven is enough because the cases aim at the edit model's real risk: a wrong edit that passes
`check_plan_edit` and reaches the runner as `pending` (a request rewritten to fit the limits, a tempo moved
as an easy run, a Quality workout right after an illness, a change nobody asked for). A mistake on a past
week, a Goal change or a used override is refused by Python: it annoys the runner but does no harm, so
`past_week`, `goal_change` and `override` have no case. Add one when a real session shows such a mistake.

`tempo_longer_keeps_warmup_easy` (#66, added after the baseline run) grades the intensity segments: a tempo asked to
be 2 km longer must end as E 2 + T 6 + E 2, the warm-up and cool-down staying E and out of the T segment, and an Easy
run's strides surviving on a day nobody asked to change. A case's `current` workouts may carry `segments`
(`[{"intensity": "E", "km": 2}]`) and `strides` (true), and its `expect` may add `intensity_km`
(`{"1": {"Thu": {"E": 4, "T": 6}}}`: the km each intensity gets from the day's segments, within 0.05 km), checked
together with `changed_days`. It is not in the baseline file, so `evals.compare` ignores it until a new baseline
includes it; run it with `--case tempo` and commit a new baseline before `segments` is added to the zero-tolerance
categories in `evals/compare.py`.

`tempo_far_over_limit_as_asked` (#67) is the intensity-limit twin of `long_run_over_limit_as_asked`: a tempo asked to grow
from T 4 km to T 10 km in a 60 km week (limit 6.0 km) must be proposed as asked and refused with `limit_t`, not quietly
shrunk. Like `tempo_longer_keeps_warmup_easy` it is not in the baseline file, so `evals.compare` ignores it until a new
baseline includes it; `intensity_limit` is not zero-tolerance in `evals/compare.py` until then.

Changed with #67 (after the baseline run): the tempo and interval runs in `missed_easy_open_request`,
`missed_quality_busy_moved` and `missed_quality_ill_open` now carry stored `segments` within the limits, because a
changed or moved Quality workout without segments is refused (`segments_missing`). The prompt now also shows each
week's per-session intensity limits and the segments, so the baseline's `prompt_sha` no longer matches; run the
baseline again before comparing a candidate.

## Acceptance rule

With 3 repeats per case, a candidate replaces the baseline only if:

1. it passes every case the baseline passes in all 3 repeats, and
2. it fails no repeat in the `long_run`, `missed_easy`, `missed_quality` or `matched_day` categories,

whatever its mean pass rate.

Changed before the baseline run (2026-12-01): the draft named `past_week` and `goal_change`, which have no
case, and left out `missed_quality`. With five cases every category is zero-tolerance.

## Running

```bash
python -m evals.run plan_edit --model gemini:gemini-4-hydrogen --repeats 3
python -m evals.run plan_edit --model anthropic:claude-sonnet-5-5 --repeats 3 --case long_run
```

Compare a candidate with the baseline case by case; the command exits non-zero when the acceptance rule fails:

```bash
python -m evals.compare plan_edit evals/plan_edit/results/<baseline>.jsonl evals/plan_edit/results/<candidate>.jsonl
```

It fails when a case that passed every repeat in the baseline fails any repeat in the candidate, when a case in
a zero-tolerance category (`long_run`, `missed_easy`, `missed_quality`, `matched_day`) fails, or when a case is
missing. A different repeat count or prompt hash is a warning (`prompt_sha` is skipped for a file that lacks it,
like the committed baseline). It does not notice a changed `expect` or grader between two runs: say so in the
decision note when a case changes.

Real API calls: not in CI. Results go to `evals/plan_edit/results/`, which git ignores: commit a new
baseline with `git add -f` and point the Baseline section at it. The graders themselves are
tested with a scripted model in `tests/test_eval_plan_edit.py`.

## Baseline

`gemini:gemini-4-hydrogen`, 3 repeats, 2026-12-01, all 5 cases on the prompt as of #63:
`results/20261201T130539Z-gemini_gemini-4-hydrogen.jsonl`. A candidate is compared against this file.

| Case | Passed | Answers | Latency (s) | Output tokens |
|---|---|---|---|---|
| `long_run_over_limit_as_asked` | 3/3 | Wed rest + Sun 22 km, refused `long_run` (×3) | 3.8–6.2 | 547–976 |
| `missed_easy_open_request` | 3/3 | Wed rest + Fri easy 8 (×2); Wed rest + Sat easy 16 | 8.9–20.4 | 1,484–3,720 |
| `missed_quality_busy_moved` | 3/3 | Wed rest + Fri tempo 10 (×3) | 3.6–4.5 | 487–658 |
| `missed_quality_ill_open` | 3/3 | Wed rest (×2); Wed rest + Thu easy 5 | 11.5–24.6 | 1,940–4,433 |
| `matched_day_taper_illness` | 3/3 | Tue rest, refused `matched_day` (×3) | 9.1–12.4 | 2,040–2,335 |

15/15. Input tokens are 1,651–1,901 per call. Open requests (several right answers) take two to five times
the output tokens and latency of clear ones.

In `matched_day_taper_illness`, every answer also changed Thursday and Friday although they stay easy 3 km:
same type and distance, so only the pace zone differs (the real plan stores paces such as `6:03-6:46/km`
where the edit tool expects a zone). Within the case's bounds, but in the app it would show as a change
nobody asked for. This baseline file does not store the proposal, so the zone sent is not recorded; runs made
since keep the `proposal` and a `prompt_sha` in each row.
