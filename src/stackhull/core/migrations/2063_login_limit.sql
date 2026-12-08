-- v1.5 M1: the login lockout (S8) survives a restart. One row per counted key — an address or the
-- non-loopback global ceiling — so a process restart no longer refunds an attacker's failures.
-- Forward-only, additive: a new table, no existing row is touched. The limiter keeps its in-memory
-- fast path and writes each change here; rows quiet for a whole window are pruned on failure.
--   key: 'global' or the address; fails: JSON array of failure times (epoch seconds);
--   strikes: earned doublings; until: the lock's end; last_fail: the last failure (age for pruning).
CREATE TABLE IF NOT EXISTS login_limit (
    key       TEXT PRIMARY KEY,
    fails     TEXT NOT NULL,
    strikes   INTEGER NOT NULL DEFAULT 0,
    until     REAL NOT NULL DEFAULT 0,
    last_fail REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS login_limit_last_fail ON login_limit(last_fail);
