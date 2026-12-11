# StackHull release notes

The panel and `cs self-update` show the sections between the version you updated from and the one you
run. One `## X.Y.Z` heading per release, newest first. The full notes are in the project changelog
(`CHANGELOG.md`).

## 1.9.1

- The nightly drift check now compares each app's stack files (`compose.yml`, `.env`, `files/`) with a baseline
  recorded when its deployment completed, so a hand-edited compose body, a changed `.env` or an extra file under
  `files/` is reported as a `files` drift kind. Report-only: `cs redeploy <app>` restores the managed files.
- A deployment from before this release reads "unchecked" (not drifted) in `cs doctor` until its next redeploy,
  update or secret rotation records a baseline. Nothing is backfilled or repaired.

## 1.8.1

- Stalwart (generation 1) moves to 1.2.3. A fresh install gets 1.2.3 with Exchange (ActiveSync) switched on; an
  existing 1.1.1 host updates to 1.2.3 by an ordinary `cs update stalwart` with Exchange **off**. Do not apply a
  1.2.x update to Stalwart on the predecessor (cognitivesystems) older than 1.7.3: those versions have no stop-gap block, so the checker offers
  every 1.x release and applying one early runs 1.2.x without this step (the next configure of Stalwart then migrates it).
- The update adds the permissions Stalwart 1.2 needs to its **default** roles: mail rules, junk-mail lists and calendar
  settings for users, groups and administrators; Exchange settings for administrators; and the passkey permissions
  Stalwart 1.1 needed, which the predecessor had never added. Without them a user's mail rules, junk lists and calendar settings
  fail on 1.2 (mail delivery keeps working). It runs once, automatically, inside the update job right after the
  health check (a new generic `post_update` step that only Stalwart uses; every other app is unaffected), through
  upstream's documented one-shot start of the image: Stalwart restarts briefly twice (the update, then this step).
  Custom roles and anything else in the store are left alone. It is idempotent and visible as the activity row
  `hook.stalwart.role_migration`. Hosts already running 1.2.x get it at the next configure of Stalwart after the update (the link sync when
  SnappyMail is linked, or `cs redeploy stalwart`).
- If that step fails the update is **not** rolled back: the predecessor logs a warning and an `update.post_update_failed` entry and
  a later `post_update`, or the link sync when SnappyMail is linked, retries it; otherwise run
  `cs redeploy stalwart`. A role-step failure never fails a 0.15 upgrade: it is a warning in the job log
  and a `hook.stalwart.role_migration_failed` entry with the message, and the marker stays unset (a reconcile then waits an hour, doubling to a day, before it tries again; `cs redeploy stalwart` tries at once; `cs doctor` shows it). The message names the manual fix: in Stalwart's
  admin UI, add `sysMailRule*`, `sysBlockedSender*`, `sysSafeSender*` and `sysCalendarSettings*` to the User, Group
  and Administrator roles, and `sysExchangeGet` and `sysExchangeUpdate` to Administrator.
- The 0.15 to 1.x upgrade (`cs app upgrade stalwart`) does not run this step during the cutover (it must not fail it):
  the upgrade job retries it once after verify (one more brief restart); with SnappyMail linked the link sync also
  retries it; otherwise run `cs redeploy stalwart`. A failure there is a warning, never a rollback.
- Upstream also asks 1.2 hosts to use WebUI 2.1.1. The predecessor pins no Stalwart web-admin resource, so Stalwart's own resource
  setting decides which WebUI it serves; check the admin UI's version after the update. Two upstream manual steps the predecessor
  does not perform: re-running the spam-filter rule update (1.2.2) and re-entering relay-route credentials (1.2.2)
  if you configured relay routes yourself. The predecessor sets neither.
- Rollback: an update snapshots Stalwart's data and a failed health check restores it. A later manual
  `cs update stalwart --rollback` restores that same pre-update snapshot, so **mail received since the update is
  lost**; take a VM snapshot first.
- The mail DNS records gain `_autodiscover._tcp` (`0 1 443 mail.<domain>`) on generation 1.
- Apps can now ship a `post_update` hook that runs after a successful update (never after a rollback).

## 1.7.1

- The update moves every app onto its stack's Docker network once, stack by stack; each app restarts briefly, so it
  takes longer than a patch. `cs doctor` (`net.segmentation`) names anything left on the shared network or marked
  failed, and `net.stack_networks` fails on a wrong network once the phase is done.
