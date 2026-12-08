-- WP-313 (Phase AUDIT): the append-only activity table had no index besides its primary key, and the scheduler's
-- housekeeping (and its readers) scan it by time, action, target and actor. Forward-only, additive: indexes only;
-- the table and its rows are untouched.
--   idx_activity_ts_action     self-rollback's `ts >= ? AND action LIKE 'job.%.start'` (covering) and `since` filters
--   idx_activity_action_id     `action = ? ORDER BY id DESC` (latest row of an action: doctor, notify, drift, updates)
--   idx_activity_target_action `target = ? AND action ...` (per-app checklist, forward, adguard, apply readers)
--   idx_activity_actor_id      the Activity list filtered by actor / excluding actors, newest first
CREATE INDEX IF NOT EXISTS idx_activity_ts_action ON activity (ts, action);
CREATE INDEX IF NOT EXISTS idx_activity_action_id ON activity (action, id);
CREATE INDEX IF NOT EXISTS idx_activity_target_action ON activity (target, action, id);
CREATE INDEX IF NOT EXISTS idx_activity_actor_id ON activity (actor, id);
