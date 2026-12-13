-- WP-187 (ADR-083): external routes, operator-managed Traefik routes to backends that are not StackHull apps.
--
-- Additive only: a new table, no existing row is touched. `host` is one DNS label served as
-- `<host>.<edge.domain>`; `lifecycle/external_routes.py` validates it (render.traefik's label rule)
-- and `backend_url` before every write, so the checks here only pin the closed vocabularies.
-- `source` says who created the row: `operator` (API/CLI) or `migrate` (a v1 file-provider router
-- imported by the migration's step 6, which a rollback deletes again).
CREATE TABLE external_routes (
    host TEXT PRIMARY KEY,
    backend_url TEXT NOT NULL,
    tls_verify INTEGER NOT NULL DEFAULT 1 CHECK (tls_verify IN (0, 1)),
    auth TEXT NOT NULL CHECK (auth IN ('sso', 'none')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    source TEXT NOT NULL CHECK (source IN ('operator', 'migrate')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
