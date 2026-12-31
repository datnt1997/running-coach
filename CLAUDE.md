# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install (from repo root, with venv active)
pip install -e ".[dev]"

# Start the database
docker compose -f docker/docker-compose.yml up -d

# Run the server (reload on changes)
uvicorn app.main:app --reload

# Apply pending migrations to DATABASE_URL (see Database for seeding an existing database)
scripts/migrate.sh

# Run all tests: starts the disposable test database (port 5434, in memory,
# localhost only) and sets TEST_DATABASE_URL; never uses DATABASE_URL
scripts/test.sh

# Run a single test file or test
scripts/test.sh tests/test_goal_endpoint.py
scripts/test.sh tests/test_goal_endpoint.py::test_create_goal_and_plan

# Everything CI runs (tests + frontend checks). The pre-push hook (install once
# per clone) runs it with --quick, without the Python tests: CI runs those on
# the pull request, and main requires them to pass
scripts/check.sh
scripts/install-hooks.sh

# Model eval for a role (real API calls, not in CI); contract in evals/plan_edit/CONTRACT.md
python -m evals.run plan_edit --model gemini:gemini-4-hydrogen --repeats 3

# Same for week detailing (a skeleton week given last week's history); contract in evals/week_detail/CONTRACT.md
python -m evals.run week_detail --model gemini:gemini-4-hydrogen --repeats 3
```

Tests that need a database skip automatically if `TEST_DATABASE_URL` is not set. The `db_pool` fixture drops and recreates all tables on each run, so `tests/conftest.py` ignores `DATABASE_URL` and refuses any test database whose name does not end in `_test`.

## Architecture

This is a **Python/FastAPI** backend. The current implementation uses Anthropic Claude via structured tool use to generate and analyze training plans.

### Request flow

1. `POST /goal` → validates a `GoalRequest` (distance, target time, race date, weekly availability, `vdot`, current `weeklyKm` and `longestRunKm`) and checks it against the scope bounds
2. `app/agent/planner.py:generate_plan()` builds the Skeleton (`app/agent/skeleton.py:build_skeleton`, pure Python: phase, Weekly volume, Long run limit and kind for every week up to the race, Plan weeks run Monday to Sunday: `start_date` is the Monday of the week the Goal is made in (`monday_of`), and the Goal prompt makes the days of week 1 already passed rest; never a row past the race week: with fewer weeks than the taper needs, taper weeks are dropped and the race week stays last). Week 1 is the current weekly distance; up to the Goal's `recentPeakWeeklyKm` (optional) a build week rises 10%, above it the volume is held (half 4 build weeks, marathon 3) and then rises `volume_step_km` (1.6 km per run, at most 16). A half marathon has no cutback weeks and tapers in the race week only (ADR 0003, Volume progression). The race week's volume includes the race distance, which the Long run limit leaves out (type `race`). `create_goal` takes the server's date once and uses it for both the 6-week lead-time check (`validate_goal`) and the skeleton (`generate_plan(today=)`), so they cannot disagree across midnight, then makes one small AI call with the `detail_plan_weeks` tool that details weeks 1 and 2 only (`DETAIL_WEEKS`), given those weeks' volume and limits (ADR 0003)
3. The tool call is parsed into a `PlanResponse` holding every week (weeks 3 onward skeleton-only: `detailed` false, no workouts); a malformed answer, or weeks other than the two asked for, raises `PlanGenerationError` and the Goal is marked `failed`. `log_intensity_breaches()` and `log_volume_breaches()` (a detailed week more than 10% off its skeleton volume) only log, never refuse. The Plan is persisted via `PlanRepository`: `training_plans`, one `plan_weeks` row per week (`insert_week`), workouts and `mark_detailed` for the two detailed weeks
4. A run arrives as a FIT file (`POST /runs/upload`, or the Garmin pull) → `ingest_run` stores it, matches it to a planned workout and stores the Match as an `ActivityAnalysis` with no Adherence; no AI call. The Run comment, and the Adherence with it, are made only when the Runner asks (`POST /runs/{id}/comment`)
5. The Weekly summary (a plain text AI call after a run's Adherence is judged) is paused: `WEEKLY_SUMMARY_ENABLED = False` in `app/api/run_comment.py`; the code, the table and `GET /weekly-summary` are kept for #127

### Stored runs (#99)

- `app/runs/fit.py:parse_run_file(data, default_tz)` reads a FIT file, or a ZIP holding exactly one, into a `ParsedRun` (running sessions only; `RunFileError.code` says why not). `day` is the watch's local date (`activity.local_timestamp`), else the date in `default_tz`. Library: `fitdecode` (MIT licence, decode only). It also reads the `record` messages of the running session into `ParsedRun.records` (`RunRecord`: moving seconds and metres since the start; time the watch's timer was stopped, from the `event` messages, is left out; a file with more than `MAX_RECORDS` keeps none). Test files are synthetic (`tests/fit_files.py`), never real Runner data.
- `app/api/ingest.py:ingest_run()` is the one way a run gets in (upload and Garmin): stores `runs` + `run_laps` (migration 026; unique per Runner and start time) + `run_records` (migration 030: one row per run, two arrays; `RunRepository.records`) and commits, then matches under a row lock and stores the Match only (`store_analysis` in `app/api/run_analysis.py`, without Adherence). No AI call when a run arrives (upload, Garmin pull, or `match_waiting` after a new Plan). Once per run: a run received again changes nothing, except that one stored without records gets them a lap stored without its maximum heart rate and cadence (migration 032; cadence in steps of both feet, the file counts one) gets them, and a lap stored without its watch workout step gets it (migration 033: `intensity`, `workout_step`, `target_fast`, `target_slow` in s/km; NULL outside a workout, where a watch still marks every lap "active") (the upload answer says `added`, and the SPA tells that apart from "nothing new"); one that had no Plan (or whose Match failed) is matched when received again.
- `POST /runs/upload` (the request body is the file; 422 with the code), `GET /runs`; SPA page `pages/Runs.jsx`.
- Weather (#131, `app/weather/client.py`, `app/models/weather.py`, migration 034 `runs.weather` JSONB): Open-Meteo (no key; free for non-commercial use only; `WEATHER_ENABLED=false` turns it off). The parser rounds the FIT session's start position to 2 decimals (about 1 km); only that and the run's UTC days are sent, and the position is never stored or logged (httpx's request line for Open-Meteo is filtered out). `ingest_run` asks last, after the run and its Match are committed, with no transaction open; a failure or a call over 8 s only logs. Stored: temperature and relative humidity at the hours nearest the start and the end, wind at the start, and "feels like" (apparent temperature) at both, absent from weather stored before it was read. The forecast endpoint up to 90 days back, else the archive. A run received again gets the weather it lacks (`added`); a Garmin activity is not downloaded again, so a failed call on a pull is made up only by uploading the file. `GET /runs` gives `weather`; the Runs page shows it with the CC BY 4.0 attribution. The coach reads it in the recent runs of the Plan chat and week detailing and in the Run comment (`app/agent/weather.py:weather_text`), with one shared instruction, `WEATHER_GUIDANCE`. Tests: `tests/test_run_weather.py`, `tests/test_weather_client.py` (httpx mock transport), `FakeWeatherClient` in `tests/fake_weather.py`; `conftest.py` sets `WEATHER_ENABLED=false`, so no test reaches Open-Meteo.
- Run page and Run comment (#123; `app/api/run_comment.py`, `app/agent/run_comment.py`, migration 035 `runs.comment`; SPA `pages/RunDetail.jsx`, opened from a row of the runs list). `GET /runs/{id}`: totals, the day's Planned workout and the Lap table (`analyze_laps`, computed on read, no AI call). With the reps identified (status `ok`) each row has its role and seconds off target; otherwise `identified` false, the rows are the watch's laps and `note` says why (`one_lap`, or `REASON_CODES`). The Planned workout is the one already judged, else the latest Plan's for that date, else the stored Match's; the Match the page and `GET /runs` show is against that same workout (`day_match`, computed on read, nothing written).
- `POST /runs/{id}/comment` ("Nhận xét buổi này", again "Nhận xét lại"): one `comment_run` tool call (`comment_run_tool` in `app/ai/tools.py`, `get_ai_client_dep`) given the Laps; with a Planned workout it also gives the three Adherence labels and replaces the run's analysis row, without one only the comment. Any run can be commented; asking again replaces comment and labels, no history. Python decides the pace basis (`pace_basis`): the reps against their targets when fast running was planned, they are identified and have a target; the whole run when none was planned; otherwise not judged (`pace_adherence` `unavailable`, not asked of the model; reps without a target, e.g. no VDOT, are still given to the model as reps). HR and load are judged on the whole run. Warm-up, recovery and cool-down are never criticised for being slow; Python marks the ones faster than the fast end of E pace and a missing warm-up. A pace the model was not given costs one correction call, then the comment keeps `PACE_WARNING`. The Weekly summary call, when enabled, follows. 404 for a run that is not the Runner's, 502 `comment_failed` with the run unchanged. `GET /runs` gives each run `commented` and `beforePlan`. Tests: `tests/test_run_comment.py`, `tests/test_run_detail.py`.
- `app/runs/stored.py:StoredRunSource` is the app's `RunSource`. `activity_analyses.run_id` names the stored run. Strava was removed (ADR 0004).

### Week progress (`app/agent/week_progress.py` pure, `app/api/week_progress.py`, #95)

- `GET /week-progress` returns `{"progress": null}` without a Plan, before it starts or after it ends; else `weekNumber`, `noRunsStored` (then every line is null), `distance` `{targetKm, doneKm, met}`, `quality` `{target, done, met, cannotJudge}`, `longRun` `{target, targetKm, done, met}` (null when the week has none; a Skeleton week has only `distance`), `met` (every shown line) and `runsWithoutRecords`. Computed on read through `RunSource` (`runs_between`, `records`); no AI or Garmin call, nothing stored.
- The week is the Plan week (7 days from the Plan's start date) holding `runner_today`; the distance target is `week_volume` over what `week_anchors` gives.
- Quality: every planned M, T, I or R intensity needs `DONE_SHARE` (90%) of its km at `training_paces` + `PACE_SLACK_SEC` (5 s/km) or faster, fastest first; a distance counts once (a faster intensity uses up what was run for it, up to its planned km). Pace is not read per record: `_stretches` cuts the run where the pace really changes (step-function fit, so short repeats keep their edges), and `_efforts` pools stretches within `SAME_PACE_SHARE` (5%) of the same speed, whose fastest pieces count while their average meets the pace (against GPS noise). Known limit: exactly-on-pace 200 m repeats with heavy (5%) GPS speed noise still fail about one time in ten. Hardest workout first, each takes the shortest run that satisfies it; then the Long run (a workout of type `long`), at 90% of its km, with the same pace rule only when it has fast segments. A Quality workout without fast segments sets `cannotJudge` (`done` null when none can be judged).
- SPA: `components/WeekProgress.jsx` on the This Week page, above the week's table; what it shows is `progressView` in `lib/weekProgress.js` (`npm run check:weekprogress`). It reads again when the Plan changes, when the app-open Garmin pull finishes and when an upload stores a run (`onRunStored` in `lib/runs.js`); a failed pull comes from `GET /garmin/status`.
- Tests: `tests/test_week_progress.py`.

### Fitness assessment (`app/vdot.py` + `app/api/fitness_chat.py`)

- `POST /fitness-chat`: the first turn is a fixed question asking the race distance (no model call). The model then asks the finish time for that distance and collects the other signals, ending with a JSON block (`race_distance`, `race_time`, `weekly_km`, `longest_run_km`). `assess()` validates them (the same limits as `GoalRequest`) and Python computes VDOT and the predicted times; an incomplete block returns `done: false` naming what is missing.
- Runners see only the VDOT and predicted race times. No level or rank is shown: Daniels' levels rate a 1:50 half marathon (VDOT 40) as novice, which does not fit our amateur audience.
- `app/vdot.py`: Daniels-Gilbert VDOT, inverse (race time for a VDOT), `training_paces` (E, M, T, I and R paces per km from a VDOT; E, M, T and I checked against Table 5.2; R is the 1500 m race pace for that VDOT (the book's rule, pp. 140 and 355), within 5 s/km of the table's R column; E, M, T and I go into the plan-generation and week-detail prompts, all five into the Plan chat prompt, so the model never invents paces), `break_factor` (Table 15.1).
- `frontend/src/lib/vdot.js` mirrors the formula for manual entry (VDOT shown to one decimal, as in the chat); `npm run check:vdot` keeps it in step.
- Source notes and page references: `specs/2026-11-03-vdot-level-assessment/research.md`. How to search `references/daniels.txt` (Vietnamese, page-number rule): `specs/2026-11-13-weekly-availability-and-missed-workouts/research.md`. The book PDF is git-ignored and copyrighted.

### Hybrid plan generation (ADR 0003, #75)

Built (see Request flow, Lazy week detailing, Rebase). The design: a Python-built Skeleton (`plan_weeks` table: phase, Weekly volume, Long run limit, kind) for the whole Plan, weeks detailed lazily and idempotently when the runner opens the app (`runner_today`; a failed week stays skeleton-only with a retry state), chat edits to a Skeleton week refused (`week_not_detailed`), a Rebase of remaining Skeleton weeks on a runner-initiated VDOT refresh or adherence drift, and existing Plans backfilled with every week Detailed. The validators run unchanged, anchored on `plan_weeks`: for a week with a row, `week_anchors()` (`app/agent/validation.py`) gives `check_plan_edit`, the edit prompt and the Plan chat prompt the row's `weekly_volume_km` and (when not NULL) `long_run_limit_km`, not the week's actual total; a week an applied edit already recorded keeps the volume before the first edit, and a week with no row or a NULL limit falls back to the actual total and the formula. Migration 021 backfills `kind` = `build` and `long_run_limit_km` NULL for old weeks (the SPA shows no badge for `build`). See `docs/adr/0003-hybrid-plan-generation.md`.

### Plan chat (`app/api/plan_chat.py` + `app/agent/plan_chat.py`)

- Pace check (`app/agent/pace_check.py`, `_check_paces` in `app/api/plan_chat.py`): a time in a reply followed by `/km` or preceded by "pace" must appear in what the model was given (the system prompt without the Rolling summary, the runner's messages) or be the Goal's average race pace. Otherwise the model is asked once to correct the reply; if a pace remains, the reply is stored with a warning under it (`PACE_WARNING`). Not checked: a listed pace used for the wrong part, paces without `/km` or "pace" (e.g. bare table cells), the Plan edit summary.
- The Plan response gives each workout `targetPaces` (`target_paces` in `app/api/plans.py`, from the Goal's current VDOT and the workout's segments): the quality intensities (M, T, I, R) in running order, and the E range for a run with nothing faster; none without a VDOT or segments. SPA: the Pace column of the This Week and Plan pages (`components/TargetPaces.jsx`). The Plan response also gives `vdot` (the Goal's current VDOT, which the paces come from) and `targetVdot` with `targetTime` (what the race distance and target time are worth, `target_vdot`), shown on the Plan page for the runner to check against Daniels' tables. The Plan chat prompt gives the stored Adherence in the runner's words (`adherence_text` in `app/i18n.py`), never the English codes.
- `GET /plan-chat/messages`, `POST /plan-chat/messages` (stores the runner's message, then asks the model, then stores the reply), `POST /plan-chat/retry` (re-answers a stored unanswered message after a 502). Messages live in `chat_messages` (owned by `runner_id`, `ChatMessageRepository`). Uses `get_chat_ai_client_dep` (CHAT_AI_PROVIDER).
- Each turn's prompt = fixed system prompt (Gem tone, method, pain and medical rule; no personal numbers) + profile and zones + the latest Plan (each week with its Weekly volume and Long run limit, on the basis `check_plan_edit` uses; the training paces per km for the Goal's current VDOT, E, M, T, I and R, or "unavailable" without one; each workout with its stored pace zone, the HR target of its type when there are zones, and the target pace of each segment, or of the run's type when it has no segments, all from `training_paces`, #92) + the 10 most recent runs (`recent_activities` in `app/api/recent_activities.py`, shared with week detailing: the stored runs, joined to their analyses; none when they cannot be read; Match, Adherence, average heart rate against the target zone, "unavailable" when missing) + the laps of recent structured runs (below) + a race countdown, with taper and race-week guidance within 21 days of the race (race date fixed; reported fatigue or pain cuts the taper), all read fresh, + the Rolling summary + the last 20 messages. `FakePlanChatAIClient` in `conftest.py` records prompts.
- Laps (#91, Plan chat only, never week detailing): `structured_runs` picks at most 2 runs of the last 14 days whose date has a planned workout with a non-E segment (or a Quality type without segments), and gives that planned workout to one run of its date only (the fastest average pace, so a separately saved warm-up or cool-down is left out); `_recent_laps` reads each one's laps from the run source (before the pre-model commit) and `laps_block` renders them with `app/agent/laps.py` (labels, per-rep figures, targets at the Goal's current VDOT). The block ends with a Markdown table of every part (lap, role, distance, time as m:ss, pace, off target, average and maximum heart rate, cadence) that the prompt tells the model to copy as it is, then comment on; the SPA renders it (`remark-gfm`). A run recorded with a workout on the watch (a lap with `workout_step` and intensity active) needs no estimate (`_from_watch`): active laps of one step are one rep, whatever the Plan says, and the block says when the two differ and gives the watch's pace range. A rep's target is the planned intensity's training pace (the Plan's only quality intensity, else matched by length), none when it is more than 5 s/km outside the watch's range. The rules below are for runs without one. A fast first or last bout more than 5% slower than the median bout is warm-up or cool-down (`_not_slower_than_the_reps`). When the laps do not clearly show the reps, `analyze_laps` gives `no_lap_per_rep` with a reason and no rep figures: no lap per rep (including one long block holding all reps), distance auto-laps with a plan unless every planned non-E segment starts and ends on a lap boundary and the fast bouts equal the planned reps in number and length, more fast bouts than planned reps, or a fast middle bout over 1.5x the longest planned segment (such a first or last one is read as warm-up or cool-down). A bout that fits no planned segment gets no target. The choice depends only on the date and data, so a follow-up turn has the same block and quoted rep paces pass the pace check. A failed read (429 included) is stated in the block and never fails the turn. Works for runs that were never analysed. A stored pace Adherence from before #123 came from average pace; the prompt says to judge intervals by the reps. Tests: `tests/test_plan_chat_laps.py`, `tests/test_laps.py`.

### Rolling summary (`_roll_summary` in `app/api/plan_chat.py`, `RollingSummaryRepository`, table `chat_summaries`)

- Messages older than the last 20 are folded into one per-Runner summary through the chat AI client (`build_summary_messages`), once 10 older messages are waiting. `covered_seq` marks what is folded; raw `chat_messages` are never deleted. The prompt gets the summary plus at most 30 verbatim messages, so its size is bounded. A failed summary call is logged and retried next turn, the turn still answers.
- Regression test: `tests/test_plan_chat.py::test_a_fact_from_50_turns_ago_is_still_in_the_prompt`. `FakePlanChatAIClient` answers summary calls itself (`chat_calls` excludes them).

### Profile facts (`app/api/profile_facts.py`, `ProfileFactRepository`, table `profile_facts`)

- The model ends a reply with `[[REMEMBER: <fact>]]` when it proposes a fact. `split_proposal()` (`app/agent/plan_chat.py`) strips the marker from the stored text and keeps the fact in `chat_messages.proposed_fact` with `proposal_status` `pending`. Nothing is in `profile_facts` yet.
- `POST /plan-chat/messages/{id}/proposal/confirm` atomically moves a pending proposal to `saved` and inserts the fact; `.../decline` moves it to `declined`. A non-pending proposal gives 409, another Runner's message 404.
- `GET /profile-facts`, `PUT /profile-facts/{id}`, `DELETE /profile-facts/{id}` back the facts page (`frontend/src/pages/ProfileFacts.jsx`). There is no create endpoint.
- Every Plan chat turn reads the facts fresh into the prompt (`WHAT YOU REMEMBER`).

### Plan edits (`app/api/plan_edits.py`, `app/agent/plan_edits.py`, `check_plan_edit` in `app/agent/validation.py`, table `plan_edits`)

- The chat model never edits the Plan. A request that would break the Weekly volume or the Long run limit it declines itself (no marker): it says which limit and suggests alternatives. Otherwise it ends a reply with `[[EDIT: <request>]]`; `split_edit_request()` strips it, then the edit model (`get_plan_edit_ai_client_dep`, `PLAN_EDIT_AI_PROVIDER`) answers with one `propose_plan_edit` tool call (`app/ai/tools.py`) giving whole replacement weeks. It proposes the requested change as asked, never a substitute that fits the rules; `check_plan_edit` refuses one that breaks them.
- `check_plan_edit()` (pure Python) decides: no day in a week before the runner's current week (`runner_today`, see Timezone below; earlier days of the current week may change) or with a matched Activity changes, Weekly availability per changed day (slots, km cap, Quality), no added Quality workout, week total within its Weekly volume (the total before the first applied edit, from `plan_edits.week_totals`; `load_cap` only when the total after is also above the week's total before the edit, so a week written over its volume can still have a run moved), Long run limit (`long_run_limit_km`, the figure the edit prompt shows; half marathon: 25% of that Weekly volume or 120 min, marathon: 30%/25% or 150 min; minutes at the fast end of E pace + 20 s/km, `long_run_pace_sec_per_km`), no Goal race/time/date change. A day changes when a run's type, distance or pace zone does; a run given without a pace zone keeps the zone of the same run before. A proposal that fails to parse or check is stored rejected `no_proposal`; the reply is still saved. Rejections are `{code, params}`; the UI translates `planEdit.reason.<code>`, the next turn's prompt gets `RECENT PLAN EDITS` in English.
- A passing edit is stored `pending` on the reply (`chat_messages.plan_edit_id`), nothing applied. `POST /plan-chat/messages/{id}/edit/confirm` re-checks it against the Plan as it is now (409 `stale` or the new reasons, status `rejected`) and replaces only the changed days (`replace_day` locks the day's rows and refuses one matched meanwhile: `MatchedDayError`, 409 `matched_day`); `.../decline`. Non-pending gives 409, another Runner's message 404. `GET /plan-edits` is the log (applied, newest first).
- Every edit row also stores `inputs` (migration 019, `edit_snapshot()`): what the edit model was given (Plan, locked days, Weekly volumes, `long_run_limits` (the stored limits `week_anchors` gave; absent in older rows, then the formula), overrides used, goal, today, request, runner message) in the eval's case `input` format, so a real edit replays as a case in `evals/plan_edit/cases/` (scrub personal data first). Stored for `no_proposal` too; a failed snapshot is logged and never fails the edit.
- Intensity segments and strides (#66, `app/segments.py`, migration 020): every run has `segments`, a list of `{intensity: E|M|T|I|R, km}` in running order that adds up to `distance_km` within 0.1 km (warm-up, cool-down and jogs are E segments). `parse_segments` / `parse_strides` raise `ValueError`: a generated Plan with bad ones fails as malformed, an edit proposal is stored rejected `no_proposal`.
- `strides: true` marks a run with strides, always 6 x 20 s with 50 s recovery, fixed in code (`STRIDES_*`); the tool schemas carry only the boolean, the prompts spell the drill out, the SPA keeps its own copy (`npm run check:strides` pins it). Strides are not a segment, not Quality, and count toward no intensity limit.
- Both are stored on `workout_sessions` (`segments` JSONB, NULL for older workouts; `strides` boolean) and flow through `workout()` / `plan_days()`, `edit_snapshot()` and the eval case `input`. `day_signature()` includes them; a run a proposal gives without them keeps those of the same run (type and distance) before.
- Intensity limits (#67, `intensity_reasons()` in `app/agent/validation.py`): per session, counting only the km at that intensity, against the week's Weekly volume (same figure as the Long run limit): M at most 20% and 29 km, T at most 10% (no km cap, no exemption; the 6 km target is for generation only), I at most 8% and 10 km, R at most 5% and 8 km; a value equal to the limit passes (`KM_TOLERANCE` slack). Codes `limit_m|t|i|r` `{week, day, km, limit}`. One continuous I bout lasts at most 5 minutes at the Goal's I pace (`longest_i_bout_km`, from `training_paces`; adjacent I segments are one bout; skipped without a VDOT): code `i_bout`. A changed or new run with a Quality `type` and no segments is `segments_missing`; a run with any M/T/I/R segment is a Quality workout whatever its `type` (`quality_not_allowed`, `quality_added`). A run the edit leaves as it was is not checked again, so old Plans without segments keep working. Never excused by the override. SPA: `planEdit.reason.<code>`. The edit prompt gives each week's limits and the longest I bout; the Plan chat prompt states the limits (per week and in its rules). Not checked: the 20-minute continuous T rule, R bout and M time limits.
- A generated Plan that breaks a limit is saved; `log_intensity_breaches()` (`app/agent/planner.py`) only logs a warning per breach ("Generated Plan fails the intensity check") to see how often it happens.
- One-off override: `override` names one day whose availability limits may be broken; it is shown with the limits it breaks, logged on the edit, and allowed once per Plan week. It never excuses the other rules and never changes Weekly availability.
- Tests: `tests/test_plan_edits.py`; `FakePlanEditAIClient` (conftest, fixture `plan_edit_ai`) returns the scripted proposal.

### Long run limit follows the runs (#115, `app/agent/long_run.py`, `app/api/long_run.py`)

- `long_run_limit_km(week_km, pace, distance, proven_longest_km)`: the Daniels share (25% half marathon, 30% under 64 km otherwise) or the minutes cap; a Runner whose runs prove a longer long run may run it again, up to 35% of the week (`LONG_RUN_SHARE_EXPERIENCED`, our choice), still within the minutes cap.
- The proof is never the Goal's `longestRunKm`: `proven_longest_km` takes the longest stored run of the last 28 days, and only when the Runner has not been more than 5 days without running (Daniels Table 15.1 p. 382 and Table 15.2 p. 384: up to 5 days off changes nothing, from 6 days the volume to return to drops to 50-75%). None otherwise, so the Daniels share holds. The 28-day window is our choice (the edge of Table 15.2's groups II and III).
- The raise is stored where the skeleton is built (`generate_plan(proven_long_run_km=)`, Rebase) in `plan_weeks.long_run_limit_km`. On every read the stored limit is held to today's proof (`with_current_limits` / `clamp_week_limits`: the smaller of the stored limit and the formula on the week's volume, the race week without its race km), so a Runner who stops running loses the raise at once. It only lowers a limit, nothing is written, and a read of the runs that fails counts as no proof. Applied in `bring_up_to_date` (Plan response), the Plan chat prompt, Plan edit inputs (`_rule_inputs`, through `StoredRunSource`) and week detailing. The Rebase fingerprint includes the proof.
- Tests: `tests/test_long_run.py`.

### Lazy week detailing (#80, `app/api/week_detailing.py`, `app/agent/week_detail.py`, ADR 0003)

- Reading the Plan (`GET /goal/{id}/plan`, `GET /plan/{id}`) details the skeleton-only weeks that are the current week, the next one or already past (`due_weeks`: starts on or before `runner_today` + 7 days), the 2 earliest per read (`MAX_WEEKS_PER_CALL`; the rest stay due for the next read), weeks that have not failed first; a failed week is retried only when none is left, one at a time, 5 minutes after `detail_failed_at` (`RETRY_BACKOFF`), so a bad week cannot take a good one down, in one `detail_plan_weeks` call, reusing the Goal call's tool, system prompt and `parse_detailed_weeks`. The prompt adds the recent stored runs (`recent_activities` in `app/api/recent_activities.py`), the last 10 runner chat messages (reported pain or fatigue), profile facts and the Goal's current VDOT.
- Idempotent under concurrency: `lock_skeleton_weeks` does `SELECT ... FOR UPDATE` on the `plan_weeks` rows (re-checking `detailed_at IS NULL`), so a second reader waits and finds them detailed. A run over the week's Long run limit (a hard failure on purpose, unlike the intensity and volume breaches), malformed output or an AI error leaves the call's weeks (at most 2) skeleton-only, is logged, sets `plan_weeks.detail_failed_at` (migration 022, API `detailFailed`) and never fails the read; the next read retries it after the backoff. Intensity and volume breaches are only logged, as for the Goal call.
- Rebase (#83, `app/agent/rebase.py` pure, `app/api/rebase.py`, migration 023: `training_plans.skeleton_vdot`, table `plan_rebases`): `rebase_if_diverged()` runs on every Plan read before detailing, and after `PUT /goal/{id}/vdot` (body `vdot`, `weeklyKm`, `longestRunKm` from the fitness chat; updates the Goal's VDOT and load, never its race, distance or time). Triggers: the Goal's VDOT differs from `skeleton_vdot` (rebases from the reported `weeklyKm`), or the last two completed Detailed weeks' actual km (`runs`, skipped when the runner has no stored run at all) are below 75% or above 115% of their Weekly volume together (rebases from the average actual km; not repeated until a newer week completes, via `plan_rebases.through_week`, which is recorded even when no week changed, as an `applied` row already marked seen so no notice shows). It reuses `build_skeleton(kinds=...)` with the weeks' stored kinds and rewrites only `weekly_volume_km` and `long_run_limit_km` of skeleton-only weeks (`detailed_at IS NULL` in the UPDATE); A Rebase never changes Detailed weeks or days, phases, kinds or the race (the one exception to Detailed weeks staying as they are is the VDOT-refresh redo below, which is not part of the Rebase). `rebase_reasons()` (`over_capacity`, `ramp`) refuses a Rebase like an edit: nothing changes, `skeleton_vdot` stays (a later read tries again once an input changed) and the refusal is logged once per distinct cause (trigger, week, reasons), not per read. The refused log row stores a fingerprint of the inputs (trigger, week, current km, Goal VDOT, distance, race date, longest run, Weekly availability, the weeks' kind, volume, limit and detailed state); a read whose inputs hash the same skips the row lock and the rebuild, so a changed Weekly availability, a new completed week or a new refresh re-evaluates. Decided under a `training_plans` row lock, so concurrent reads rebase once. An applied rebase with changes is logged and shown as `rebase` on the Plan response (`trigger`, changed `weeks`) until `POST /plan/{id}/rebase/dismiss`; SPA: `RebaseNotice`, `plan.rebase.*`. Tests: `tests/test_rebase.py`, `tests/test_rebase_api.py`.
- Redo after a VDOT refresh (#87, `redo_weeks` in `app/api/week_detailing.py`, migrations 024 `plan_weeks.redo_requested_at` and 025 `redo_failed_at`): only when `PUT /goal/{id}/vdot` changes the Goal's VDOT, and never from an adherence Rebase. It may redo Detailed weeks that have not started (`runner_today`; never the current week), have no applied chat edit and no matched Activity (`redo_eligible`). The PUT only records the request. Every Plan read (`bring_up_to_date`: rebase, detail, redo) and `POST /plan/{id}/redo` (redo only, so it never retries failed detailing) serve one batch with one AI call, using the same prompt and checks as detailing and checking eligibility again under the Plan lock after the model answers. `redo_batch`: untried weeks first, 2 at a time; then the longest-failed week alone. A failure keeps the old workouts (no `detailFailed`) and puts the batch aside for 5 minutes (`REDO_RETRY_AFTER_SECONDS`); a new refresh clears that. Weekly volume, Long run limit and kind stay. The API marks each waiting week `redoPending` or `redoFailed`; the Plan page calls `/redo` one call at a time while any is left (`redoDelay` in `planWeeks.js`: 3 s, or 60 s when the last call made no progress) and says so. SPA: "Cập nhật thể lực" on the Plan page (`UpdateFitness.jsx`): fitness chat, then confirm or cancel; its result card is `AssessmentResult.jsx`, shared with the Goal form. Tests: `tests/test_redo_detail.py`.
- `POST /plan/{plan_id}/weeks/{week_number}/detail` retries one week by hand (the SPA's Thử lại, no backoff): 200 with the Plan, 404 unknown, 409 for a skeleton-only week that is neither due nor failed, 502 when it fails again.

### Timezone (`app/timezone.py`)

- The server runs on UTC. The SPA's fetch wrapper (`frontend/src/lib/auth.js`) sends the browser's IANA timezone as `X-Timezone` on every same-origin call; the `runner_today` dependency turns it into the runner's today (UTC when missing or unknown). The Plan chat prompt's TODAY, the race countdown and the Plan edit past-week rule use it. Other `date.today()` calls (plan start date, summaries, Goal lead time) still use the server's UTC date.

### Garmin pull sync (`app/garmin/client.py`, `app/api/garmin.py`, migration 027, #100)

- For the owner of the Personal API key only (Supplemental Terms section 1): `GARMIN_PERSONAL_API_KEY` from the environment, owner `GARMIN_OWNER_EMAIL` (default: the first `ALLOWED_EMAILS` entry). `owner_garmin` is the only way a request gets the client; the key and token are never stored in the database or logged (errors carry a code only, `key_rejected` / `rate_limited` / `unavailable`).
- The SPA calls `POST /garmin/sync` when the app is opened and waits for it nowhere (`frontend/src/lib/garmin.js`); `GET /garmin/status` feeds the Garmin page and the dashboard. A Garmin failure is a 200 with `error`, so no page read fails.
- One pull at a time, at most every 5 minutes (30 after a 429). It lists running activities of the last 28 days (`SYNC_DAYS`, which also bounds the first pull), takes in up to 10 per call, oldest first, through `parse_run_file` and `ingest_run`, and records each activity id in `garmin_activities` so it is not downloaded again. A failed activity is recorded as failed (migration 029) and tried after untried ones, so it cannot block newer runs. A run stored before a Plan exists is matched after the Plan is created, without downloading again.
- Frontend checks: `npm run check:garmin`, `npm run check:upload`.
- Tests: `tests/test_garmin_sync.py` (`FakeGarminClient` in `tests/fake_garmin.py`), `tests/test_garmin_client.py` (httpx mock transport). `conftest.py` blanks the key, so no test reaches Garmin.

### Sign-in (`app/auth.py` + `app/api/auth.py`)

- `POST /auth/google` takes a Google ID token (`credential`), checks it through `GoogleVerifier` (tokeninfo endpoint; tests inject a fake through `get_google_verifier`), checks the email against `ALLOWED_EMAILS`, and sets a signed session cookie. `GET /auth/me` says who is signed in; `POST /auth/logout` clears it. The session is stateless (no table); the allowlist is re-checked on every request.
- Ownership: the `runners` table (one row per email, created on first request after sign-in) owns every Goal, Plan, stored run, Activity analysis and Weekly summary through a NOT NULL `runner_id`. Every repository takes `runner_id` in its constructor and scopes all SQL by it; routes get it from the `require_runner` dependency. A new owned table needs `runner_id`, scoped repository queries and a case in `tests/test_runner_ownership.py`.
- Migration 009 backfills the first Runner from `app.owner_email` (required when the database already has rows). Run `scripts/migrate_owner.sh` (reads `DATABASE_URL` and `ALLOWED_EMAILS` from the environment or `.env`): it runs `scripts/migrate.sh` with the owner taken from the first `ALLOWED_EMAILS` entry, so the owner cannot silently differ from the allowlist. Raw alternative: `PGOPTIONS="-c app.owner_email=you@example.com" scripts/migrate.sh`.
- `require_session` guards every data and chat route (401 without a session). Open: `/health`, `/`, `/auth/google`, `/auth/logout`. `tests/test_auth.py` enumerates the OpenAPI paths, so a new route must be guarded or added to its `OPEN_ROUTES` list.
- Tests: the `client` and `commenting_client` fixtures are signed in as an allowlisted fake runner; `anon_client` and `anon_commenting_client` have no session.

### AI abstraction (`app/ai/`)

- `AIClient` (ABC in `client.py`) — the single interface all AI code depends on
- `anthropic_client.py` / `gemini_client.py` — concrete implementations; selected by `AI_PROVIDER` env var
- `factory.py:get_ai_client_dep()` — FastAPI dependency; tests override this via `app.dependency_overrides`
- `tools.py` — provider-agnostic tool schemas (`TOOLS` for plan generation, `comment_run_tool` for the Run comment); each concrete client translates these to its own wire format

### Agent layer (`app/agent/`)

- `prompt.py` — builds all message lists (system + user) for plan generation and weekly summaries, and holds the heart-rate lines the Run comment's prompt shares
- `planner.py` — orchestrates plan generation; raises `PlanGenerationError` on malformed tool output
- `analyzer.py` — weekly summary generation
- `run_comment.py` — the Run comment's prompt, call and pace check
- `matching.py` — pure logic (no AI) to match an incoming run to a planned workout by date + distance (±30% tolerance)
- `validation.py` — scope bounds: fastest supported time per distance, minimum weeks to the race (`specs/mission.md`)

### Database (`app/db/`)

- Connection pool via `psycopg-pool`; `get_db()` yields a single `AsyncConnection` per request
- `migrations/NNN_name.sql` — applied in filename order by `scripts/migrate.sh` (reads `DATABASE_URL`, or `.env`): one transaction per file, each recorded in `schema_migrations`, so a second run applies nothing and a failed file leaves no trace. The `db_pool` fixture and the verify skill's `launch.sh` call the same script; a new file needs no registration. The runner creates `schema_migrations` itself. Deploys run `scripts/migrate.sh` before the new code starts. Concurrent runs serialize on an advisory lock; a file with its own BEGIN/COMMIT or `CONCURRENTLY` is refused.
- Existing databases (deployed before the table) must be seeded once: the runner refuses when `schema_migrations` is empty but the schema already has tables, and prints a seed command listing the files now in the migrations directory. Check the database's real schema first, delete the lines for files it lacks, run the command, then re-run `scripts/migrate.sh`.
- `repositories.py` — one repository class per table; all SQL lives here

### Testing patterns

- `FakeAIClient` and `FakeCommentAIClient` in `conftest.py` return deterministic tool-call responses
- `FakeRunSource` (`tests/fake_run_source.py`) and synthetic FIT files (`tests/fit_files.py`) stand in for real runs
- `db_pool` fixture applies all migrations against a real database and tears down at end
- `commenting_client` fixture uses the fake that also writes Run comments, for tests that upload or pull one (`upload_todays_run`) and then ask for the comment (`comment_on_only_run`)

## Key env vars

| Var | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Required when `AI_PROVIDER=anthropic` (default) |
| `ANTHROPIC_MODEL` | Claude model for every Anthropic call; defaults to `claude-sonnet-4-6` |
| `CHAT_AI_PROVIDER` | Provider for `POST /fitness-chat` only; falls back to `AI_PROVIDER` |
| `PLAN_EDIT_AI_PROVIDER` | Provider for the Plan chat's edit step (`propose_plan_edit`) only, e.g. `anthropic` when Gemini's tool calls prove unreliable; falls back to `CHAT_AI_PROVIDER`, then `AI_PROVIDER` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Required when a selected provider is `gemini`; model defaults to `gemini-2.0-flash` |
| `DATABASE_URL` | `postgresql://user:pass@host:port/db` |
| `AI_PROVIDER` | `anthropic` (default) or `gemini`. This and `CHAT_AI_PROVIDER` / `PLAN_EDIT_AI_PROVIDER` may name a model as `provider:model` (e.g. `gemini:gemini-4-neon`), which overrides `GEMINI_MODEL` / `ANTHROPIC_MODEL` for that role and travels with the provider through the fallback chain |
| `GARMIN_PERSONAL_API_KEY` / `GARMIN_OWNER_EMAIL` | Optional. Garmin Personal API key and the one Runner it serves (default: the first `ALLOWED_EMAILS` entry) |
| `WEATHER_ENABLED` | Open-Meteo weather for stored runs; defaults to true. The free API is for non-commercial use only |
| `GOOGLE_CLIENT_ID` | Google OAuth client id; the ID token's audience must match. The SPA reads the same value at build time as `VITE_GOOGLE_CLIENT_ID` |
| `ALLOWED_EMAILS` | Comma-separated emails allowed to sign in (case-insensitive); others get 403 |
| `SESSION_SECRET` | Signs the session cookie (HttpOnly, SameSite=Lax, one year); signing refuses an empty value |
| `COOKIE_SECURE` | Session cookie `Secure` flag; defaults to true. Set `false` for local development over plain http, or the browser drops the cookie |

<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
<!-- SPECKIT END -->

## Agent skills

### Issue tracker

Issues live in GitHub Issues for `datnt1997/running-coach` (via the `gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
