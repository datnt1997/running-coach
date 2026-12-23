-- The most km a week the runner handled lately; NULL means their current weekly distance.
ALTER TABLE user_goals ADD COLUMN recent_peak_weekly_km REAL;
