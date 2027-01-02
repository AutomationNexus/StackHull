# StackHull release notes

The panel and `hull self-update` show the sections between the version you updated from and the one you
run. One `## X.Y.Z` heading per release, newest first. The full notes are in the project changelog
(`CHANGELOG.md`).

## 2.12.7

- Changed: with `ONLY_ORIGINAL_OR_PREFERRED` on, Mycelium now takes a title in its original language first, then one that also has a language you prefer, and a dub without the original only when nothing else can be had. The original language is enough, also next to other languages. Update Mycelium with `hull update mycelium`.

## 2.12.6

- New: Mycelium can take only titles in their original language or in a language you prefer. The setting `ONLY_ORIGINAL_OR_PREFERRED` ("Languages") is off by default. When it is on, a release in any other language is not taken, and a title already added in a wrong language is removed, blocked and searched for again. Update Mycelium with `hull update mycelium`.
- Fixed: Mycelium counted a telecine copy as a cinema recording, could take a blocked release for a new episode, and kept an old audio track list after another release replaced a file.

## 2.12.5

- Fixed: Mycelium's daily clean-up removed episodes above 99 of long seasons, and Plex then showed them as unavailable. It now keeps them. Update Mycelium with `hull update mycelium`. Episodes that are already gone come back when you request the season again.
- Fixed: Heimdall 2.8.10 and newer loaded its pages without styles behind StackHull, and signing in could fail. An installed Heimdall gets the fix with `hull redeploy heimdall`, or with its next update that brings a new image.

## 2.12.4

- Fixed: a series you requested that had no release yet could be added by Mycelium as a film, and Plex then showed it as `tt1234567`. It now waits as a series, with the seasons you requested, and gets its real name. Update Mycelium once after this update (`hull update mycelium`). Films that were made of a series before stay until you remove them in Mycelium.

## 2.12.3

- Fixed: in Mycelium some season packs played the same wrong episode for every episode, because it did not recognise names such as `S03E01_Title` or `3x01` and took the largest file of the pack. It now finds these episodes, refuses one it can't find instead of playing another, and corrects earlier wrong picks by itself after its next start (`hull update mycelium`). A release whose episodes all share one file loses that pick at its next start. An episode that its release names only in a way Mycelium doesn't know, such as `Season 3/01 - Title`, no longer plays; a local file or a new search for that title is the way round it.
- Fixed: Maintainerr could show its Plex link as a conflict after it started before Plex and looked the server up again. A sync now puts StackHull's address, port and SSL setting back when the stored Plex token is still the one StackHull wrote. A slot with another token, or one StackHull never linked, stays a conflict and is left alone.

## 2.12.2

- Fixed: a streamed film or episode from Mycelium could look damaged or have no sound in Plex although the file was fine, because Mycelium's share sometimes answered a read with too little. Update Mycelium once after this update (`hull update mycelium`); a redeploy keeps the running version.
- Fixed: scans by Plex asked TorBox for the size of every Mycelium file again and again, until TorBox refused connections for hours. Mycelium now remembers sizes for 7 days. The same Mycelium update brings this.
- Changed: SnappyMail 3.3.3 with the security fixes of 3.3.1, for new installs and as an update for installed ones. If you sign in with a plus address (user+tag@example.com), your settings and contacts look empty after the update, because SnappyMail now keeps them in a folder with a new name. The old files stay where they are.
- Changed: StackHull now also offers Mycelium's own newer releases with three numbers, such as 0.6.4.

## 2.12.1

- Fixed: a streamed title from Mycelium could stay unreadable, for 30 minutes or for good, after TorBox had refused one question about it. The next try now asks again, and wrong sizes that were kept earlier are ignored.
- Fixed: Mycelium's share filled its memory after about 30 opened files and restarted, which could interrupt someone watching. It now keeps data for at most 16 files. Update Mycelium once after this update (`hull update mycelium`) to get both corrections; a redeploy keeps the running version. If it shows as pending since 2.12.0, redeploy it instead.

## 2.12.0

- Changed: "Prepare titles from a collection" now takes two Maintainerr collections, one with films and one with series, each name on its own line. The daily number and the limit of 30 an hour count for both together. Before you go back to 2.11.0 or older, take one of the two names out.
- Fixed: Plex could not direct play titles from Mycelium, because their files had no valid date. Redeploy Mycelium once after this update (`hull redeploy mycelium`). Plex then sees every streamed file as changed once and may analyse them again, and TorBox can refuse connections for a while. With many titles, first pause intro and credits detection in Plex and scan folder by folder: docs/storage.md, "Before you redeploy for the new file date".
- Fixed: a title that StackHull was already preparing was given up for 90 days when Maintainerr could not check its rules once. It now goes on while it is in the collection.

## 2.11.0

