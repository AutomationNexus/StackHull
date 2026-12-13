-- WP-192: when StackHull last checked a stored secret against the running app.
--
-- One additive, nullable column on secrets_index:
--   verified_at  the time a `credentials.verify` login with the stored value was accepted or
--                rejected by the app (that verdict also set in_use). NULL = never checked, or the
--                value changed since (core.secrets.SecretStore.set clears it). An "unknown" answer
--                (app down, auth disabled, unexpected reply) leaves the row as it was.
-- Forward-only; no backfill: nothing was ever checked before WP-192.
ALTER TABLE secrets_index ADD COLUMN verified_at TEXT;
