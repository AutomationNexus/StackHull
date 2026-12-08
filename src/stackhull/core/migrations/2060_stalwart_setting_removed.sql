-- WP-232 (D32 amended): the `stalwart` settings group (`upgrade_enabled`) is gone; a fresh install is always
-- Stalwart 1.x and the upgrade is always offered to a 0.15 host. Forward-only, runs once: drop the stored group so
-- no host carries a key the model no longer knows. (`SettingsStore.get` also ignores unknown stored keys.)
DELETE FROM settings WHERE key = 'stalwart';