- New: StackHull can prepare titles for the tag `virtual-ready`, off by default. Name one Maintainerr collection under "Prepare titles from a collection"; StackHull then has Mycelium add a streamed copy of its largest titles, 5 a day unless you change it, and opens each copy once.
- Changed: the tag `virtual-ready` also accepts a streamed copy in the title's original language when every soundtrack of the local file is in that language.
- Fixed: Clyde accepted requests but added nothing, because it had no source for title data. The install now also asks for a TVDB and a TMDB API key. For a Clyde that is already installed, add the TVDB key in Clyde's settings.

## 2.10.0

- New: Mycelium has the setting "Start new series with the newest season", off by default. It works together with "Add titles from MDBList every day": a new series from your lists then starts with its newest season instead of season 1.
- New: the library report under Health, also as `hull storage report`. It shows where your local files and the streamed copies in Mycelium differ, for films and seasons. It runs only when you start it and changes nothing.
- Changed: the tag `virtual-ready` now needs a streamed copy of at least 1080p with a soundtrack in the language of Mycelium's setting "Audio language". Titles that do not meet this lose the tag at the first run after the update.
- Fixed: Clyde could not be installed, because StackHull waited for its login page at a wrong address.
- Fixed: a new Clyde install took releases up to 2160p. It now starts with at most 1080p, no HDR and no cinema recordings. An installed Clyde keeps its settings and shows as pending until you redeploy it. Read "Clyde" in docs/apps.md for what to check.

## 2.9.1

- Fixed: Mycelium could leave a crash file of about 1.5 GB in its container when its network share reached its memory limit. Redeploy Mycelium once after this update (`hull redeploy mycelium`); that also removes the files already there.

## 2.9.0

- New: Mycelium has the setting "Add titles from MDBList every day", off by default. StackHull then starts Mycelium's list sync once a day, which adds up to 10 new titles. Enter your MDBList key and choose your lists in Mycelium first.
- New: the storage setting "Tag titles that can be streamed", off by default. It puts the tag `virtual-ready` on films in Radarr and series in Sonarr while Mycelium has a good copy of all their local files. StackHull deletes nothing itself. Read docs/storage.md before you let a Maintainerr rule delete by the tag.
- Fixed: titles from Mycelium could become unavailable in Plex after many had been opened, until Mycelium was restarted. Redeploy Mycelium once after this update (`hull redeploy mycelium`); it shows as pending until then.

## 2.8.0

- New: the app Mycelium plays films and series from a TorBox account in Plex. It is an alternative to Clyde that needs no special rights and has its own page to look titles up. It needs the storage setting "Virtual media folder", a TorBox key and a TMDB key. Read "Mycelium" in docs/apps.md first.
- New: StackHull connects Mycelium's network share to the virtual media folder by itself, read-only, and reconnects it when it is lost.
- New: Mycelium has the setting "Audio language", English by default. It applies to titles added from then on.
- New: Seerr sends approved requests to Mycelium too, next to Sonarr and Radarr. A webhook that already sends elsewhere, or to Clyde, stays as it is.
- New: "Local files first" also works with Mycelium. With Clyde and Mycelium both installed it follows one of them.
- New: qui has the option `data_access`, off by default. It gives qui a read-only view of the data folder, so its automations can use the hardlink condition.
- Changed: if you had turned Local filesystem access on by hand for the qBittorrent that StackHull manages in qui, it goes off with this update. Turn on `data_access` to get it back.

## 2.7.0

- New: the app Clyde plays films and series from a TorBox account in Plex, without filling your disks. It needs the new storage setting "Virtual media folder" and more rights than other apps. Read "Virtual media" in docs/storage.md and "Clyde" in docs/apps.md first.
- New: the storage setting "Local files first". Plex then sees a streamed title only while you have no local file of it. It is off by default; `hull storage library --preview` shows what it would do.
- New: the app qui, a web interface for qBittorrent. StackHull connects it and turns on none of its automations.
- New: Seerr sends approved requests to Clyde too, next to Sonarr and Radarr. Seerr has one webhook: one you entered yourself stays and shows as a conflict.
- New: Maintainerr is linked to Seerr by StackHull. A different Seerr that you entered there stays and shows as a conflict.
- New: Plex has the option `data_read_only`, off by default. While Plex reads the virtual media folder, StackHull keeps its automatic trash emptying and media deletion off.
- New: the doctor tells how full the data folder is, from 70 % on, and warns when the mount of a streaming app is away. Neither blocks anything.
- Nothing changes for Plex and your storage until you set the virtual media folder.

## 2.6.1

