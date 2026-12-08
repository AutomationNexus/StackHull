-- WP-218 (D28): durable state of an app switch (a group member replaced by another). Forward-only, additive.
--   state: running | parked | rolling_back | rolled_back | finalized | failed | interrupted
--   snapshot_id = the pinned set of the old app, to_snapshot_id = the pinned set of the new app taken by a
--   rollback, retained_path = the parked config of the old app, window_end = end of the rollback window,
--   report_json = old options, exposure, tag and digest, key hashes, port/forward/DNS deltas, carried lists.
CREATE TABLE IF NOT EXISTS switches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id       TEXT NOT NULL,
    from_app       TEXT NOT NULL,
    to_app         TEXT NOT NULL,
    job_id         INTEGER,
    state          TEXT NOT NULL CHECK (state IN ('running', 'parked', 'rolling_back', 'rolled_back',
                                                  'finalized', 'failed', 'interrupted')),
    phase          TEXT NOT NULL DEFAULT '',
    snapshot_id    TEXT,
    to_snapshot_id TEXT,
    retained_path  TEXT,
    window_end     TEXT,
    report_json    TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS switches_group ON switches(group_id, state);
-- A host label a group's members answer on after a switch (WP-220c); one label has one owner.
CREATE TABLE IF NOT EXISTS switch_aliases (
    group_id   TEXT NOT NULL,
    host_label TEXT NOT NULL UNIQUE,
    from_app   TEXT NOT NULL,
    switch_id  INTEGER,
    created_at TEXT NOT NULL
);
