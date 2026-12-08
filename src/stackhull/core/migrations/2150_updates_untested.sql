-- WP-349a: tested-ceiling updates. The newest release above the container's tested ceiling (and below any
-- block) is stored beside the ordinary offer: offered, never automatic. Forward-only: nullable columns,
-- no backfill; the ceiling itself is read from the manifest, never stored.
ALTER TABLE updates ADD COLUMN untested_tag TEXT;
ALTER TABLE updates ADD COLUMN untested_version TEXT;
ALTER TABLE updates ADD COLUMN untested_bump TEXT;
ALTER TABLE updates ADD COLUMN untested_since TEXT;