- New: BetterDesk has the setting "Calls from devices that share an address", off as before. With 3.6.80 a call can also be refused after the UDP port of a device has changed. The update warns about it and says when to turn the setting on.
- Changed: Bazarr 1.6.3, code-server 4.151.0, Paperless 3.6.3, Cleanuparr 2.11.5, BetterDesk 3.6.80 and Traefik v3.7.23 in front of Loki, most of them with security fixes. New installs get them at once, installed apps get an update offer. Start the one for BetterDesk by hand and read its warnings first.
- Changed: apps taken over from 1.x show the version that really runs. An offer that looked like a patch can now be a major update that asks for your confirmation. No container is recreated for it.
- Changed: the schedule and `hull update --all` no longer take updates of containers without version offers. Start those yourself.
- Fixed: an update that crosses several warnings of an app shows all of them.
- Fixed: Tautulli and Bazarr behind the built-in proxy see the visitor's own address, so wrong passwords from a stranger no longer lock everybody out. Installed ones get it with their next update.
- Fixed: a login to SnappyMail on a new install no longer ends in an error.
- Fixed: an update check that breaks on one app still checks the others.

## 2.6.0

- New: app packs can mark their extra settings as secret. A plain value from before stays stored as plain text until you enter it again; the doctor lists it (`apps.plain_secrets`).
- New: `hull backup finish-restore` finishes or takes back a restore of StackHull itself that was cut off.
- Changed: a copied or restored install on another machine changes no DNS record by itself until you press "Release the hold" under Settings, DNS, or run `hull dns release`. Stop the old install first. Replacing the only network card, the machine id or the system causes the same hold.
- Changed: when your public IPv4 changes, the A records of the panel, the apps and the mail host move by themselves only once the ports have answered at the new address. Until then the change waits for your review.
- Changed: `hull dns restore` says how many records it will create, change and delete, and asks. Scripts have to add `--yes`.
- Fixed: a restore of an app that is cut off no longer leaves the app without its config folder. "Needs attention" says what to do.
- Fixed: an update of StackHull that is cut off is finished or marked as interrupted instead of staying "running". The update from 2.5.0 is still run by the old helper: if it is cut off and the panel stays away, run `systemctl start stackhull`.
- Fixed: when an update of StackHull fails and is taken back, the database goes back before the program.

## 2.5.0

- New: a message when your backups are out of date or never complete (`backup_stale`). Tick it in Settings, Notifications for channels you already have.
- New: an app that runs outside its VPN is stopped and reported (`vpn_outside`), and a message after a boot names the apps that wait for their tunnel (`vpn_boot_down`). Tick both in Settings, Notifications for channels you already have.
- New: installing a removed app again brings back the version that ran last if it is newer than the catalog's version, and the dialog says which version comes.
- New: the panel asks before it removes a certificate, replaces a secret or turns off two-factor authentication.
- New: "Needs attention" names an app whose password rotation was interrupted.
- Changed: a rollback keeps the folder it replaces, beside the app's folder, until the next successful update. A snapshot older than 24 hours needs the typed phrase `roll back <app>`.
- Changed: after an update that was cut off, the app must be rolled back first. Until then a redeploy, an update, an app switch and the mail server upgrade are refused.
- Changed: with automatic DNS a certificate waits for its DNS record instead of failing.
- Changed: messages that cannot be delivered are tried again for about two and a half hours.
- Changed: running `install.sh` again repairs the installed version instead of upgrading it, and slows the manager down when it uses half of the host's memory.
- Changed: Portainer stops briefly for every backup and before an update.
- Fixed: a backup holds what an app writes while it closes, and it is marked partial when files are missing.
- Fixed: `--json` output is always valid JSON, also when secrets are hidden.
- Fixed: a short outage of Docker during an update no longer leaves the update half done.
- Fixed: a log-out that fails says so instead of showing the sign-in page.

## 2.4.2

- Fixed: the keyboard focus stays on the page after a dialog closes, also when the button that opened it is disabled or gone.
- Fixed: on the Storage page, a category or library name you typed but did not add joins the list when you leave the field, instead of being lost.
- Fixed: confirming folders in the v1 import keeps the folder settings saved earlier for other folders and apps.

## 2.4.1

- Fixed: Stalwart (1.x) is no longer restarted at every start of the manager and in every link run, which interrupted mail for a few seconds each time.

## 2.4.0

- New: the panel has a new look, with a floating top bar and a short menu instead of the sidebar. On a phone the menu opens from a button. All addresses stay the same.
- New: nine colour palettes in the account menu, each dark and light, and a Calm motion switch. The choice is kept per browser.
- New: a Settings page lists every settings page by topic and searches single settings. Ordinary edits on a page share one save bar.
- New: the panel can undo a route takeover, forget the credentials of a removed app, switch Exchange for Stalwart, repair the edge, rewrite DNS owner notes, install a specific StackHull version and check the VPN with your own test address. Before, that needed the command line.
- Changed: "Domain & certs" is now three pages: Domain, Certificates and Remote access. "Self-update" is now "StackHull updates", "Auth" is "Sign-in & security", and Log out is in the account menu.
- Changed: the gateways of the core network are fixed once the network exists, and `network.probe_target` is checked when it is saved.
- Fixed: a stopped app that you restart now comes back after a server restart.
- Fixed: applying a v1 migration from the panel accepts the phrase it shows, `migrate stackhull`. The old phrase no longer works.
- Fixed: switching away from an app that took over an external route ends the undo of that takeover, so the old route can no longer come back on its own.

