-- WP-49: the setup wizard's install order runs server-side (ARCH section 22, R47). One plan per
-- install: `start` replaces the previous plan's rows, so the table never grows without bound.
-- Additive only; the manager advances a row and submits that app's normal `app.install` job.
CREATE TABLE setup_install_plan (
    position INTEGER PRIMARY KEY,
    app TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')),
    job_id INTEGER,
    error TEXT,
    updated_at TEXT NOT NULL
);
