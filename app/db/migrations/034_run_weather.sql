-- The weather of a run from Open-Meteo (`RunWeather`): temperature and humidity at its start and end,
-- and the wind. NULL for a run without a start position, when the call failed, and for runs stored
-- before, until the same file is received again. The position itself is not stored.
ALTER TABLE runs ADD COLUMN weather JSONB;
