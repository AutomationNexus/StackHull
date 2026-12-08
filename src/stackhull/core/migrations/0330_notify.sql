-- WP-33a: notification channels (ARCH section 4). Secret fields are named in config_json
-- ("secrets": {field: secret name}); their values live in secrets/, never here.
CREATE TABLE notify_channels (
    id TEXT PRIMARY KEY CHECK (length(id) BETWEEN 1 AND 32),
    kind TEXT NOT NULL CHECK (kind IN ('ntfy','discord','telegram','smtp')),
    config_json TEXT NOT NULL DEFAULT '{}',
    events_json TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    last_result_json TEXT
);
