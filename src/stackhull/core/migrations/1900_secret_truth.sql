-- WP-190: whether a stored secret is the app's live credential ("truth state").
--
-- Two additive columns on secrets_index, both nullable:
--   source  who wrote the value: generated (CS made it), adopted (read from the v1 install),
--           harvested (read back from the running app), operator (entered or "Use as current
--           value"), rotated (a rotation committed it), derived (made from another secret).
--           NULL = written before WP-190, unrecorded.
--   in_use  1 = known to be what the app uses, 0 = known NOT to be (the app kept its own),
--           NULL = unknown. Nothing ever claims 1 without evidence.
--
-- Backfill (knowledge as of WP-190; source stays NULL on every existing row):
--   * default 1: a fresh install applies the values it generates, and operator-entered values,
--     tokens and keys are what the app was given;
--   * a secret of an app (`<app>.<name>`; the v1 state import leaves owner_app unset, so the
--     name decides) the migration adopted (its active deployment carries an `adopted`/`v1` image ref,
--     render.compose.adopted()), kind password, never rewritten since (rotated_at NULL: no adopt
--     hook, readback, "Use as current value" or rotation stored it) is NOT known to work:
--       - adguard and betterdesk keep the login they had under v1 (their adopt hook never
--         writes it), so the generated value is known not to be in use -> 0;
--       - stalwart (configure writes it) and code-server (its PASSWORD env is the value) apply
--         the stored one -> 1;
--       - every other app may or may not have taken it -> NULL (unknown).
-- The backfill is conservative: a first insert leaves rotated_at NULL, so a value that is actually in use
-- but was never rewritten since may show "not confirmed" until a hook, readback or "Use as current value"
-- records it.
-- Forward-only; a later write sets both columns from the writer (core.secrets.SecretStore.set).
ALTER TABLE secrets_index ADD COLUMN source TEXT CHECK (
    source IS NULL OR source IN ('generated', 'adopted', 'harvested', 'operator', 'rotated', 'derived')
);
ALTER TABLE secrets_index ADD COLUMN in_use INTEGER CHECK (in_use IS NULL OR in_use IN (0, 1));

UPDATE secrets_index SET in_use = 1;

UPDATE secrets_index SET in_use = CASE
        WHEN name IN ('adguard.admin_password', 'betterdesk.admin_password') THEN 0
        WHEN name IN ('stalwart.admin_password', 'code-server.password') THEN 1
        ELSE NULL
    END
WHERE kind = 'password'
  AND rotated_at IS NULL
  AND instr(name, '.') > 1
  AND EXISTS (
      SELECT 1 FROM deployments AS d, json_each(d.image_refs_json) AS r
      WHERE d.app_id = substr(secrets_index.name, 1, instr(secrets_index.name, '.') - 1)
        AND d.status = 'active'
        AND (json_extract(r.value, '$.adopted') = 1 OR json_extract(r.value, '$.v1') = 1)
  );
