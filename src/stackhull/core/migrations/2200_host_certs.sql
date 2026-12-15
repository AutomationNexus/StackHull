-- Per-host certificates: one row per domain-exposed host (the panel, each app, each servable external route)
-- alongside the named certificates. `kind` tells the two apart; every existing row (including `default`) stays
-- a named certificate so a host that upgrades keeps its legacy `default` fallback until every host certificate
-- serves. Forward-only and additive: one new column with a default, no existing row is rewritten. An older
-- release refuses a database that carries this id (DatabaseTooNew); a code revert must keep this file, or hosts
-- that already applied 2200 would refuse to start.
ALTER TABLE certs ADD COLUMN kind TEXT NOT NULL DEFAULT 'named' CHECK (kind IN ('named', 'host'));
