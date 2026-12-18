-- Push observe: the hub's agent tokens and receipt state. Forward-only and additive: two new tables, no
-- existing row is touched. An older release refuses a database that carries this id (DatabaseTooNew); a code
-- revert must keep this file.
--
-- observe_agent_tokens  one row per push token an agent was given. Only the sha256 of the token is stored,
--                       never the token; a revoked token keeps its row (revoked_at set) for the audit trail.
-- observe_agent_state   the hub's own receipt times per agent (agent clocks never count), and a short,
--                       redacted reason for the last failed push.
CREATE TABLE IF NOT EXISTS observe_agent_tokens (
    id         INTEGER PRIMARY KEY,
    agent_id   TEXT NOT NULL,
    sha256     TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_observe_agent_tokens_agent ON observe_agent_tokens(agent_id);

CREATE TABLE IF NOT EXISTS observe_agent_state (
    agent_id      TEXT PRIMARY KEY,
    first_push_at TEXT,
    last_push_at  TEXT,
    last_samples  INTEGER,
    last_bytes    INTEGER,
    last_error    TEXT
);
