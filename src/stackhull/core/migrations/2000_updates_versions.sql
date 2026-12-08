-- WP-207 (D25): the version check. A newer tag inside the app's pinned series, its bump class, a
-- known-breaking-jump block, the operator's skip and hold, and when/how the tag listing last ran.
-- Forward-only: nullable columns, no backfill; rows without an `update:` block keep them NULL.
ALTER TABLE updates ADD COLUMN available_tag TEXT;
ALTER TABLE updates ADD COLUMN available_version TEXT;
ALTER TABLE updates ADD COLUMN bump TEXT;
ALTER TABLE updates ADD COLUMN blocked_reason TEXT;
ALTER TABLE updates ADD COLUMN skipped_tag TEXT;
ALTER TABLE updates ADD COLUMN held_tag TEXT;
ALTER TABLE updates ADD COLUMN tags_checked_at TEXT;
ALTER TABLE updates ADD COLUMN tags_error TEXT;
