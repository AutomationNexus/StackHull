-- WP-285 (Phase NetSeg, D50): the per-stack Docker networks' stored subnets and the migration job's progress, so every
-- later step (render, network creation, gluetun, doctor, the net.segment job) reads the same numbers instead of
-- re-picking them. Forward-only, additive: three new tables, no existing row is touched.
--   stack_networks: one row per stack bridge (the stack id from apps/stacks.py, or 'custom'). v6_subnet and v6_gateway
--     are NULL when the host's v6 mode is 'off' (or 'routed' with no prefix: the job refuses, no prefix is invented).
--     A row is never deleted when a stack id goes away; the doctor reports it.
--   net_segmentation: per-app progress of the net.segment job. status is 'pending', 'segmented', 'rolled_back' or
--     'failed'; last_error is human text, never a credential. It records progress only, never membership.
--   net_segment_state: the job's single 'phase' row ('pending', 'running', 'done', 'partial'; later WPs add more, so
--     there is no CHECK constraint).
CREATE TABLE IF NOT EXISTS stack_networks (
    stack      TEXT PRIMARY KEY,
    network    TEXT NOT NULL UNIQUE,
    v4_subnet  TEXT NOT NULL,
    v4_gateway TEXT NOT NULL,
    v6_subnet  TEXT,
    v6_gateway TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS net_segmentation (
    app_id     TEXT PRIMARY KEY,
    stack      TEXT NOT NULL,
    network    TEXT NOT NULL,
    status     TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS net_segment_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
