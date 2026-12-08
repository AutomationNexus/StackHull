-- Backup sets found under the backup target (ARCH sections 4 and 16). Owned by WP-23.
-- status: ok | partial | failed | incomplete; scope is "all" or a comma-separated app list.
CREATE TABLE backups (
    id              TEXT PRIMARY KEY,
    ts              TEXT NOT NULL,
    scope           TEXT NOT NULL DEFAULT 'all',
    path            TEXT NOT NULL,
    size            INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL CHECK (status IN ('ok', 'partial', 'failed', 'incomplete')),
    retention_class TEXT NOT NULL DEFAULT 'daily',
    pinned          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX backups_ts ON backups(ts);
