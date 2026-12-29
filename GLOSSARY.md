# Running Coach

A personal AI running coach: a runner sets a race goal, receives a training plan, and the plan adapts week by week from the runs their watch records.

## Language

### Goal

**Goal**:
The runner's race target: distance, target finish time, race date, weekly availability and injury history. A runner has exactly one active Goal at a time.
_Avoid_: Target, objective

**Weekly availability**:
The runner's hard limits on when and how much they can train, set per weekday: how many workouts (0, 1 or 2), the longest distance per workout, and whether Quality workouts are allowed. A Plan never breaks it; if the target looks out of reach within it, the coach says so.
_Avoid_: Schedule, preferences, days per week

**Training day**:
A weekday on which the weekly availability allows at least one workout. A day with two workouts is still one Training day.
_Avoid_: Run day, session day

**Quality workout**:
A demanding Planned workout: tempo, intervals, repetitions or marathon-pace running, which Daniels calls a Q session. A long run counts only when it includes such faster running. Weekly availability decides which weekdays may hold one. A run with any M, T, I or R segment is a Quality workout whatever its type says.
_Avoid_: Hard workout, key workout, quality session

**Intensity limit**:
The most distance one session may hold at one intensity (M, T, I or R), counting only the km at that intensity, as a share of the week's Weekly volume and an absolute cap: M 20% and 29 km, T 10%, I 8% and 10 km, R 5% and 8 km. A value equal to the limit passes.
_Avoid_: Intensity cap, intensity quota

**I bout**:
One continuous stretch of I (interval) running, adjacent I segments counting as one. It lasts at most 5 minutes at the Goal's I pace.
_Avoid_: Interval rep, rep (for a recorded effort see Work bout)

**Lap**:
One stretch of an Activity as the watch recorded it, ended by the watch at a set distance, by a structured workout's step or by the lap button.
_Avoid_: Split

**Work bout**:
The lap or adjacent laps of an Activity that the app reads as one fast effort, compared with a planned non-E Intensity segment. The coach and runners may call it a rep. When the laps do not clearly show the Work bouts, the app says per-rep data is unavailable instead of comparing them.
_Avoid_: Interval split

**Structured run**:
An Activity whose laps the Plan chat reads: its day's Planned workout has a non-E Intensity segment (or a Quality type and no segments). When a day has several Activities, the fastest is the Structured run.
_Avoid_: Interval activity

**Easy run**:
A Planned workout at conversational effort, used for recovery and to build weekly volume. A day may hold one or two.
_Avoid_: Recovery run, filler

**Active Goal**:
The Goal currently being trained for. Creating a new Goal replaces it: the old Goal and its Plan are kept as history but no longer drive the Match of new runs or the dashboard.
_Avoid_: Current goal, archived (for the replaced one, say "inactive")

**Plan**:
The week-by-week training schedule generated for a Goal. A Goal has exactly one Plan, which the runner can customize afterwards by chatting with the coach.
_Avoid_: Program, schedule, training plan (in prose; the table name `training_plans` stays)

**Skeleton**:
The whole Plan at week level, built mostly in Python when the Goal is created: for each week its phase, Weekly volume, Long run limit and kind (build, cutback, taper, race). It has no days, so the runner sees the arc from the start while the workouts stay open. See ADR 0003.
_Avoid_: Outline, macro plan

**Skeleton week**:
A Plan week that has its Skeleton row but no Planned workouts yet. Plan chat edits to it are refused (`week_not_detailed`). It keeps its Weekly volume, which later edits and limits use.
_Avoid_: Empty week, future week

**Detailed week**:
A Plan week whose days and Planned workouts the AI has filled in, from the Skeleton, the actual runs and the current VDOT, when the Runner opens the app in or just before that week. Every week of a Plan made before ADR 0003 is a Detailed week.
_Avoid_: Generated week, full week

**Rebase**:
Recomputing the remaining Skeleton weeks when reality diverges from them: the Runner refreshes the Goal's VDOT, or the actual km of the last two completed weeks fall below 75% or above 115% of their Weekly volume. A Rebase never changes Detailed weeks or the race date; separately, a VDOT refresh redoes the workouts of Detailed weeks that have not started, have no applied Plan edit and no matched Activity.
_Avoid_: Regenerate, reset

