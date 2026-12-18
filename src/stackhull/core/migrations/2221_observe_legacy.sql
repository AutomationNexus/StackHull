-- Push observe replaces the 1.x pull settings: observe.targets, observe.scrape_interval_s,
-- federation.sites and federation.scrape_interval_s are gone from the model.
--
-- Forward-only, runs once:
--   * the stored `observe` and `federation` groups are copied as they are into one `observe_legacy` row
--     ({"observe": ..., "federation": ...}, null for a group never stored), so the startup upgrade can turn
--     targets and sites into agents and list what it could not. No row is written when neither group is
--     stored; an existing `observe_legacy` row is kept (never overwritten);
--   * then the removed keys are taken out of both groups, so no host carries a key the model no longer knows
--     (`SettingsStore.get` would ignore them, with a warning on every load).
-- Neither group holds a credential (those live in the secret store), so the staged copy holds none either.
-- `observe_legacy` is not a settings group: `SettingsStore` never loads it.
INSERT OR IGNORE INTO settings(key, value_json, updated_at)
SELECT 'observe_legacy',
       json_object(
           'observe', (SELECT json(value_json) FROM settings WHERE key = 'observe' AND json_valid(value_json)),
           'federation', (SELECT json(value_json) FROM settings WHERE key = 'federation' AND json_valid(value_json))
       ),
       strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE EXISTS (SELECT 1 FROM settings WHERE key IN ('observe', 'federation') AND json_valid(value_json));

UPDATE settings
SET value_json = json_remove(value_json, '$.targets', '$.scrape_interval_s'),
    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE key = 'observe' AND json_valid(value_json)
  AND (json_type(value_json, '$.targets') IS NOT NULL OR json_type(value_json, '$.scrape_interval_s') IS NOT NULL);

UPDATE settings
SET value_json = json_remove(value_json, '$.sites', '$.scrape_interval_s'),
    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE key = 'federation' AND json_valid(value_json)
  AND (json_type(value_json, '$.sites') IS NOT NULL OR json_type(value_json, '$.scrape_interval_s') IS NOT NULL);
