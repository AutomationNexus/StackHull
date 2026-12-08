-- WP-212 (D26): auto-update is off by default for every app. Forward-only, runs once.
--   * every installed app gets auto_update = 0 (an operator who turns one back on later keeps it on);
--   * the stored `updates` group, if any, is pinned to notify_only_default = true, so an explicit old
--     `false` cannot re-enable auto-update for new installs (no row: the new code default, true, applies);
--   * one activity row with the count only, written only when some app is installed.
INSERT INTO activity(ts, actor, action, target, detail_json)
SELECT strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'system', 'updates.auto_off_default', NULL,
       json_object('apps', COUNT(*))
FROM apps
WHERE installed = 1
HAVING COUNT(*) > 0;

UPDATE apps SET auto_update = 0 WHERE auto_update <> 0;

UPDATE settings
SET value_json = json_set(value_json, '$.notify_only_default', json('true')),
    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE key = 'updates' AND json_valid(value_json);
