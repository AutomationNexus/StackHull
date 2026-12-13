-- One row per (consumer, capability, provider) (ARCH section 4, LINKS section 4). Mode and
-- status are separate: the operator sets the mode, the reconciler sets the status.
CREATE TABLE links (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    consumer          TEXT NOT NULL,
    provider          TEXT NOT NULL,
    capability        TEXT NOT NULL,
    mode              TEXT NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto','manual','off')),
    status            TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending','ok','checklist','error','conflict','exists-unmanaged','inactive')),
    fail_count        INTEGER NOT NULL DEFAULT 0,
    last_sync         TEXT,
    last_error        TEXT,
    managed_refs_json TEXT NOT NULL DEFAULT '[]',
    last_writes       INTEGER NOT NULL DEFAULT 0,  -- the writes of the last sync (hull links sync)
    UNIQUE (consumer, capability, provider)
);

CREATE INDEX links_provider ON links(provider);
