-- the stored migration dry-run reports (ARCH section 23). Owned by WP-16.

-- report_json is the report model with stored=true. It holds no secret value by construction (S1).
-- source is who ran it: the CLI in-process, or the migrate.dryrun job. The newest 20 are kept.
CREATE TABLE migrate_reports (
    id TEXT PRIMARY KEY,
    generated_at TEXT NOT NULL,
    v1_version TEXT,
    plan_hash TEXT NOT NULL,
    blocker_count INTEGER NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('cli','job')),
    report_json TEXT NOT NULL
);
