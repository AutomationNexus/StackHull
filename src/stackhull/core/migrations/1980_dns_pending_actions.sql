-- WP-198 (ADR-085): the review queue also holds StackHull creates and updates that a guard held back (review mode, the
-- write cap, stale facts). SQLite cannot widen a CHECK in place, so dns_pending is rebuilt; every row is kept.
CREATE TABLE dns_pending_new (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL CHECK (action IN ('create', 'update', 'delete', 'adopt', 'update_foreign')),
    record_json TEXT NOT NULL,
    live_id TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (action, record_json)
);
INSERT INTO dns_pending_new(id, action, record_json, live_id, reason, created_at)
    SELECT id, action, record_json, live_id, reason, created_at FROM dns_pending;
DROP TABLE dns_pending;
ALTER TABLE dns_pending_new RENAME TO dns_pending;
