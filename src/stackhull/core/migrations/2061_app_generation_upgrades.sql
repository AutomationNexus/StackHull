-- WP-233a: one row per `app.generation_upgrade` run of any app (generation N -> N+1). Forward-only, additive.
--   The columns and the state CHECK are those of `stalwart_upgrades` (2051), plus:
--   app_id, from_generation, to_generation: the hop the run made (one generation at a time);
--   finished_at: when the row last reached a terminal state (the 7-day rollback window counts from it);
--   finalized_at: when the operator finalized it (the pinned snapshot is released; no rollback after that).
-- The backfill copies every `stalwart_upgrades` row with its id (Stalwart 0 -> 1): a `done` row keeps its pinned
-- snapshot and recorded images, so its rollback still works, and its window counts from its last update.
-- `stalwart_upgrades` is kept and never written again.
CREATE TABLE IF NOT EXISTS app_generation_upgrades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id          TEXT NOT NULL,
    from_generation INTEGER NOT NULL CHECK (from_generation >= 0),
    to_generation   INTEGER NOT NULL CHECK (to_generation > from_generation),
    job_id          INTEGER,
    phase           TEXT NOT NULL DEFAULT 'preflight',
    state           TEXT NOT NULL CHECK (state IN ('running', 'done', 'failed', 'rolled_back', 'restore_needed')),
    snapshot_id     TEXT,
    counts_json     TEXT NOT NULL DEFAULT '{}',
    images_json     TEXT NOT NULL DEFAULT '{}',
    verdict         TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    finished_at     TEXT,
    finalized_at    TEXT
);
CREATE INDEX IF NOT EXISTS app_generation_upgrades_app ON app_generation_upgrades(app_id, id);
INSERT INTO app_generation_upgrades(id, app_id, from_generation, to_generation, job_id, phase, state, snapshot_id,
                                    counts_json, images_json, verdict, created_at, updated_at, finished_at)
SELECT id, 'stalwart', 0, 1, job_id, phase, state, snapshot_id, counts_json, images_json, verdict, created_at,
       updated_at, CASE WHEN state = 'running' THEN NULL ELSE updated_at END
FROM stalwart_upgrades
WHERE id NOT IN (SELECT id FROM app_generation_upgrades);
