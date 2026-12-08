-- WP-254 (Phase STACKS): `setup_install_plan` now holds any batch install plan, not only the setup wizard's.
-- Additive only: one new column, so a plan stored before this release keeps working as the wizard's.
--   source: 'setup' (the wizard) or 'stack:<id>' (an "Install stack" batch). One plan per host still.
ALTER TABLE setup_install_plan ADD COLUMN source TEXT NOT NULL DEFAULT 'setup';
