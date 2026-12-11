-- Small durable runtime facts that must survive a manager restart (core/runtime_state.py), such as "an edge apply is
-- still due". One row per key; value_json is a JSON document and never holds a secret, a token or job parameters.
-- Each row is written and deleted by the code that owns its key, so the table never grows without bound.
-- Forward-only, additive: one new table, no existing row is touched; an older release ignores it.
CREATE TABLE IF NOT EXISTS runtime_state (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