## 2.3.0

- New: Stalwart 1.3.2. `hull update stalwart` now offers 1.3.x; upstream withdrew 1.2.0 to 1.3.1. The update adds the new permissions to Stalwart's default roles with one brief extra restart and keeps the Exchange setting.
- Note: from Stalwart 1.3.0 on, a mail user can publish booking pages and polls that anyone on the internet can open on the mail host. To prevent it, take the `sysBooking*` and `sysPoll*` permissions out of the User and Group roles after the update.
- New: an app's Settings tab has a Folders panel: the host folders the app uses, where each one appears in its containers, and where they can be changed. The storage guide says how to move them.
- Fixed: the install dialog shows the folders the app will really use, not always the shared data root.
- Fixed: SABnzbd and CrossSeed get their folders in their own data source when they have one, and `hull doctor` checks CrossSeed there.

## 2.2.0

- New: every notification StackHull sends now leads with a plain-language sentence built from the event's own fields (with a generic fallback when a field is missing), and lists below it only the fields the sentence does not already name. Internal bookkeeping counters (`state`, `episode`, `break_id`) are no longer shown.
- New: the update applied notification names the version move — title `Update applied: <app> v4.0.14 -> v4.0.15`, first line "<app> (main) was updated from v4.0.14 to v4.0.15." — next to the old and new image digests and the job id. A digest-only update says "a new image build." and carries no version move.
- New: an app whose manifest sets `update.release_notes` gets its release-notes link in the update applied and update available messages (and the Updates API), filled from `{tag}` / `{version}`; the link is kept whole up to 200 characters and must be a plain `https://` URL.
- Changed: `vpn_self_heal` and `vpn_self_heal_gave_up` list the stuck apps comma-separated, and `update_failed` names the error class in its first line.

## 2.1.1

- Changed: release tooling only — StackHull is now released from the `dev` branch through `main`, and the promote workflow runs on GitHub-hosted runners. There are no user-facing changes since 2.1.0.

## 2.1.0

- New: built-in remote access for a site reached through another site's edge: `hull edge remote-access enable|disable|status` (or Settings → Remote access) makes StackHull listen on a LAN address (default 9444) for the edge addresses you allow. It replaces a hand-made panel proxy.
- Fixed: a panel behind another site's edge keeps its session — the edge strips only its own domain-wide sign-in cookie. The edge site must run 2.1.0 too.
- Changed: allowed edges are trusted only on the remote-access listener; addresses must be private unless `--allow-public` is given; `hull doctor` warns about a public address, a listener that is not bound, and a still-running hand-made proxy.

## 2.0.4

- New: `hull edge panel-proxy` and `hull edge panel-host` (list, add, rm) and matching lists under Settings → Domain edit the panel's trusted reverse-proxy addresses and extra host names. `hull doctor` warns when panel requests from a proxy were refused and names the command that trusts it.
- Fixed: `hull credentials forget` can no longer delete the inputs of an install that was just requested, and is refused while a queued or running job may still use the app's secrets or while a pending 1.x migration lists the app (`--ignore-pending-migration` skips that one check).
- Changed: changing the panel proxy or panel host list from a browser needs a recent sign-in; the CLI is unaffected.

## 2.0.3

- New: `hull credentials forget <app>` deletes the stored secrets of a removed app (`hull remove` keeps them). It lists the names first, never shows a value, and is refused while the app is installed or still in use; StackHull's own secrets are never touched.

## 2.0.2

- Fixed: node agent install steps now enable Alloy at boot; before, an agent did not come back after its host rebooted. On a host already installed, run `systemctl enable alloy`.
- Fixed: Loki's operational endpoints (flush, shutdown, log deletion, compactor, ruler and status pages) no longer route through its public domain; its query API, `/ready` and `/metrics` route as before.
- Fixed: push tokens are masked in logs, job logs, API errors and command output; removing the retired `pve-exporter` now also clears its stuck link and scrape file.
- New: `hull observe legacy list|purge` deletes the 1.x observe and federation credentials an upgrade kept for rollback, once the upgrade is verified.

## 2.0.1

