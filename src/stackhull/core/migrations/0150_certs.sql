-- the certificate row (ARCH section 4). Owned by WP-15.

-- version is the store version Traefik references (0 = none). 'failed' with version > 0 means the
-- previous version is still served. not_after is an ISO-8601 UTC timestamp.
CREATE TABLE certs (
    name TEXT PRIMARY KEY,
    domains_json TEXT NOT NULL DEFAULT '[]',
    challenge TEXT,
    issuer TEXT,
    serial TEXT,
    not_after TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','active','failed')),
    staging INTEGER NOT NULL DEFAULT 0 CHECK (staging IN (0,1)),
    last_error TEXT,
    last_attempt_at TEXT,
    updated_at TEXT NOT NULL
);
