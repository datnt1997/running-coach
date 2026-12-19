# Product clarification

Worksheet for the "Delegation & the builder's toolkit" lesson (AI Fluency for Builders),
applied to Running Coach. "From the repo" lines quote what the project already says.
"My answer" lines are mine to fill: they are judgment calls, not implementation.

## 1. Problem brief (one page at most)

### Who are the users, specifically?

From the repo (specs/mission.md): "a single user" training for a half marathon
(1:44:00 or slower) or a full marathon (3:59:00 or slower).

My answer: me first. I have run for 6 years, have decent technique, and train for
health, balanced against work, not for performance. Today I use Gemini with a skill
built from Daniels' book, plus Strava; every new chat window forgets everything.
Earlier idea (2026-12-18): a few runners I already know. Not newbies: run clubs in
HCM already serve them (my assumption, not yet checked with any newbie).
The runners I know have run for years, have a training habit, race, and are well
connected. Today they follow ready-made plans from the web or ask an AI assistant.

### What do they need, as an outcome rather than a feature?

My answer: I open the coach any day and it already knows my history, my
limits and my latest run, so I never explain myself again.
It makes the most of the time I have and never crams sessions in a way that
would injure me.

From the repo: "User crosses the finish line of their target event having trained
consistently and injury-free."

### What does a great solution feel like to use?

My answer: when I ask, it fetches my latest activity itself and analyses it, with
no screenshots (what I like most today). It never gives me the wrong workout and never forgets what I
told it before (what annoys me today).

### What are the real constraints?

Budget, running cost per runner, devices, Strava access, language, privacy.

From the repo: Vietnamese first; activity data comes from Strava.

My answer: I ask the coach from my computer. I will spend at most 500,000 VND a
month on AI and hosting together, since only I use it.

## 2. Delegation plan

One row per toolkit capability.
Mode: Automation (AI does, I check), Augmentation (we work together),
Agency (AI acts inside boundaries I set).

| Capability | Mode | What AI does | What I keep for myself |
|---|---|---|---|
| Empathy | Augmentation | Researches, asks questions, pushes back | Using the app for real, talking to runners |
| Design | Augmentation | Proposes options and tests | How the coach behaves, e.g. warn or refuse |
| Architecture | Augmentation | Compares options and trade-offs | The choice, above all one that is hard to reverse |
| Implement | Automation | Writes code and tests from an issue | Reviewing the PR, trying it |
| Judgement | Augmentation | Runs evals, reviews code, points out faults | Whether the coach's advice is right and safe for my body |
| Shipping | Automation | Runs checks, drafts the PR and changelog | Merge, deploy, when it is good enough to use |

## 3. Acceptance tests (5 to 7)

Each one must be concrete enough that a stranger can judge pass or fail.

1. When I miss a session and ask the coach to rearrange the week, the new week
   stays within the week's km, and the coach never proposes two Quality days in a
   row (e.g. tempo then intervals). If I ask for that myself, it says so, suggests
   an alternative and lets me choose. A Quality day followed by an all-E long run is
   fine. "Quality" is as in GLOSSARY.md: a long run counts only if it has M, T, I
   or R running. This is my preference; Daniels allows back-to-back Q days.
2. Three Quality days in a row are always refused, even when I ask for them,
   including across two Plan weeks (e.g. Saturday, Sunday, Monday).
3. After an interval session I ask the coach and get comments on each rep (pace
   against the target) and on the session as a whole, with no screenshots or typed
   numbers.
4. I confirm a fact (an injury, a busy day), open the coach again 30 days later,
   and its plan and answers still respect it without my repeating it.
5. When I ask what to run today, the coach gives the same workout type, distance,
   pace zone and heart rate zone as the saved Plan.

## Open questions

- Recovery after a race is my own need, not only a frequent racer's: I ran a FM on
  2026-12-06, Gemini has me rebuilding until 2026-12-28, and the app has no way to
  plan that phase.
- I train for health, but the app requires a Goal with a distance, target time and
  race date (at least 6 weeks away). What do I use between races?
- Runners who race often are not served today: one active Goal, no secondary races,
  no recovery after a race, only HM and FM. In scope or not?
- What goes wrong for them with a web plan plus a general AI chat? Not yet known.
- Do their target times fall inside the supported range (HM 1:44:00 or slower,
  FM 3:59:00 or slower)? Experienced runners may be faster.
- Decided (2026-12-18): me first, then many people if it works well for me. The
  mission still says "a single user" and lists multi-user as out of scope.
- Blocker to resolve: Strava's API Policy 5.3 (effective 2026-06-01) forbids using
  Strava data in the operation of an AI application, including putting it in a
  context window. No personal-use exception was found there; only Strava's own MCP
  is excluded. The app sends Strava API data to an AI model. See
  https://www.strava.com/legal/api_policy
  These terms are the latest and override Strava's 2024 announcement that coaching
  platforms were still allowed: plan on the app not using Strava API data with AI.
- Replacement for my own use: Garmin's Personal API (own data, JSON and FIT, pull
  only; https://developer.garmin.com/gc-developer-program/overview/). Its
  Supplemental Terms (updated 2026-10-01) allow apps I develop or run for my own
  use, forbid sharing the key, and say nothing about AI. They supplement the Garmin
  Terms of Use. Many users would need Garmin's business programme.
- My observation (2026-12-18): serious trainers around me use Garmin or COROS;
  Suunto and Apple Watch are rare. So two connectors, Garmin first. COROS access
  and terms are not verified.

## Roadmap (decided 2026-12-18)

1. Now: build for myself, keeping the Strava API for its webhook. I know this is
   against Strava API Policy 5.3 even with one user and no money, and that Strava
   can cut my access or claim against me. Only my own data goes through it.
2. After 1-2 months of real use: do I still open the app after each run? If not, it
   stays a personal tool.
3. If so: let a few runners I know try it by uploading FIT files.
4. Only when someone puts up with that, or is willing to pay: set up a legal entity
   and apply to Garmin (and COROS) for business access. No company or application
   before then.

