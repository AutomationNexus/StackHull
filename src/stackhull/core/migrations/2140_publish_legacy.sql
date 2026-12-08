-- 2140_publish_legacy.sql (WP-323a): host ports follow the exposure (D52, ADR-098).
--
-- An app installed on ``internal`` keeps whatever host ports it publishes today: closing them silently is
-- forbidden (D49), so the operator closes them per app (``app.close_ports``). A fresh row defaults to 0, and
-- every first install clears the flag again before it allocates (``lifecycle/install._install_one``).
-- Forward-only and accretive: one added column and one backfill UPDATE; nothing else is changed or removed.
ALTER TABLE apps ADD COLUMN publish_legacy INTEGER NOT NULL DEFAULT 0;
UPDATE apps SET publish_legacy = 1
 WHERE installed = 1 AND exposure = 'internal'
   AND EXISTS (SELECT 1 FROM ports WHERE ports.app_id = apps.id);
