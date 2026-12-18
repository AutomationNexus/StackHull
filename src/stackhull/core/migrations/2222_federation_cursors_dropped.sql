-- Push observe: a spoke pushes its logs to the hub, so the hub's per-spoke log cursor (migration 2190) has no
-- reader left. Forward-only: the table goes; a 1.x release that still wants it refuses this database anyway
-- (DatabaseTooNew), so a rollback restores the pre-upgrade database copy instead.
DROP TABLE IF EXISTS federation_cursors;
