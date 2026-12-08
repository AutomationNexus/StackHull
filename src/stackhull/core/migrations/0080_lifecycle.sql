-- apps, deployments and jobs (ARCH section 4). Owned by WP-08.

CREATE TABLE apps (
    id TEXT PRIMARY KEY,
    installed INTEGER NOT NULL DEFAULT 0 CHECK (installed IN (0,1)),
    manifest_version_installed INTEGER,
    options_json TEXT NOT NULL DEFAULT '{}',
    exposure TEXT NOT NULL DEFAULT 'lan',
    auth_mode TEXT NOT NULL DEFAULT 'sso',
    auto_update INTEGER NOT NULL DEFAULT 1 CHECK (auto_update IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 'pending' is the install-in-flight row and WP-25's update crash journal.
CREATE TABLE deployments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_id TEXT NOT NULL REFERENCES apps(id),
    rev INTEGER NOT NULL,
    image_refs_json TEXT NOT NULL DEFAULT '{}',
    render_hash TEXT NOT NULL,
    snapshot_path TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending','active','superseded','rolled_back','failed')),
    created_at TEXT NOT NULL,
    UNIQUE (app_id, rev)
);

CREATE UNIQUE INDEX deployments_one_active ON deployments(app_id) WHERE status = 'active';

-- AUTOINCREMENT: ids are never reused after a prune. log_path is relative to the state dir.
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    app_id TEXT,
    params_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN
        ('queued','running','succeeded','failed','cancelled','interrupted')),
    progress INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    actor TEXT NOT NULL CHECK (actor IN ('operator','scheduler','system')),
    error TEXT,
    log_path TEXT NOT NULL
);

CREATE INDEX jobs_status ON jobs(status);