- Fixed: the hub's ingest refused Grafana Alloy's log pushes (sent snappy-compressed) with 415, so agents' logs were dropped while their metrics arrived. Upgrade the hub to receive logs; agents need no change.
- Fixed: the "Guest stopped that starts at boot" alert failed with a duplicate-series error when two Proxmox nodes had a guest with the same VM id. It now matches guests per agent.
- Fixed: Links' Take over now replaces a conflicting slot in Maintainerr, Bazarr, Jackett and Tautulli instead of failing with the same conflict.

## 2.0.0

- Breaking: observe is push-based. Grafana Alloy agents on each Proxmox host and each StackHull site send metrics and logs over HTTPS to an ingest host on the hub, each with its own token minted on the hub (`hull observe agent`, Settings → Observe). Pull federation, `observe.targets`, `hull observe target` and the `pve-exporter` app are removed.
- Upgrade the hub first. Existing Proxmox targets and federation sites become agents "waiting for first push"; mint a token for each and install the pushing side. They start alerting after their first push. Remove the old container with `hull remove pve-exporter`. Read the upgrade notes in the changelog before upgrading; rolling back needs a backup or snapshot.
- New: retention settings (hub default 90 days of metrics, 30 of logs), StackHull-managed logins for Prometheus and Loki, severity-routed Grafana alerts (critical to ntfy and email, warning to email every 12 hours), new rules for silent agents, failed probes, certificate expiry, backups, ZFS and SMART, and six dashboards.
- Changed: StackHull now owns Grafana's notification policy and the ntfy topic changes; target down fires after 5 minutes as critical.

## 1.10.1

- Security: observe target addresses that are link-local, multicast, broadcast, in `0.0.0.0/8` or written as an unusual IPv4 number are refused; the target check connects only to an address it vetted, keeps TLS checks on the target's name, and storing, removing or sending a target's credential from the panel needs a recent password confirmation.
- Fixed: a target saved by 1.10.0 that these rules refuse is left out with a warning instead of stopping the settings from loading; added again, it starts without the old credential.
- Changed: one check per target at a time (a second one gets 409), and a node target that sends its credential over plain `http` is flagged in the CLI, API and panel.

## 1.10.0

- New: a hub can watch Proxmox nodes (every VM and container on them, through the new pve-exporter app) and any host running node_exporter, set up with `hull observe target add` or Settings → Observe; with Grafana dashboards and alert rules for down hosts, full disks or storage, memory pressure, failed systemd units and stopped guests.
- Changed: updates and secret rotations create an app's declared link networks before rendering it.

## 1.9.2

- Added: the browser tab title starts with the host's name (the site name, else the machine hostname), also on the sign-in page.
- Fixed: a secret delete cut off by a crash is finished at startup (the file comes back, or the leftover copy is removed), and `hull doctor` reports such a leftover.

## 1.9.1

- Fixed: an install refused because the edge cannot come up deletes only the one-shot inputs its own request stored, so a value another request stored under the same name since is kept, even when both were stored in the same instant or by another StackHull process.
- Fixed: a failed edge (Traefik) bring-up error is shown in the install refusal with secret values and credential shapes masked, on one line and clipped to 240 characters.
- Changed: current minimum versions for the main Python dependencies (FastAPI, Uvicorn, Pydantic, PyYAML, argon2-cffi, cryptography) and a refreshed host dependency lock.

## 1.9.0

- New: an app served through the edge (Traefik) brings the edge up first when it is absent or stopped, and an install stops before touching the app when the edge cannot come up; the install preview and dialogs show the edge state with "Repair edge" and "Install on LAN instead".
- New: `hull edge status` / `hull edge repair` (and `GET /api/edge/status`, `POST /api/edge/repair`), and doctor check `edge.running`.
- New: external routes import and export - drag-drop or paste a StackHull routes file or a Traefik dynamic YAML in Settings > External routes, or `hull routes import FILE` / `hull routes export [FILE]`; a preview comes first and applying needs a recent re-auth. Imported routes default to SSO.
- Fixed: a refused install no longer leaves its one-shot inputs behind; an install that starts while Traefik is restarting waits for it instead of being refused; `POST /api/edge/repair` answers 503 when the job cannot be queued.

## 1.8.0

- New: a site's panel can be served through another site's edge - `edge.panel_hosts` lists the public hostnames the bridge listener accepts and `edge.panel_proxies` the IPv4 addresses of the reverse proxies whose forwarded headers the panel believes (loopback, unspecified, multicast and reserved addresses refused; removing an entry revokes trust at once). Both empty by default.
- New: notification emails from a site with `edge.panel_hosts` set and no `edge.domain` now include `https://<first panel host>/` as the panel link; a site with its own edge domain keeps its own URL.

## 1.7.2

