-- named certificates (ARCH section 4, ADR-069). Owned by WP-62 part a.
--
-- Additive only: no row is rewritten. `default` keeps following edge.domain and certs.wildcard,
-- which is what a NULL base_domain/wildcard means, and the shared cloudflare.dns_token, which is
-- what a NULL provider_ref means. `challenge` is already a per-row column; from here a named
-- certificate keeps the challenge it was created with instead of the global setting.
ALTER TABLE certs ADD COLUMN base_domain TEXT;
ALTER TABLE certs ADD COLUMN wildcard INTEGER CHECK (wildcard IN (0, 1));
ALTER TABLE certs ADD COLUMN provider_ref TEXT;

-- Which certificate an app is served by. No row means `default`, so an install that never
-- assigns anything keeps today's behaviour. `cert_name` carries no foreign key on purpose: a
-- failed first issue rolls its pending row back (certs/store.py `point`), and a certificate
-- that is still assigned must be refused by the store, not by a constraint that aborts a
-- rollback.
CREATE TABLE cert_assignments (
    app_id TEXT PRIMARY KEY,
    cert_name TEXT NOT NULL DEFAULT 'default',
    updated_at TEXT NOT NULL
);
