-- the admin's TOTP second factor, its recovery codes and the login's pending challenges
-- (ARCH sections 4, 13). Owned by WP-53a; the secret itself lives in secrets/auth.totp_secret.

-- One row (D4): the CHECK pins it in the database itself. last_step is the replay guard: a
-- code is accepted only when its time step is newer than this.
CREATE TABLE admin_totp (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    enrolled_at TEXT,
    last_step INTEGER
);

-- Ten single-use recovery codes; only the argon2id hash is stored. used_at is the burn mark.
CREATE TABLE admin_recovery_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hash TEXT NOT NULL,
    used_at TEXT
);

-- A login's password step, until the code arrives: only sha256(id) is stored, like sessions.
-- created_at gives the five-minute expiry and attempts the five-failure ceiling.
CREATE TABLE login_challenges (
    id_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