- Changed: doctor informational checks have their own `info` status - counted separately in the summary and never shown with a "Fix it" link; `storage.fs_type` notes (network share, tmpfs, untested kind) are `info`, an unreadable `/proc/mounts` stays a warning.
- Fixed: the ownership scan, dry-run preview and ownership fix skip config subpaths owned by a sidecar running as its own image user (`runs_as: image`), such as Immich's Postgres `postgres/`, which the image entrypoint chowns itself; the v1 migration ownership passes use the same excludes.

## 1.7.1

- Fixed: qBittorrent credential handling reads and writes both config layouts - the sectioned `[WebUI]` layout qBittorrent 5.3+ saves and the legacy `WebUI\*` keys under `[Preferences]` - across verify, rotation, migration adopt, preseed and the v1 migration probes; a write to a sectioned config drops stale legacy copies of the keys it sets.

## 1.7.0

- New: one certificate per host - the panel, each domain-exposed app, each external route and the Traefik dashboard get their own certificate, issued, renewed and edge-checked on their own; reissuing one app's certificate touches nothing else.
- New: the DNS reconciler publishes an explicit A/AAAA record per host; the zone-wide `*.<domain>` wildcard record is removed once the legacy shared certificate is retired, while the nested `*.<adguard>.<domain>` record for AdGuard DoT/DoQ clients stays.
- New: a host moving to a new public IPv4 or a new IPv6 prefix updates all its DNS records in one automatic run, no longer held by the DNS write cap or the family review.
- Changed: on the first start the host certificates are created and queued; the old shared `default` certificate stays as fallback until every host certificate serves, then it is retired. `hull cert issue` with no `--name` queues the host certificates that still need one.
- Fixed: setting the domain again after clearing it, or changing it twice before the first host certificates issue, queues the new certificates immediately.

## 1.6.0

- New: `hull federation` commands to inspect or set the role and site, mint and store spoke tokens, manage the hub's sites and run a log pull - tokens are read from stdin or with echo off, never from the command line.
- New: `hull setup --role standalone|hub|spoke --site-id <slug>` sets the federation identity during headless setup.
- New: setup wizard Role step - pick Standalone, Hub or Spoke; add a first site on the hub, or mint and copy a token on a spoke.
- New: notification titles are prefixed with the site name or id (`[Name]`) so mail from several installs is easy to tell apart.
- New: Settings, Federation shows a Get started checklist, and Fleet empty states link to it.
- Changed: doctor federation checks name the next command to run.

## 1.5.0

- New: Settings, Federation - set the host role (off, hub or spoke), the hub's site roster and each site's bearer token; a spoke serves its metrics and recent logs to that token only while federation is on.
- New: the hub scrapes each listed site's metrics into its own Prometheus with a site label and pulls each site's recent logs into its own Loki every five minutes.
- New: the Fleet page shows each site's reachability, app count, unhealthy apps and pending updates; a stale or never-seen site is shown as such, never green.
- New: doctor checks for the federation role, token, site list and log store.

## 1.4.2

- Fixed: `hull migrate-host` works on hosts whose Compose plugin reports projects through `docker compose ls`.
- Fixed: the rename preserves the sink environment file's mode and owner.
- Fixed: apps behind a custom WireGuard provider accept inbound peers - the tunnel opens each VPN-routed
  app's p2p listen ports on its own interface, derived from the app's settings; changing the listen port
  requires redeploying the member first.

## 1.4.1

- Fixed: the one-time host rename runs as a background job after the panel is up, so updating a host that
  still carries pre-rename names no longer rolls back while waiting for a slow pass to finish during startup.
  The remaining startup work and the scheduled network, edge and link jobs wait until the pass is finished.
- Fixed: the rename's edge step takes the locks a Traefik recreate needs instead of failing part-way; a host
  whose pass stopped there finishes it on the next start.

## 1.4.0

- New: Settings, Storage — an app's data mount can bind to a volume or share of its own instead of `data_root`
  (`app:<app>:<container>:<target>` with a `path`), so any bundled media app can keep its data on a dedicated disk
  or NAS share without editing its bundle. A declared source that is missing at start holds its app
  (`restart: "no"`) instead of letting it write into an empty local directory beneath the mountpoint; a
  `required_external` source is also reported by `hull doctor` (`storage.app_mountpoint`, doctor-only and it
  never blocks installing another app).
- New: Settings, Site — an optional id and name marking this host as one of several sites; leave both unset for
  a standalone install (a name needs an id).
- New: fleet metrics `hull_site_info{site,version}`, `hull_site_configured`, `hull_apps_total`,
  `hull_updates_available` (installed apps only) and `hull_apps_unhealthy`.
- Fixed: a host whose one-time rename stopped part-way after updating from 1.1.x (the new default network's
  addresses collided with the old one) now finishes it on the first start of this release: old containers and
  networks are removed before the new network is created, the failed step is retried, every app the pass left
  down is redeployed, and a second interruption still resumes onto a created network. Affected containers are
  recreated once; app data is untouched.

