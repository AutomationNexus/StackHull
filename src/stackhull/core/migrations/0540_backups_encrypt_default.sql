-- WP-54: encryption is on by default for a fresh install (ADR-067). This data migration pins it
-- off on an install that was already set up, so the new default cannot silently encrypt an
-- existing host before its recovery key has ever been shown (R51).
--
-- `SettingsStore.get` returns the model defaults when a group has no row, so the pin has to be a
-- stored row. It holds exactly `{"encrypt": false}`: writing any other field would pin the
-- code default of that field too, freezing the group against later default changes.
--
--   * admin row exists, no `backups` row  -> insert the group with only `encrypt: false`
--   * `backups` row exists, no `encrypt`   -> set that key to false, keep everything else
--   * no admin row (fresh database)        -> write nothing, so the new default applies
--   * a stored `encrypt` value             -> never overwritten
--
-- Data-only, idempotent, no schema change.
INSERT INTO settings(key, value_json, updated_at)
SELECT 'backups', '{"encrypt": false}', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE EXISTS (SELECT 1 FROM admin)
  AND NOT EXISTS (SELECT 1 FROM settings WHERE key = 'backups');

UPDATE settings
SET value_json = json_set(value_json, '$.encrypt', json('false')),
    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE key = 'backups'
  AND json_valid(value_json)
  AND json_type(value_json, '$.encrypt') IS NULL;
