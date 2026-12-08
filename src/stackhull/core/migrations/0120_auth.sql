-- the admin account, server-side sessions and setup tokens (ARCH sections 4, 13). Owned by WP-12.

-- One admin (D4): the CHECK pins the single row in the database itself.
CREATE TABLE admin (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    argon2id_hash TEXT NOT NULL,
    password_changed_at TEXT NOT NULL
);

-- Only sha256(session id) is stored. login_id pairs the admin and sso rows of one login;
-- expires_at is the absolute expiry. 'cli' stays for ARCH parity and is never written.
CREATE TABLE sessions (
    id_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('admin','sso','cli')),
    login_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    reauth_at TEXT,
    expires_at TEXT NOT NULL,
    ip TEXT,
    ua TEXT
);

CREATE INDEX sessions_login ON sessions(login_id);

CREATE TABLE setup_tokens (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
