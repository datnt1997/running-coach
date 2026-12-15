---
status: accepted
---

# Hybrid plan generation: skeleton upfront, weeks detailed later

`POST /goal` used to generate every week and day of the Plan in one AI call. Weeks far from today are guesses: fitness, VDOT, injuries and missed workouts drift from what the model assumed in week 1, and the Plan chat and plan-edit pipeline mostly exists to patch that drift. A 16-week structured tool call is also more likely to be malformed or to break an intensity limit. We split generation in two: a **Skeleton** for the whole Plan upfront (built mostly in Python), and **Detailed weeks** filled in by the AI close to the day, from the actual runs and the current VDOT. Parent spec: #75.

## Considered options

- **Full plan upfront (status quo).** The runner sees the arc and every limit has its anchor, but far weeks cannot adapt except through edits, and the single call is large and fragile.
- **Pure week by week.** Adapts to actual runs, but loses periodization (peak, cutback weeks, taper), hides the arc from the runner, and removes the per-week Weekly volume that `check_plan_edit`, the Long run limit and `intensity_reasons()` use as their anchor.
- **"Regenerate the remaining weeks" as a first step.** Cheap, and it would show whether runners want adaptation. Rejected: it keeps the large call and the guessed far weeks, and the runner-visible result is a second full plan to review, not a smaller problem. It does not give the validators a stable anchor either.
- **Hybrid (chosen).** Skeleton upfront, detail later, rebase when reality diverges. The runner sees the arc, periodization is guaranteed by Python, the AI calls are small, and the validators keep their anchor.

## Decisions

- **Storage.** A new `plan_weeks` table, one row per Plan week: `week_number`, `phase`, `weekly_volume_km`, `long_run_limit_km`, `kind` (`build`, `cutback`, `taper`, `race`) and `detailed_at` (NULL while the week is skeleton-only). `workout_sessions` rows exist only for Detailed weeks. A skeleton-only week has a `plan_weeks` row and no days.
- **Weekly volume anchor.** For a skeleton-only week the Weekly volume and Long run limit come from `plan_weeks`, computed in Python from the Goal and the Current weekly distance (ramp within the progression limit, a cutback every 3rd or 4th week, taper reaching the race date). Once a week is detailed, the same row stays the anchor; detailing may not change it, and the edit check, the edit prompt and the Plan chat prompt read the row's Weekly volume (and Long run limit when it is not NULL) rather than the week's actual total. The one exception is a week an applied edit already recorded: its volume stays the one before the first applied edit. `check_plan_edit`, `intensity_reasons()` and the Long run limit run unchanged against it.
- **Detail trigger: lazy, idempotent, on app open.** When the runner opens the app, the server details every skeleton-only week that starts on or before `runner_today` + 7 days (the current week, the next one, and any past week not yet detailed), at most the 2 earliest per call, using `runner_today` (the runner's timezone, not UTC). The rest stay due and are caught up by the next read, so one bad call can fail at most 2 weeks. A second open, or two concurrent opens, detail a week at most once (the row lock on `plan_weeks` and `detailed_at` make it idempotent). Why not a scheduled job: it needs infrastructure the app does not have, runs on UTC unless given each runner's timezone, and would detail weeks for runners who never come back. Why not "a matched activity completes the week": a runner who skips a week would never get the next one. Opening the app is the moment the runner needs the week, and the actuals are freshest then.
- **Failure.** A failed detailing (AI error, malformed output, a run over the week's Long run limit) leaves the week skeleton-only, logs the failure, and the SPA shows a retry state for that week. The next app open retries, and the runner can retry by hand. A failure never blocks other weeks or the rest of the app.
- **Plan chat edits to a skeleton-only week.** Refused with reason `week_not_detailed`. The edit model only ever replaces whole days, and a week without days has nothing to replace. The chat tells the runner the week is not detailed yet and what it will be (its Weekly volume and kind).
- **VDOT refresh.** Stays runner-initiated: the fitness chat updates the Goal's VDOT. A refresh triggers a Rebase of the remaining skeleton weeks. No automatic refresh from Strava runs. The runner starts it from the Plan page ("Cập nhật thể lực") and nothing is sent until they confirm the result.
- **Redoing Detailed weeks on a VDOT refresh (#87).** A refresh that changes the Goal's VDOT also redoes the detail of a Detailed week that (a) has not started on `runner_today`, so the current week is never rewritten, (b) has no applied Plan chat edit and (c) has no matched Activity. Its `plan_weeks` row (Weekly volume, Long run limit, kind) does not change; only the workouts do, written like any week detailing, at the new paces (a NULL Long run limit is the formula on the volume). The request is stored (`plan_weeks.redo_requested_at`) and served in batches of at most 2 weeks, one AI call each, by reads of the Plan and by `POST /plan/{id}/redo`, which the open Plan page calls until none is left, so one confirm covers every eligible week. A failure keeps the old workouts and sets the batch aside for 5 minutes (`redo_failed_at`) so the other weeks go first and nothing loops; failed weeks are then retried one at a time, so a week that keeps failing does not take another down with it. A week that starts, is edited or gets a matched run first keeps its workouts for good. A refused or empty Rebase does not stop the redo. This is the only exception to "Detailed weeks never change", and only a runner-initiated refresh makes it: an adherence Rebase never does.
- **Existing Plans.** A migration backfills one `plan_weeks` row per existing Plan week with `detailed_at` set, from the stored workouts (Weekly volume as the week's total, as the validators already compute it). The backfill sets `kind` to `build` and `long_run_limit_km` to NULL (the real kind is unknown), so readers treat a NULL limit as "use the formula on the volume" and the SPA shows no badge for `build`. Existing Plans behave as before, with every week Detailed.

## Rebase rule

A **Rebase** recomputes only skeleton-only weeks, in Python, from the current weekly distance and VDOT; it never touches Detailed weeks (the redo after a VDOT refresh, above, is a separate step), and the race date, Goal time and phase layout stay fixed. It runs when either holds:

- **VDOT:** the runner refreshes the Goal's VDOT and it differs from the VDOT the skeleton was built on (any change: the runner chose to refresh).
- **Adherence:** over the last two completed Detailed weeks, the actual km are below 75% or above 115% of those weeks' Weekly volume. Missed workouts for illness or injury count; a single bad week does not trigger.

These thresholds are the starting values; tune them from real Plans. The rebase is logged and shown to the runner, and a Rebase that would break a limit is refused in the same way as an edit.

## Consequences

- Needs a migration (`plan_weeks` and the backfill), skeleton generation in Python with tests (progression, cutbacks, taper reach the race date), a week-detailing prompt that takes the skeleton, actual runs, pain or fatigue and the VDOT, and a new eval for detailing (`evals/plan_edit/` covers edits only).
- `plan_days()`, `GET /plan-edits`, `edit_snapshot()` and the SPA must handle weeks without days; the SPA shows the whole arc with Detailed and skeleton weeks distinguished.
- A runner who has not opened the app sees nothing detailed for a coming week until they do. Acceptable: nothing to run before opening the app that day.
- A generated Plan is smaller and fails less often, but weeks are now generated in many small calls: each needs the same malformed-output handling as today's.
- Tracked as sub-issues of #75.
