-- Federation log collection: one cursor per spoke, the ISO-8601 window start the hub asks for next.
-- The row is written only after a page reached the hub's own Loki, so a failed pull replays instead
-- of silently skipping lines. Forward-only and additive: one new table, no existing row is touched.
-- An older release refuses a database that carries this id (DatabaseTooNew); a code revert must keep
-- this file, or hosts that already applied 2190 would refuse to start.
CREATE TABLE IF NOT EXISTS federation_cursors (
    site       TEXT PRIMARY KEY,
    since      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
