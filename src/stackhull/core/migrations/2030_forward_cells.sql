-- WP-211: the forward check's per-cell matrix (family x vantage). Forward-only, additive.
--   one row per (target, cell); target = '<app>:<port>/<proto>' (ids only, never an address or a name);
--   since = when the state last changed, live_at = the last live (verified) result, created_at = first row
--   (a row older than the app's last app.removed belongs to the previous install and is ignored).
CREATE TABLE IF NOT EXISTS forward_cells (
    target     TEXT NOT NULL,
    cell       TEXT NOT NULL CHECK (cell IN ('v4_tunnel', 'v6_tunnel', 'v4_hairpin', 'v6_hairpin')),
    state      TEXT NOT NULL CHECK (state IN ('verified', 'failed', 'inconclusive', 'no_vantage', 'config_ok', 'config_bad')),
    reason     TEXT,
    proof      TEXT,
    checked_at TEXT NOT NULL,
    since      TEXT NOT NULL,
    live_at    TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (target, cell)
);