## 1.3.0

- New: a Settings tab for every app with the tuneables the catalog documents — log levels and rotations,
  update checks, defender limits, browser and scrape controls, attachment and session limits, and more;
  `docs/settings-catalog.md` lists every app. Defaults are today's values, so nothing changes until you edit
  one, and a change reaches the container on that app's next redeploy.
- New: qBittorrent's torrent listen port is a setting; change it and the published port moves with it on the
  next redeploy. It is never published while the app is on the shared VPN.
- New: Settings → General → time zone, defaulting to the host's own zone and rendered into every app container
  as `TZ`. Several apps show a pending redeploy because their rendered output changed; run `hull redeploy <app>`
  when convenient (app data is untouched).
- New: the generated settings catalog records, per app, which variables are settings, which StackHull owns, and
  the image tag last reviewed against the upstream reference.

## 1.2.0

- Rename: the command is `hull` now, and the old two-letter tag is gone from every name StackHull writes. On
  the first start after the update the service moves the Docker objects, stack networks, command links and
  recorded values that still carry it, in one journalled pass that resumes after a restart midway. Docker has
  no rename, so affected containers and networks are recreated. `hull migrate-host` previews the plan without
  changing anything; `hull doctor` reports what it finds afterwards.
- You will be signed out of the panel once (the session cookie follows the tag). The old `CS_STATE_DIR` and a
  custom old `state_dir` still resolve; re-set any old-prefix variables a service file set outside StackHull.
- Rolling back with `hull self-update --rollback` to a release from before the rename is refused by name —
  restore the pre-update database backup by hand instead. A failed update that rolls back onto this release
  is unaffected.
- New: every app accepts extra environment variables, from the panel (Settings → Extra environment variables)
  and from `hull app settings <app> --env NAME=VALUE` (`--secret` keeps the value out of view). Names StackHull
  sets itself are refused with the reason.
- Fixed: `hull doctor` names the stale command links it finds, `hull app settings` explains an app with no
  declared settings instead of printing nothing, and the rename never points a command link at an entry point
  the release does not ship.

## 1.1.2

- Fixed: a BetterDesk backup no longer stops the app. Its three SQLite databases are declared, so the
  backup copies them with the online backup API while the app keeps running. Nothing to redeploy.

## 1.1.1

- Fixed: the mail DNS plan reads the DKIM keys a Stalwart 1.x host publishes when a key's value spans
  several lines (the RSA key). Parentheses inside a quoted value or a comment no longer merge two
  records or cut one short, and a record still open at the end of the zone file is refused with its
  own reason. No action needed; the next DNS reconcile publishes the records the host already holds.
- Fixed: the Wizarr backup takes a hot snapshot again instead of stopping the app, now that the
  manifest declares the cache database.
- Changed: both CodeQL steps run the same version again, and the panel shell tests wait for the tab
  title.

## 1.1.0

- Upgrade: one additive migration (a new `runtime_state` table). `cs self-update` rollback restores the database
  taken before the update; a hand-made package downgrade is not safe. Several apps show a pending redeploy because
  their rendered output changed; run `cs redeploy <app>` when convenient (app data is untouched).
- CLI exit codes changed: a declined or missing confirmation exits 2 and changes nothing; `cs remove` previews and
  asks first; `cs links sync` exits 0 for intended states, 1 for a broken link, 2 when the job failed (`--strict`
  keeps the old rule). The full table is in the CLI reference.
- New doctor checks may turn yellow on an existing host: `links.status`, `db.integrity`, `apps.adguard_doh`,
  `apps.webhook_delivery`, `apps.definition_missing`, `dns.old_zone`, `edge.raw_tcp`; the DNS checks and the
  login-policy checks now run in every process.
- Backups: a restored set survives the next prune; a symlink pointing outside the config dir is skipped and
  recorded instead of breaking the restore; a failed stop fails that app's part; an app recorded as stopped is not
  started again after the copy; a damaged manager database marks the set partial and alerts.
- Restarts are survivable: a pending edge apply, queued system jobs, an interrupted exposure change, the health
  sweep's counts and an interrupted certificate swap are picked up at the next start. Needs attention lists jobs a
  restart cut off, queued jobs that wait too long and running jobs past their expected time.
- An update the manager stopped in the middle of can be rolled back from its own snapshot.
- Credentials are checked when set or rotated (`cs credentials set <app> <name> --current` waits for the app's
  verdict), once a day and after every install, redeploy and restart. Packs may ship a `rotate` hook; such packs
  set `min_manager: 1.1.0`.
