-- WP-159 (D22): the per-app "own" VPN mode is removed; every VPN app joins the one shared tunnel.
--
-- Each app's stored `options.vpn` group is rewritten by exactly the rules of `apps.vpn.app_group`, which
-- applies them again on every read (tests/unit/test_vpn_own_removed.py runs both on the same rows):
--
--   * `enabled` becomes a JSON boolean: on for `true`, a non-zero number, or a "true"/"1"/"yes"/"on" string
--     (trimmed, any case), off otherwise (`apps.vpn.is_on`: odd stored data fails closed, onto the tunnel);
--   * a group whose `mode` is "shared" keeps its non-empty `lan_subnets` array and `mode: "shared"`, the
--     marker that says they are a shared member's extra LAN subnets;
--   * every other non-empty key moves under an inert `legacy_own` key that nothing reads but the
--     `vpn.legacy_own` doctor check: the old own tunnel's provider, type, endpoint, servers and addresses,
--     and `lan_subnets` without the marker (an own group's, or a mode-less one's: the old default mode was
--     own), so they never widen the shared tunnel. An existing `legacy_own` object is kept and its keys win;
--   * empty values (null, "", [], {}), credential echoes and any other `mode` are dropped.
--
-- A rewritten group is a fixed point of these rules, so a second run changes nothing (idempotent). The
-- `vpn` record (the shared tunnel itself) is never touched. Per-app credentials (`<app>.vpn_*` in the
-- secret store) are not in this table and are never deleted here: data-only, forward-only, accretive.
CREATE TEMP TABLE _wp159_vpn AS
SELECT id,
       options_json AS o,
       COALESCE(json_type(options_json, '$.vpn.mode') = 'text'
                AND json_extract(options_json, '$.vpn.mode') = 'shared'
                AND json_type(options_json, '$.vpn.lan_subnets') = 'array'
                AND json_array_length(options_json, '$.vpn.lan_subnets') > 0, 0) AS keep
FROM apps
WHERE id <> 'vpn'
  AND json_valid(options_json)
  AND json_type(options_json, '$.vpn') = 'object';

-- every moved or kept value as JSON text (`j`), so it survives the subquery as JSON and not as a string
CREATE TEMP TABLE _wp159_kv AS
SELECT v.id, e.key,
       CASE e.type WHEN 'true' THEN 'true' WHEN 'false' THEN 'false' WHEN 'null' THEN 'null'
                   WHEN 'object' THEN e.value WHEN 'array' THEN e.value ELSE json_quote(e.value) END AS j
FROM _wp159_vpn AS v, json_each(v.o, '$.vpn') AS e
WHERE e.key NOT IN ('enabled', 'mode', 'legacy_own',
                    'wireguard_private_key', 'wireguard_preshared_key', 'openvpn_user', 'openvpn_password')
  AND NOT (v.keep AND e.key = 'lan_subnets')
  AND NOT (e.type = 'null'
           OR (e.type = 'text' AND e.value = '')
           OR (e.type = 'array' AND json_array_length(e.value) = 0)
           OR (e.type = 'object' AND NOT EXISTS (SELECT 1 FROM json_each(e.value))))
  AND NOT (json_type(v.o, '$.vpn.legacy_own') IS 'object'
           AND EXISTS (SELECT 1 FROM json_each(v.o, '$.vpn.legacy_own') AS k WHERE k.key = e.key))
UNION ALL
SELECT v.id, e.key,
       CASE e.type WHEN 'true' THEN 'true' WHEN 'false' THEN 'false' WHEN 'null' THEN 'null'
                   WHEN 'object' THEN e.value WHEN 'array' THEN e.value ELSE json_quote(e.value) END
FROM _wp159_vpn AS v, json_each(v.o, '$.vpn.legacy_own') AS e
WHERE json_type(v.o, '$.vpn.legacy_own') IS 'object';

CREATE TEMP TABLE _wp159_new AS
SELECT v.id,
       json_object('enabled', json(CASE
           WHEN json_type(v.o, '$.vpn.enabled') = 'true' THEN 'true'
           WHEN json_type(v.o, '$.vpn.enabled') IN ('integer', 'real')
                AND json_extract(v.o, '$.vpn.enabled') <> 0 THEN 'true'
           WHEN json_type(v.o, '$.vpn.enabled') = 'text'
                AND lower(trim(json_extract(v.o, '$.vpn.enabled'), char(32, 9, 10, 13)))
                    IN ('true', '1', 'yes', 'on') THEN 'true'
           ELSE 'false' END)) AS base,
       CASE WHEN v.keep THEN json_extract(v.o, '$.vpn.lan_subnets') END AS lan,
       (SELECT json_group_object(kv.key, json(kv.j)) FROM _wp159_kv AS kv WHERE kv.id = v.id) AS legacy
FROM _wp159_vpn AS v;

UPDATE apps
SET options_json = (
    SELECT json_set(apps.options_json, '$.vpn', json(
               CASE WHEN n.legacy = '{}' THEN
                        CASE WHEN n.lan IS NULL THEN n.base
                             ELSE json_set(n.base, '$.mode', 'shared', '$.lan_subnets', json(n.lan)) END
                    ELSE json_set(CASE WHEN n.lan IS NULL THEN n.base
                                       ELSE json_set(n.base, '$.mode', 'shared', '$.lan_subnets', json(n.lan)) END,
                                  '$.legacy_own', json(n.legacy))
               END))
    FROM _wp159_new AS n WHERE n.id = apps.id)
WHERE id IN (SELECT id FROM _wp159_new);

DROP TABLE _wp159_new;
DROP TABLE _wp159_kv;
DROP TABLE _wp159_vpn;
