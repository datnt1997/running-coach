# Garmin and FIT files replace Strava

Status: accepted (2026-12-21, #96, #102).

## Context

Strava's [API Policy](https://www.strava.com/legal/api_policy) 5.3 (effective 2026-06-01) does not allow
Strava data, or data derived from it, to be used to operate or evaluate an AI application, including
putting it into a model's context window. The app's coach is such an application.

The replacement is the Garmin Connect Personal API. Its Supplemental Terms (last updated 2026-10-01)
supplement the Garmin Terms of Use and say:

- An API key is personal: it may be used only by its holder, in applications they develop or operate for
  their own use, and may not be sold, transferred, disclosed or shared.
- Garmin may set and change rate limits, and throttle or suspend requests without notice.
- A violation may end access to the API and counts as a breach of the Terms of Use.
- They hold no clause about AI.

## Decision

- Runs come from FIT files: uploaded by any Runner, or pulled from Garmin for the one Runner who owns the
  personal key. No key serves anyone else.
- The Strava integration and its webhook are removed.
- No Strava data is kept. Nothing had been deployed, so the migrations were rewritten to create no Strava
  table or column, instead of adding one that deletes them.

## Consequences

- The one development database had its Strava data deleted once, on 2026-12-21. Workout notes and Weekly
  volumes in its Plan that may derive from Strava data were left; a new Plan clears them.
- A Runner without the key uploads files by hand. Serving many Runners from Garmin needs Garmin's business
  programme.
- The absence of an AI clause is read from the Supplemental Terms only. Check them, and the Terms of Use,
  again before a new key (a key lasts at most a year).
- Laps and heart rate come from the watch's file, so the app does not depend on what an API chooses to
  expose.
