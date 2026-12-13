-- WP-67 / ADR-072: the operator's startup intent for an app, owned by the manager.
--
-- A service that binds a `required_external` root renders `restart: "no"` (it is not restored by
-- dockerd at boot), so something has to remember what the operator wanted it to be doing:
-- `running` (start it once its declared mounts verify) or `stopped` (never start it, from any
-- path). `hull app start`/`redeploy`/`install` write `running`, `hull app stop` and `remove` write
-- `stopped`, and the scheduled `mounts.reconcile` reads it. It is manager state, not a panel
-- feature: no API model, route or `cs` verb exposes it.
--
-- The default is `running`, so every app installed before this migration keeps the behaviour it
-- had under `restart: unless-stopped` — the one visible exception is an app the operator had
-- stopped by hand, which the first reconcile starts again (R60). A value that is not exactly
-- `running` is read as `stopped`, so a damaged row never causes an autonomous start.
ALTER TABLE apps ADD COLUMN desired_state TEXT NOT NULL DEFAULT 'running'
    CHECK (desired_state IN ('running', 'stopped'));
