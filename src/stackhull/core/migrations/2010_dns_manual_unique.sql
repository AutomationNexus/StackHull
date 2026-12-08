-- WP-205 (R7): SQLite's UNIQUE (name, kind, value) treats NULL values as distinct, so two host rows (value NULL)
-- for the same name could both exist. Forward-only: drop the duplicates first, keeping the lowest id of each
-- (name, kind, value-or-empty) group, then add a unique index that counts NULL as ''.
DELETE FROM dns_manual
WHERE id NOT IN (SELECT MIN(id) FROM dns_manual GROUP BY name, kind, COALESCE(value, ''));
CREATE UNIQUE INDEX dns_manual_name_kind_value ON dns_manual (name, kind, COALESCE(value, ''));