- New installs: AdGuard and better-ccflare start behind the StackHull sign-in (better-ccflare until an API key
  exists); Prometheus, Loki and Alloy default to a page behind the sign-in; Seerr, Wizarr and autobrr move to their
  own login once their first account exists. Installed apps keep their stored modes.
- Security: HSTS on HTTPS responses; anonymous `GET /api/health` through the edge answers only `{"status": "ok"}`;
  forwarded client addresses are trusted only from the edge network, never a network's gateway; an unclaimed Plex
  server is stopped when the first install's claim fails.
- DNS: SRV data and the proxied flag survive an update; `cs dns old-zone` lists and exports the records a previous
  zone still holds; `cs dns restamp` re-stamps records an earlier install tagged, writing only the note.
- Links: a failed unlink keeps its row with the reason; webhook sinks record failed deliveries; adoption ends with a
  link check; entries created under either display suffix are recognised.
- Opt-in raw TCP routes on the edge (`edge.raw_tcp`, off by default); the bundled Plex declares one on 32400.
- Many app definitions are corrected (Plex, SABnzbd, trawl, Paperless with Tika 3.x, SFTPGo pinned to 2.8,
  Maintainerr, Stalwart, wg-easy, Whisparr, Byparr, BetterDesk and others). See the changelog for details.
- The panel: "Cannot reach the server" with Retry instead of a sign-out look, confirmed destructive actions, a new
  StackHull mark and icons, and "<page> - StackHull" titles. Display text says StackHull everywhere.

## 1.0.2

- `cs pack add <src> --replace` upgrades a pack in place while its apps are installed. The new tree is staged,
  checked and swapped in with its trust entry; any failure puts the old pack back. A replace is refused only when
  the new pack drops an installed app. `--restart` restarts the service so the new definitions load at once.
- `cs pack add` run without a terminal now needs `--yes` to trust a pack; before, it trusted the pack without
  asking. It refuses, exits 2 and changes nothing. The prompt on a terminal is unchanged.
- New doctor checks: `adopt.legacy_mounts` warns about containers still bound to the state dir an adopt renamed
  (redeploy them before the next restart), and `install.cli_link` with `cs doctor --fix install.cli_link` creates a
  missing `stackhull` command link without replacing an entry it did not create.
- `cs pack remove` and the panel's pack delete wait for a running install, update or redeploy on the pack's apps.
- `cs adopt --purge-old` refuses while a container still mounts the old state dir, or while Docker is unreachable;
  `cs adopt --apply` and `--resume` end by listing the `cs redeploy <app>` commands needed first.
- The API and the panel no longer offer to import a v1 install whose migration was finalized.
- `install.sh` links `stackhull` on hosts migrated from v1, unless something else already provides the command.

## 1.0.1

- Doctor: a host without IPv6 egress is a warn naming `stackhull setup --v6-mode off`, not a masquerade failure;
  `storage.transcode_capacity` reads as one plain sentence and names Plex only when it is installed.
- Updates: the registry tag listing follows up to 100 pages, so a long listing no longer cuts off the newest tags.
- Panel: a job's step list and health-gate result render, update rows show states as words, installed apps show an
  "Update available" badge, and the dashboard Updates tile counts version offers as well as digest offers.
- Store: card names wrap beside their badges; the custom stack is titled "Custom apps" and listed last.
- Release notes in the panel render a small, safe Markdown subset; raw HTML stays literal text.

## 1.0.0

- First public release under the StackHull name. App packs install a private or third-party app from a signed,
  hash-pinned pack without adding it to the bundled catalog.
- Update profiles with safe automatic updates as the onboarding default; "Apply all safe" takes only patch, minor
  and tracked releases at or below the tested ceiling, and the panel previews the exact list first.
- A weekly update digest, a global "Recent update activity" list, and a diff for digest-only image moves.
- `POST /api/jobs/{id}/retry` retries a failed, cancelled or interrupted job of a kind that re-reads live state.
- Import an existing docker-compose file into a custom app; a read-only "This machine" step in the setup wizard.
- Backups can be verified (`stackhull backup verify`) and exported as one tar for an off-site copy.
- The dashboard installs as an app (PWA); the service worker deliberately caches nothing.
- Both install dialogs list the host ports an install would clash over before it starts.
- A release above its tested ceiling (and every major) is offered but never applied automatically.
- The Python package and CLI are `stackhull`; `cs` remains as a compatibility alias.
- Private first-party apps are no longer bundled in public builds.
- Fixes: SFTPGo's untested edge image no longer moves on the schedule; a version listing the registry cuts short no
  longer hides the catalog pin; WG-Easy's v15 login check and IPv4-only tunnel; the Stalwart 0.15 to 1.2 upgrade's
  final verification; the health gate starts a container Compose created but never ran; the app list accepts apps
  from an installed pack; `stackhull self-update` returns as soon as a job fails before the swap.
