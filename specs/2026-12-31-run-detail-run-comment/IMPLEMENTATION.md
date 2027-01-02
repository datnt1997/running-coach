# Run detail page and Run comment (#123), as built

Terms (**Run comment**, **Adherence**, **Lap**) are in `GLOSSARY.md`. There was no plan.md; the spec is issue #123.

## 1. Architecture map

| File | Owns |
|---|---|
| `app/agent/run_comment.py` | What the coach is given and may judge (`pace_basis`, `_may_mention`), the prompt, `write_comment` (the AI call and pace correction), `lap_table` for the page |
| `app/api/run_comment.py` | `load_run`, `day_match` (which Planned workout a run is shown against), `comment_on_run` (lock, call, store, commit), the paused `write_summary` |
| `app/api/runs.py` | `GET /runs`, `GET /runs/{id}`, `POST /runs/{id}/comment` (replaces `/analyse`) |
| `app/api/run_analysis.py` | `store_analysis`: writes the Match and the Adherence codes it is handed; no AI |
| `app/ai/tools.py` | `comment_run_tool(adherence)`: the schema holds only the labels asked for (replaces `analyze_activity`) |
| `app/agent/laps.py` | `analyze_laps`, `recorded_parts`, `recorded_lines`, `REASON_CODES` |
| `app/agent/validation.py` | `is_structured`: "fast running was planned", shared with Plan chat |
| `app/db/migrations/035_run_comment.sql` | `runs.comment` (NULL until asked; no history) |
| `frontend/src/pages/RunDetail.jsx` | The page at `/runs/:runId` |
| `frontend/src/pages/Runs.jsx`, `lib/runs.js` | Row opens the page; comment button; `commentRun`, `adherenceText` |

## 2. Data flow

**Reading a run** (`GET /runs/{id}`, no AI call): `load_run` reads the run, its stored analysis and the latest Plan; `day_match` picks the Planned workout; `read_laps` and `lap_table` compute the table on every read. Only the comment and the labels are stored.

**Commenting** (`POST /runs/{id}/comment`): `comment_on_run` locks the run row, loads it, calls `write_comment` (role `AI_PROVIDER`, through `get_ai_client_dep`), then in one transaction sets `runs.comment` and, with a Planned workout, deletes and re-inserts the `activity_analyses` row. Any failure rolls back, so the earlier comment and labels stay; the endpoint answers 502 `comment_failed`.

**Pace basis** (`pace_basis`):

| Case | Pace label | Prompt says |
|---|---|---|
| No fast running planned | judged | judge on the whole run |
| Reps identified, at least one with a target | judged | judge on the reps only |
| Reps identified, none with a target (no VDOT, Quality without segments) | `unavailable` | rep figures allowed; do not say whether paces were met |
| `no_lap_per_rep` | `unavailable` | no rep figures |
| Fast planned, no lap stands out, or no laps | `unavailable` | no rep figures |

When pace is not judged the field is left out of the tool schema and Python stores `unavailable`.

**Which Planned workout** (`day_match`): judged labels stay with the workout they were judged against. Otherwise the latest Plan's workout for that date is shown, on the page and in the list, without writing anything.

**Pace check**: any pace in the comment that is not in the prompt or the Goal's average race pace costs one correction call; if it remains, `pace_warning` is appended to the stored comment.

## 3. Choices and compromises

- Python decides what may be said about warm-up, recovery and cool-down (`_may_mention`): a part of at least `MIN_WORK_M` faster than the fast end of E pace, or a missing warm-up. The model is not left to compare paces.
- Heart rate and load are judged on the whole run, so an interval session with slow jogs can come out `below_prescribed` against a Z5 target.
- The run row stays locked, with an open transaction, during up to two model calls.
- `GET /runs` gives `commented` and `beforePlan` in place of `canAnalyse` and `analyseBlock`. It calls `day_match` per run, so it queries the day's workouts once for each listed run.
- The list button navigates to the run's page after commenting; a commented run shows a link instead of the button.

## 4. Gotchas

- Plan chat and week detailing still read the **stored** Match, so for an unjudged run matched under an older Plan they can differ from the page.
- An easy run with uneven lap paces can be read as having reps ("Rep 1", "Rep 2") on the page and in the prompt: `analyze_laps` looks for work bouts whatever was planned. The pace label still uses the whole run.
- A run with a single lap gets its own note (`one_lap`). Easy runs auto-lapped by distance usually show the `unaligned` note.
- A run analysed before this change has labels and no comment; commenting replaces the labels.
- `runs.comment` is Markdown in the language of the request that made it.
- The verify skill's fake model fails comment calls while `$TMPDIR/running-coach-verify/fail-comment` exists.

## Testing

Tests: `tests/test_run_comment.py`, `tests/test_run_detail.py`, `tests/test_runner_ownership.py`.

Real model (2026-12-31, `gemini:gemini-helium`, made-up runs):

| Run | Result |
|---|---|
| Easy | Labels `on_target`; one call, no pace warning |
| Intervals, 8:00/km warm-up | Reps quoted correctly; warm-up not criticised |
| Intervals, 1 km auto-laps | Pace `unavailable`; no rep figures |
