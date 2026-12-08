-- WP-215b (D32): which generation of an app's manifest a host runs (app.g<N>.yml). Forward-only, additive.
--   no row means generation 0 (the app.yml every host already runs); job_id is the job that changed it.
CREATE TABLE IF NOT EXISTS app_generations (
    app_id     TEXT PRIMARY KEY,
    generation INTEGER NOT NULL CHECK (generation >= 0),
    changed_at TEXT NOT NULL,
    job_id     TEXT
);
