-- WP-353: per-file digests of a deployment's stack (ADR-099). Forward-only: one new table, no backfill.
-- A deployment with no rows predates this migration and reads as "not checked" until its next deploy.
CREATE TABLE deployment_files (
    deployment_id INTEGER NOT NULL REFERENCES deployments(id),
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    mode INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (deployment_id, path)
);
