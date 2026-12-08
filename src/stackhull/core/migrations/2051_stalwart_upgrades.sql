-- WP-215e (D32): one row per `stalwart.upgrade` run (0.15.5 -> 0.16.27 on a copy -> stalwart-migrate -> 1.1.1).
-- Forward-only, additive.
--   phase: the last phase the run entered (preflight | snapshot | convert | migrate | cutover | verify | rollback)
--   state: running | done | failed | rolled_back | restore_needed
--   snapshot_id = the pinned `stalwart-upgrade` backup set; counts_json = accounts, domains and DKIM selectors seen
--   on 0.15 (numbers only); images_json = the 0.15 deployment's image refs recorded at P1 (repo, tag, digest and
--   the v1/adopted marks), which a rollback redeploys; verdict = one line for the operator.
CREATE TABLE IF NOT EXISTS stalwart_upgrades (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER,
    phase       TEXT NOT NULL DEFAULT 'preflight',
    state       TEXT NOT NULL CHECK (state IN ('running', 'done', 'failed', 'rolled_back', 'restore_needed')),
    snapshot_id TEXT,
    counts_json TEXT NOT NULL DEFAULT '{}',
    images_json TEXT NOT NULL DEFAULT '{}',
    verdict     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
