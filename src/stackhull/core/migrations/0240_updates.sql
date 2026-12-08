-- the digest check results (ARCH sections 4 and 15). Owned by WP-24; quarantined_until and
-- fail_count are written by WP-25's quarantine. Digests are the index digest of the tag.
CREATE TABLE updates (
    app_id            TEXT NOT NULL,
    container         TEXT NOT NULL,
    image             TEXT NOT NULL,
    tag               TEXT NOT NULL,
    current_digest    TEXT,
    available_digest  TEXT,
    checked_at        TEXT,
    last_result       TEXT,
    quarantined_until TEXT,
    fail_count        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (app_id, container)
);