- During the migration each moved app is bridged to the shared network live only, never in its stack file, and the
  finish disconnects it: the file always describes the final layout, so nothing is left pending a redeploy or
  drifted.
- It needs Docker Engine 28 or newer and Compose 2.33 or newer; on an older host the migration preflight refuses and
  the host stays on the shared network (`cs doctor` says why).
- In `network.v6_mode = routed` the upgrade migration is refused (the predecessor invents no per-network prefix): switch to `ula`
  or `nat66`, then run `cs net segment`. A fresh install in `routed` still segments, IPv4-only.
- One network per stack, named `cs-<stack>`; a consumer joins a provider's network only while an active link exists,
  applied live, so adding or removing a link never leaves the app pending a redeploy. A browser or remote desktop can
  no longer reach Vaultwarden's or Stalwart's internal ports, while a linked consumer still resolves its provider by
  name.
- Addresses are dynamic by default: Docker DNS plus the predecessor's aliases carry reach, so nothing depends on an address. An
  operator-set static address still renders and is checked against its network's pool.
- A host upgraded from 1.6.1 keeps its IPv4-only `cs-observe`; a fresh host gets a dual-stack one.
- The VPN tunnel joins the core network, each member's stack network, its members' providers' networks and each
  member's sidecar network, and a per-network port filter opens only the members' ports there. `vpn.trust_zone` still
  warns while your VPN members span stacks.
- Timed access for a browser or admin tool: `cs net grant <tool> <app> --for 1h` (1 minute to 24 hours, one hour by
  default), `cs net grants` to list and `cs net revoke` to remove. The join is removed at expiry or revoke, never
  triggers a redeploy, and the panel's Network page offers the same under "Temporary access".
- `cs self-update --rollback` to 1.6.1 is supported and fail-closed: the snapshots are re-upped (Traefik and the
  tunnel included), `cs-observe` is recreated IPv4-only, the stack networks are removed, then the 1.6.1 database is
  restored. The new reconcile and grant-expiry jobs, and a login-policy sweep that moved no app, do not block it.
- Immich and Profilarr prove their own login where the predecessor holds no stored password or the app keeps a v1
  database, so they are no longer left behind the predecessor's sign-in. Maintainerr links Tautulli explicitly, and qBittorrent
  keeps its trusted reverse-proxy list through the move.
- This is a minor release and inside the automatic self-updater's set: with `updates.self_update_auto` on it applies
  inside the update window. Because every app restarts once, run `cs self-update` yourself during a quiet period.
  `cs self-update --check` prints `automatic update: on` or `off`.

## 1.6.1

