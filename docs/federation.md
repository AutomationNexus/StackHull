# Federation

Federation lets one StackHull install show a read-only view of several independent sites. Each site
keeps its own database, settings and apps; nothing is merged and nothing is moved. The examples use
`example.com` and RFC 1918 addresses such as `192.168.1.10`.

## Connect two sites in 5 minutes

```
      hub  (role: hub)                                    spoke  (role: spoke, site id: node-b)
+------------------------------+   GET <target>/api/federation/metrics   +---------------------------+
| hull federation role hub     | --------------------------------------> | StackHull panel :8800     |
| hull federation site add ... |  Authorization: Bearer <token>          | (or its edge, or a proxy  |
+------------------------------+                                         |  that forwards /api/federation only) |
                                                                         +---------------------------+
```

The hub only reads from a spoke (one `GET` per site for metrics and one for logs). Nothing on a
spoke connects to the hub.

1. On the **spoke** (say `192.168.1.20`, or `node-b.example.com` behind its edge):

   ```sh
   hull setup --role spoke --site-id node-b --site-name "HomeServer"
   hull federation token mint       # prints the token once; copy it now
   ```

   `hull federation token mint` prints on its own line; the CLI never stores or shows it again.

2. On the **hub**:

   ```sh
   hull federation role hub
   hull federation site add node-b "HomeServer" http://192.168.1.20:8800 --token-stdin
   # paste the token when asked (echo is off), or pipe it in from a file or variable
   hull federation status
   ```

3. `hull federation status` and `hull federation site list` read the fleet live, so the site's
   state (`ok`, `stale`, `never`, `error`, `no-token`, `disabled`) shows as soon as the hub can
   reach the target.

The target is the spoke's base URL **as the hub reaches it**, with no path, query or credentials:

