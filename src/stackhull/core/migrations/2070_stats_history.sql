-- v1.5 M4: the 60-second host and per-container stats history behind GET /api/system/stats/history.
-- Forward-only, additive: two new tables, no existing row is touched. core/stats_history.py samples
-- them once a minute and prunes them in the same run (host 7 days, container 1 day, plus a row cap).
--   stats_host: one row per host sample; load and the data root's disk are nullable (no /proc, or the
--     root is unreadable); mem_percent is derived on read, never stored.
--   stats_container: one row per app per sample (an app's containers are aggregated); cpu is null
--     until two samples exist. Primary key (at, app) keeps a re-run in the same second from doubling.
CREATE TABLE IF NOT EXISTS stats_host (
    at          REAL NOT NULL,
    cpu_percent REAL,
    mem_used    INTEGER NOT NULL,
    mem_total   INTEGER NOT NULL,
    load1       REAL,
    load5       REAL,
    load15      REAL,
    disk_used   INTEGER,
    disk_total  INTEGER
);
CREATE INDEX IF NOT EXISTS stats_host_at ON stats_host(at);

CREATE TABLE IF NOT EXISTS stats_container (
    at            REAL NOT NULL,
    app           TEXT NOT NULL,
    cpu_percent   REAL,
    mem_used      INTEGER NOT NULL,
    mem_limit     INTEGER NOT NULL,
    net_rx_bytes  INTEGER NOT NULL,
    net_tx_bytes  INTEGER NOT NULL,
    PRIMARY KEY (at, app)
);
CREATE INDEX IF NOT EXISTS stats_container_at ON stats_container(at);
