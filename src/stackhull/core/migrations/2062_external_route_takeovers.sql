-- WP-240: one row per external route an app install took over (the saved route, for the automatic rollback and
-- `hull app takeover-undo`). Forward-only, additive: a new table, no existing row is touched.
--   app, host: the app installed and the route host it took (one DNS label);
--   row_json: the full external_routes row as it was (restored byte for byte);
--   taken_at: when the install deleted the route; restored_at: when the route was put back (NULL while taken).
-- A row is kept 7 days (lifecycle/route_takeover.py prunes it), the undo window.
CREATE TABLE IF NOT EXISTS external_route_takeovers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    app         TEXT NOT NULL,
    host        TEXT NOT NULL,
    row_json    TEXT NOT NULL,
    taken_at    TEXT NOT NULL,
    restored_at TEXT
);
CREATE INDEX IF NOT EXISTS external_route_takeovers_app ON external_route_takeovers(app, id);
