-- WP-297 (Phase NetSeg): timed network grants to a tool app. An operator lets an installed tool reach one stack
-- network (the app's home at grant time) for a bounded time; the tool is live-connected with no aliases and the join
-- is removed at expiry or on revoke, never stored in compose. Forward-only, additive: one new table.
--   network is the app's home network when the grant was made (A's whole stack becomes reachable, not just A).
--   expires_at and created_at are the daemon's UTC ISO-8601 text; revoked_at doubles as the expiry stamp (the
--   net.grant_expire job sets it when it processes an expired row), so a row is active only while
--   revoked_at IS NULL AND expires_at > now.
CREATE TABLE IF NOT EXISTS net_grants (
    id         INTEGER PRIMARY KEY,
    tool       TEXT NOT NULL,
    app        TEXT NOT NULL,
    network    TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    actor      TEXT NOT NULL,
    revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_net_grants_expires ON net_grants (expires_at);