- over a LAN or VPN: `http://192.168.1.20:8800` (the spoke's panel port);
- through the spoke's own edge: `https://node-b.example.com`;
- through a reverse proxy: `http://10.0.0.5:9443`, if it forwards only `/api/federation/metrics` and
  `/api/federation/logs` to the panel.

Changing a site's target removes its stored token (`hull federation site set node-b --target ...`),
so store it again with `hull federation site token node-b --stdin` (piped or asked with echo off).
Removing a site (`hull federation site rm node-b`) forgets its token too.

**Traefik is a site edge, not part of the hub role.** The site that owns the public IP runs the
built-in edge and its certificates; a hub normally has no edge and no public exposure. If a hub has
apps of its own, route them through an edge site like any other app. Each install keeps its own
notification channels: nothing is synced. A site with an identity (`site.name`, else `site.id`)
prefixes every notification title with it — `[HomeServer] Certificate failed: default` — so the
operator sees which install sent the message.

## What a site is

A site is one StackHull install with a short identity, `site.id` (for example `node-b`). That slug is
what the site reports in its metrics, and it is the id a hub lists. A site without an id still runs,
but a hub cannot tell it apart from another one, so set the id first.

## Roles

| Role | What it does |
|---|---|
| `off` | The default. The site serves no federation metrics at all, even to a caller holding the right token. |
| `spoke` | Serves its metrics on `GET /api/federation/metrics` to a caller that presents the site's token. |
| `hub` | Holds no site data of its own; it reads every listed spoke's metrics and shows a fleet view. |

Only a hub may list sites. A spoke or an `off` site with a site list is rejected, because a site list
on a site that does not read other sites would be a token and target nobody uses.

## The token flow

The CLI wraps the same steps (`hull federation role`, `token mint`, `site add`, `site token`,
`site list`, `site set`, `site rm`, `status`, `logs run` — see [cli.md](cli.md#federation)).
Over the API:

1. On each spoke, set `federation.role` to `spoke`.
2. Mint the spoke's token with `POST /api/federation/token` from an admin session. The value is
   shown **once**; afterwards only the secret file (`secrets/federation-token`) holds it, and
   `GET /api/federation/token` reports only whether it exists and when it was last written.
3. On the hub, set `federation.role` to `hub` and list each site's `id`, `name` and base `target`
   URL (an `http://` or `https://` host with an optional port; a path, query, fragment or embedded
   credentials are refused). Paste each spoke's token into that site's row (see below), which
   stores it in the hub's secret store as `federation-<site id>`.
4. The hub reads `GET <target>/api/federation/metrics` with `Authorization: Bearer <token>` and
   parses only the site's fleet samples. The call goes through the spoke's own edge, so the target
   should be the spoke's panel name or an address that reaches it.

## Storing and rotating a hub's tokens

On the hub, each site row in Settings, Federation has a token field. Mint the token on the spoke
(step 2 above), paste it into the hub's row for that site and press **Save token**. The hub writes
it to its own secret store as `federation-<site-id>` (for example `federation-node-b`); no route
ever returns the value, and the page reports only that it was stored in this session. A row starts
as `unknown` because the page cannot read a stored value back.

The same actions are available over the API; both are hub-only and a value is never returned:

| Request | What it does |
|---|---|
| `PUT /api/federation/sites/<site-id>/token` with `{"token": "..."}` | Store the site's bearer, or rotate it. |
| `DELETE /api/federation/sites/<site-id>/token` | Remove it; the next fleet read marks that site `no-token`. |

Rotate by minting a new token on the spoke and storing it again with `PUT` (or **Save token**); the
old value stops working on the spoke as soon as it is re-minted. Deleting an absent token is not an
error (`removed: false`). The routes answer `409` off a hub and `404` for an id the hub does not
list, and a token that is empty, over 512 characters or contains whitespace or a control character
is refused with `422`.

## What is central and what is not

Central to a hub, in the hub's own state only:

- The read-only Fleet view, built from each spoke's `/api/federation/metrics` response.
- The per-site bearer tokens, in the hub's secret store (`federation-<site-id>`).
- Which sites the hub lists, and how often it reads them.
- The last good reading per site, kept in memory for at most `3 x scrape_interval_s`.

Never central, and never copied or controlled by a hub:

- Site databases, settings, installed apps, updates and credentials.
- The spoke's own federation token (`secrets/federation-token` on the spoke).
- Any write to a spoke: the hub's only outbound call is one `GET` per site.

Each site keeps working with the hub off, and the hub keeps working with a spoke off; a site that
fails to answer is reported `stale` or `never`, never as healthy.


## Logs

A hub can also collect recent container logs from each spoke into its **own** Loki, for one
search across the fleet. The model stays pull-only:

- A spoke serves `GET /api/federation/logs` with the same `secrets/federation-token` bearer and the
  same `role != "off"` gate as its metrics route. Nothing connects outward from a spoke, and the
  route has no write: it reads the spoke's own Loki and returns a page.
- A page is bounded by `since` (required ISO-8601), an optional `until` (default: now) and `limit`
  (default 1000, at most 5000). Every exported line is capped (8 KiB, then a `truncated` marker)
  and the whole page stops at 8 MiB of text, so one site can never flood a hub. Stream labels are
  Alloy's container/app/service labels; container environment variables are never exported.
- A site without Loki installed or running answers `409 no log store`.
- The hub job `federation.logs` runs every five minutes on a hub, under the `app:loki` lock and
  single-flight. It keeps one cursor per site in the hub database (`federation_cursors`:
  `site`, `since`, `updated_at`) and advances it **only after** that page was pushed into the hub's
  Loki, adding `site="<site-id>"` and `federation_source="spoke"` to each line's labels.
- A dead or tokenless site is skipped by id; the other sites still run. The cursor is left where it
  was, so the next run replays from the same point (a page boundary may repeat one line; lines are
  never dropped because a push failed).
- Loki retention is the hub bundle's: 14 days. Per-site volume is the site's own container output,
  so it is bounded by how much each app logs and by that retention, not by the fleet size.
- With the hub down, nothing on a spoke changes: each site keeps logging to its own Loki, and the
  hub catches up from its stored cursor when it returns. With no Loki on the hub the job is a
  no-op and the `federation.logs` doctor check warns.

`POST /api/federation/logs/run` (admin, hub only) queues one pull on demand and returns its job id.

## Fail-closed behaviour

- A site whose role is `off` answers `401` on its federation metrics route even when the caller
  presents the exact token.
- A missing or empty token file means **no** token is accepted; the route never falls back to open.
- The token is compared in constant time and is never logged or returned by any read route.
- The hub never writes to a spoke. Its only outbound call is the one `GET` per site.
- A failed fetch keeps the last good reading marked **stale** for at most three scrape intervals
  (`3 x scrape_interval_s`). A stale, failed or never-seen site reports `null` counters, never `0`,
  so a broken scrape is never shown as a healthy one.

The `federation.mode`, `federation.token`, `federation.sites` and `federation.logs` doctor checks
report the role, a spoke's missing token, a hub's sites whose token is missing, and whether a hub
has the Loki that collects site logs.
