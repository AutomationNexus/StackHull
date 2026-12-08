-- Phase 4: per-app update profile. Pinned stops checks and offers for the app; notify offers and announces;
-- safe is the scheduled safe set (auto_update on); manual offers quietly. NULL derives: safe when auto_update
-- is on, notify when off, so existing installs need no backfill.
ALTER TABLE apps ADD COLUMN update_profile TEXT
    CHECK (update_profile IN ('pinned','notify','safe','manual'));
