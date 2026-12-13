-- WP-196 (ADR-085): DNS management foundation. Additive only: four new tables, no existing row is touched.
--
-- dns_manual: operator-declared records, relative to the zone (`name` is a label or `@`); `v6_suffix` is an
-- IPv6 interface id joined to the host's current prefix. dns_backups: pre-apply snapshots (newest 20 kept
-- by dns.store). dns_state: small facts. dns_pending: the review queue for records StackHull does not own.
CREATE TABLE dns_manual (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('host', 'cname', 'txt', 'mx', 'srv', 'caa')),
    v6_suffix TEXT,
    v4_mode TEXT NOT NULL DEFAULT 'none' CHECK (v4_mode IN ('nat', 'none', 'fixed')),
    v4_fixed TEXT,
    lan_addr TEXT,
    value TEXT,
    priority INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (name, kind, value)
);

CREATE TABLE dns_backups (
    id INTEGER PRIMARY KEY,
    taken_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE dns_state (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE dns_pending (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL CHECK (action IN ('delete', 'adopt', 'update_foreign')),
    record_json TEXT NOT NULL,
    live_id TEXT,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (action, record_json)
);
