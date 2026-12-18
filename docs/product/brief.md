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

My answer:

### What are the real constraints?

Budget, running cost per runner, devices, Strava access, language, privacy.

From the repo: Vietnamese first; activity data comes from Strava.

My answer:

## 2. Delegation plan

One row per toolkit capability (names to be taken from the course).
Mode: Automation (AI does, I check), Augmentation (we work together),
Agency (AI acts inside boundaries I set).

| Capability | Mode | What I keep for myself |
|---|---|---|
| | | |
| | | |
| | | |
| | | |
| | | |
| | | |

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
3.
4.
5.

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
- The mission says "a single user" and lists multi-user as out of scope, but the app
  has sign-in with an email allowlist and data owned per runner. Who is it for now?
