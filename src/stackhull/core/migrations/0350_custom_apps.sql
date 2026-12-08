-- WP-35a: operator-defined apps (ARCH section 4, D6). Secret values never go here: an env entry marked
-- secret is only named in definition_json and stored in secrets/ as custom-<slug>.<lowercased name>.
CREATE TABLE custom_apps (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    acknowledged_json TEXT NOT NULL DEFAULT '[]',
    definition_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
