CREATE TABLE schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Names and metadata only: values live in secrets/<name>, never here.
CREATE TABLE secrets_index (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('api_key','password','token','registry','derived')),
    owner_app TEXT,
    created_at TEXT NOT NULL,
    rotated_at TEXT
);

CREATE TABLE activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (actor IN ('operator','scheduler','system')),
    action TEXT NOT NULL,
    target TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TRIGGER activity_no_update BEFORE UPDATE ON activity
BEGIN SELECT RAISE(ABORT, 'activity is append-only'); END;

CREATE TRIGGER activity_no_delete BEFORE DELETE ON activity
BEGIN SELECT RAISE(ABORT, 'activity is append-only'); END;