- After updating, redeploy the apps `cs doctor` lists under `apps.pending_redeploy` ("not redeployed since their
  definition changed"): `cs redeploy <app>`, or Redeploy in the app's Actions tab. An update never redeploys an
  app itself, so what it adds to an app (the metrics exporters of Sonarr, Radarr, Prowlarr and qBittorrent) only
  exists after that redeploy. Until then the app's metrics link waits on its card with that step, and
  `net.link_networks` warns instead of failing. An app with an old-format API key then shows a "rotate api-key"
  step.
- App stacks: the Store, Installed apps, Dashboard ("By stack"), setup wizard and command palette group apps by
  stack, and "Install stack" installs a stack's core apps as one plan (a second plan is refused while one runs).
- The Observe stack: Prometheus, Grafana (with an overview dashboard), Loki, Alloy, ntfy and, if you want it,
  Uptime Kuma, wired together by links, on a private `cs-observe` network. Alloy and Homepage read Docker through a
  read-only proxy, never the socket.
- New apps: Lidarr, SABnzbd, Cleanuparr, Jellyfin, Audiobookshelf, Immich (about 2 GB of RAM or more) and Homepage.
- Apps with their own login now use it by default; the predecessor creates the first admin (Credentials).
- API keys the predecessor generates are 32 letters and digits. An older key a metrics exporter refuses becomes a "rotate
  api-key" step on the metrics link, never a silent change. A broken exporter no longer marks its app unhealthy.
- A taken LAN web port moves to the next free one on a first install (SABnzbd 8081 beside qBittorrent 8080).
- Better-ccflare no longer fails a first install: its health checks (the predecessor's and the image's own) read a page that
  answers 503 until an account exists.
- An image lookup tries every registry address (IPv4 first, then alternating), so a host
  whose IPv6 goes nowhere no longer fails an install with "registry unreachable".
- Paperless no longer fails its first install on a host with a domain (its health check was refused), and its
  admin password check gives a real answer.
- A fresh Stalwart install no longer crash-loops on first boot: its store now belongs to the image's
  own user.

## 1.5.6

- The manager closes a finished thread's database connection. A long-running host used to run out of file
  descriptors and answer 502.

## 1.5.5

- Maintenance release; nothing changes for operators.

## 1.5.4

- Release notes kept over a failed re-read are now marked: the panel shows when they were read and why the
  newer read from GitHub failed, and `cs updates notes` prints the same warning.

## 1.5.3

- Release notes read from GitHub: "Check for newer notes" (`cs updates notes --refresh`) asks GitHub at
  most once a minute, so repeated clicks cannot use up GitHub's hourly limit.
- A failed re-read (rate limit, outage) keeps showing the last notes read instead of "unavailable" for
  six hours.
- An app whose definition cannot be loaded now answers "no notes" instead of a server error.

## 1.5.2

- An app's own release notes in the panel: "Read release notes" in an update offer (Updates page and an
  app's Actions tab) shows the notes of the newest five releases the move crosses, read from the app's
  GitHub releases. Only on request, never by the scheduled check; kept for six hours. Also
  `cs updates notes <app>`. 33 apps name a notes source.
- A `Breaking:` or `Migration required:` line in any release the move crosses becomes the red warning,
  even when that release is not among the five shown.
- Version moves are coloured: patch plain, minor blue, major amber. Red is kept for a move that carries a
  breaking change or a required migration, so a routine major never looks broken. Same on the app updates
  and on System, Self-update.
- New guide: `docs/capabilities.md` (what the predecessor automates, and the map of which app is linked to which).

## 1.5.1

- The panel is redesigned: a flatter Glacier (no blur, glow or mesh), the accent kept for the primary
  action, the active navigation item, the focus ring and data figures, and four semantic alert tones
  instead of one green banner.
- An unexpected render error now shows a page with a copyable error id instead of a blank screen.
- ⌘K / Ctrl-K opens a command palette that jumps to any page or installed app (it navigates only).
- The store filters by group with a result count and Clear filters; the DNS page is five tabs (Plan,
  Review, Manual, Import, Backups) with the pending count on Review and drafts that survive a switch.
- System, Stats gains a history: the manager samples the host and containers every minute (7 days of
  host history, 24 hours per container) and charts CPU and memory over 1 h / 6 h / 24 h / 7 d, plus one
  app's figures for the day. `GET /api/system/stats/history` serves the same data.
- The login lockout now survives a restart (counters are stored in SQLite). Locked out after a run of wrong passwords? `cs setup --reset-admin` clears the counters; requests from this host are never counted against the shared lockout.
- A wheel built without Node serves an informative page instead of a dead placeholder.

## 1.4.0

- Stackhull can update itself automatically (off by default): Settings, Updates,
  "Update Stackhull automatically" (`updates.self_update_auto`). Only patch and minor releases at
  least 24 hours old are taken, inside the update window with at least 10 minutes left, and never while a
  job, a migration, an app switch or an app generation upgrade is in progress. A major release is always
  manual.
- A manual update installs exactly the version the panel or `cs self-update --check` showed.
- Roll back the last update: `cs self-update --rollback --confirm` (or the panel). If the update changed
  the database, the pre-update copy is restored and changes made since the update are lost; the live
  database is backed up first. A rollback is refused after an app install or removal, an app switch, an
  app generation upgrade or a v1 migration.
- These notes ship inside the package and are shown once after an update. You get one notification per
  new Stackhull release.

## 1.3.1

- Universal app generation upgrade (`cs app upgrade <app>`), manual and one-way, with a 7-day rollback
  window.
- Switch apps within a group (`cs switch <from> <to>`), with a 7-day parked window and an exact rollback.
- Stalwart 1.1.1 for fresh installs and the one-way upgrade from 0.15.5.
- AdGuard LAN rewrites are off by default and LAN-only.

## 1.2.0

- DNS management for a Cloudflare zone (off by default; modes off, review and auto).
- Version offers per app with exact pinned versions, and a port forward proof.
