-- WP-25b: the digest an operator rolled back from, per container (ARCH section 15). Scheduled
-- updates and `hull update --all` skip that digest; a manual update of the app applies it and
-- clears the hold. A newer digest from the registry is not held.
ALTER TABLE updates ADD COLUMN held_digest TEXT;