### Training

**Planned workout**:
One prescribed run in a Plan, on a given day of a given week. A day can hold more than one Planned workout.
_Avoid_: Session, workout session, training

**Intensity segment**:
One continuous bout of a Planned workout at a single intensity (E, M, T, I or R), with its distance. A workout's segments add up to its distance and are listed in running order; warm-up, cool-down and the jogs between repeats are E segments. 2 km E + 6 km T is a tempo run of 8 km with segments E 2, T 6.
_Avoid_: Interval, split, phase (reserved for the Plan's periodization)

**Strides**:
A supplementary drill added to an Easy or Long run, not an intensity: always 6 x 20 s with 50 s recovery, fixed in code. A Planned workout only records that it has strides; they add no Intensity segment and do not make it a Quality workout.
_Avoid_: Pick-ups, accelerations

**Missed workout**:
A Planned workout whose day has passed with no Activity matched to it. Its day can still change while its week is the current one. A Quality workout missed for a practical reason (busy, weather, travel) while the runner feels fine may move to a later day of the same week, its old day becoming rest. One missed because the runner was tired, ill or injured is dropped, never made up. Lost Easy distance may go to the week's remaining Easy runs. All of it stays within Weekly availability, the Long run limit and the Weekly volume, and the runner confirms the change.
_Avoid_: Skipped workout, failed workout

**Long run**:
The week's longest Planned workout. For a half marathon it stays within 25% of Weekly volume or 120 minutes, whichever comes first; for a marathon within 25% (30% when the week is under 64 km) or 150 minutes. The minutes are turned into km at the fast end of E pace plus 20 s/km.
_Avoid_: LSD, endurance run

**Weekly volume**:
The target total distance of one Plan week, set when the Plan is generated and shown to the runner. The coach keeps close to it when it adjusts the week.
_Avoid_: Weekly mileage, weekly load, weekly total

**Activity**:
One recorded effort of running: what the runner actually did, stored from the FIT file of their watch (uploaded, or downloaded from Garmin). This is the term in documents about the domain.
_Avoid_: Workout (reserved for the prescribed one)

**Run**:
The same thing as an Activity, under the name the code, the API and the screens use (`Run`, the `runs` table, `/runs`, "buổi chạy"). "Run" also names a kind of Planned workout in Easy run and Long run; on its own it never means a prescribed one.

**Match**:
The pairing of an Activity with the Planned workout it fulfils: same day, and where the day holds several Planned workouts, the one whose distance is nearest to the Activity's.
_Avoid_: Link, assignment

**Mismatched**:
A Match whose Activity distance is more than 30% away from its Planned workout's. A Planned workout of 0 km (rest) never mismatches.
_Avoid_: Off-plan

**Unmatched**:
An Activity with no Planned workout left on its day. Not a mismatch.
_Avoid_: Extra run, unplanned run

**Phase**:
One of Daniels' four training stages, each a block of consecutive Plan weeks: I foundation, II repetition work, III interval work, IV final quality work before the race.
_Avoid_: Stage, block, cycle, base/build/peak/taper

**Adherence**:
How closely a matched Activity followed its Planned workout, judged on pace, heart rate and load. Applies only to matched Activities, and is judged only when the Runner asks. Pace is judged on the Work bouts when the Planned workout has faster running, and is left unjudged when they cannot be told apart.
_Avoid_: Compliance, score

**Run comment**:
What the coach says about one Activity, judged from its Laps, made only when the Runner asks for it, then kept until the Runner asks for a new one ("Nhận xét buổi này"). Any Activity can have one; Adherence comes with it only when the Activity is matched.
_Avoid_: Feedback, review

**Week progress**:
What of the current Plan week's targets the stored runs have done: distance against the Weekly volume (met from 90%), Quality workouts and the Long run. The Long run line is the Planned workout of type long (the longest of them); one with faster running is also a Quality workout, but is shown and counted on the Long run line only, never on the Quality line. Week progress ignores which day a run happened on, one run counts for one Quality workout or the Long run, and heart rate plays no part. Computed on every read, never stored; independent of Match and Adherence.
_Avoid_: Weekly score, completion rate

**Weekly summary**:
A plain-text recap of one Plan week, one per Plan and week. Paused: no new ones are made.
_Avoid_: Weekly report, digest

### Coach conversations

**Fitness chat**:
The conversation before a Goal exists, in which the coach collects a race result and training signals to compute the runner's VDOT.
_Avoid_: Level chat, assessment chat, chat

**Plan chat**:
The one continuous conversation between a Runner and the coach after a Plan exists. Every message is stored per Runner and reloads on the chat page; each turn the model gets the coach's tone and method, the Runner's profile, Profile facts and Plan read fresh, and the last 20 messages. The coach may propose a Profile fact, saved only when the Runner confirms. The coach never diagnoses: for sharp pain, chest symptoms or dizziness it says to rest and see a doctor. It never changes the Goal's race, time or date; those start a new Goal. It may propose a Plan edit.
_Avoid_: Coach chat, chat

**Plan edit**:
A change to the Plan's days from today onward, proposed in the Plan chat and shown as a difference. Python checks it against Weekly availability, the Long run limit, each week's Weekly volume and the Missed workout rule, and refuses it with a reason if it breaks one; weeks already past, and days with a matched Activity, never change. It is applied only after the Runner confirms, and every applied edit is logged. A one-off override may break a Weekly availability limit on one day, at most once per Plan week, only when the Runner explicitly asks; it is shown and logged, and the availability itself stays as it was.
_Avoid_: Plan change, adjustment

**Rolling summary**:
A short text per Runner that compresses Plan chat messages older than the last 20, so a fact from long ago still reaches the model. The raw messages stay stored; the summary only replaces them in the prompt.
_Avoid_: Memory, history summary

**Profile fact**:
A lasting thing the coach knows about a Runner (an old injury, a schedule limit), kept as one short text. The coach proposes it in the Plan chat ("I'll remember: ..., OK?") and it is saved only after the Runner confirms. The facts page lists, edits and deletes them; every Plan chat turn reads them fresh.
_Avoid_: Memory item, note

### Sign-in

**Sign-in session**:
A signed cookie proving the browser holds an allowlisted Google identity. It is checked on every request and ends when the email leaves the allowlist. Not a training session: see Planned workout.
_Avoid_: Login token, user session

**Runner**:
An account, identified by its Google email. Every Goal, Plan, Activity, Activity analysis and Weekly summary belongs to exactly one Runner and is invisible to every other. The first Runner is the allowlisted owner, who receives all data that existed before accounts.
_Avoid_: User, account holder

### Fitness assessment

**Heart-rate zones**:
Five bpm ranges Python computes from the Runner's maximum and resting heart rate (set on their profile) by Garmin's default %HRR (heart rate reserve, Karvonen) method: Z1 49-63%, Z2 63-74%, Z3 74-84%, Z4 84-90%, Z5 90-100% of reserve, bpm = resting + share * (max - resting). Each Planned workout type has a target zone, shown on the plan and passed into plan and Adherence prompts. Without max and resting heart rate there are no zones and the app says what is missing; it never estimates a maximum heart rate. The profile may also hold an optional lactate-threshold heart rate; it is passed into Activity analysis to judge threshold workouts and is not used in the zone calculation.
_Avoid_: HR bands, intensity levels

**VDOT**:
The runner's single fitness number, computed from a recent race result (Daniels-Gilbert). It is shown to the runner with one decimal, and it is the only fitness input the plan generator receives: there is no beginner/intermediate/advanced label.
_Avoid_: Fitness score, rating, fitness level, planner label

**Current weekly distance** and **Longest recent run**:
The total distance the runner covers in a typical week now, and their longest single run lately. The fitness chat asks for them and manual entry takes them as two numbers. They are the starting point of the Plan: week 1 runs the current weekly distance. Not the same as Weekly volume, which is the Plan's target.
_Avoid_: Weekly mileage, base mileage

**Recent peak volume**:
The most distance a week the runner handled lately, for example before their last race; optional, the current weekly distance when not given. Up to it a build week rises 10%; above it the volume is held (half marathon 4 build weeks, marathon 3), then rises 1.6 km per run of the week, at most 16 km.
_Avoid_: Peak mileage, pre-race volume

**Predicted times**:
The race times implied by a runner's VDOT. Together with VDOT, these are the only fitness outputs the runner sees.
_Avoid_: Estimates, projections
