# Troubleshooting

Start with the doctor. It runs every host, network, storage and app check and prints a hint for each
problem:

```
hull doctor            # or the panel's Doctor page
hull doctor --json     # the same, machine-readable
```

Severities:

| Severity | Meaning |
|---|---|
| `fail` | Something is broken or unsupported. Setup and `install.sh` stop on a host-support fail. |
| `warn` | It works, but something needs attention. The doctor keeps reporting it. |
| `info` | Reported only. |

`hull doctor --fix` applies three fixes by itself: `ipv6.accept_ra`, `install.cli_link` and `install.unit_exec`; every other fix is yours to apply. Run
the doctor again after a fix.

## Reading the daemon log

The service writes to the journal through one handler that redacts registered secrets, including
inside a traceback, and puts the level and the logger name on every line:

```
journalctl -u stackhull -p warning   # warnings and worse
journalctl -u stackhull -f           # follow everything
```

Daemon lines look like `LEVEL logger [job=12 kind=app.install app=sonarr]: message`. The bracket group appears only
on a line written inside a job (`job`, `kind`, `app`) or an API request (`req`, 16 hex digits), and only the fields
that are set are shown. Every API response carries the same id as `X-Request-Id`, so an error seen in the panel can
be found in the journal by it (an unhandled error also logs its `error_id`). The uvicorn access line is logged
from inside the request and carries the same `[req=...]` group.

`HULL_LOG_LEVEL` changes the level: the daemon defaults to `INFO` and `hull` commands to `WARNING`, and
`DEBUG` is the most verbose. An invalid value falls back to the default of whichever is starting, with
one warning. Set it in a unit drop-in (`systemctl edit stackhull`, then
`Environment=HULL_LOG_LEVEL=DEBUG`) and restart the service, or export it before a `hull` command. Use `DEBUG`
for short troubleshooting sessions only and set it back afterwards. It never includes web-shell or WebSocket
traffic (the frame loggers stay at `INFO`).

The same journal is in the panel under **Activity > Logs** (see "Reading logs in the panel" below); use
`journalctl` on the host for anything older than the panel's tail or its 24-hour **Since** window (the log API
itself accepts a window of up to 30 days; the page's control stops at 24 hours).

A repeated identical unauthenticated-request or bad `Host` warning appears once a minute, with a
`(N similar suppressed)` count; a different value is a new warning. A log call with a bad format
string writes only a fixed line naming its logger and source location; it never writes the message or
its arguments.

### Reading logs in the panel

Open **Activity > Logs** in the panel to read these streams without SSH: Source Daemon is the journal below, Source
App is any installed app's container, and both take Tail, Since (Off up to 24 hours) and a server filter.

The log API streams a container's log (`GET /api/apps/{app_id}/logs`) and the daemon's own journal
(`GET /api/system/logs?source=daemon`). Both take `tail`, `follow`, `since` (seconds back, up to 30 days) and
`grep` (a plain, case-sensitive substring of up to 200 characters, never a regular expression). Lines are
redacted first, so `grep` matches the masked text; `tail` counts lines before `grep` filters them. The daemon
frames also carry `ts` and `priority`. The daemon log is read with `journalctl` for the daemon's unit only; the
daemon runs as root, so it can read the whole journal. If `journalctl` is missing, or the unit is later run as a
non-root user that cannot read it, the stream sends one "not available" error. On a host with a volatile journal
the stream reaches back only to the last boot. A journal field of 4096 bytes or more is exported by
`journalctl` as null, so such a daemon line shows the placeholder "[message too long for the journal JSON
export; view it with journalctl on the host]" with `truncated: true`; read the full line with `journalctl`
on the host.

## Host support

These are checked by `install.sh` and setup as well (`hull doctor --preflight` runs only these). The
full matrix is in [install.md](install.md).

| Check | Meaning | Fix |
|---|---|---|
| `os.systemd` | systemd is not the init system (fail) | Use a host or VM that boots with systemd. |
| `os.arch` | The CPU architecture is not amd64 or arm64 (fail) | Use a supported host. |
| `os.root` | Not running as root (fail) | Run with `sudo`. |
| `os.kernel` | The kernel version (info) | Nothing; Docker Engine 28 sets the floor. |
| `os.cgroup` | cgroup v1 (warn) | It works; resource stats and GPU support are tested on cgroup v2 only. |
| `os.time_sync` | The clock is not synchronised (warn) | Enable `systemd-timesyncd` or chrony. A clock off by more than about 30 seconds rejects every second-factor code. |
| `docker.daemon` | Docker is unreachable, rootless, Docker Desktop or Podman (fail); Docker from snap (warn) | Install rootful Docker Engine from Docker's packages. |
| `docker.version` | Docker Engine below 28.0, or the Compose plugin below 2.33 or missing (fail) | Upgrade Docker Engine or the compose plugin, then run setup again. |
| `docker.ip6tables` | Docker has `ip6tables` off, so IPv6 NAT cannot work (fail for `nat66` and `ula`) | Enable `ip6tables` in the Docker daemon config, or choose v6 mode `off` or `routed`. |
| `python.version` | The running Python is below CPython 3.12.11 (warn) | Run `install.sh` again. It keeps a Python 3.12 that it installed earlier, so it can stop with "below CPython 3.12.11" and name the folder under `/opt/stackhull/python/` to remove. Remove that folder and run the script again right away: until it is done, the service cannot start again. |

## State directory

| Check | Meaning | Fix |
|---|---|---|
| `state.perms` | A file or directory in the state directory has the wrong owner or mode, or is a symlink (fail) | Restore root ownership and the mode the hint names (`chmod`, `chown`), or remove the stray symlink. |
| `state.secrets` | Secret files without an index row, or index rows without a file (fail) | Restore the secrets from a backup, or set the missing secret again (`hull credentials set`). |

## IPv6 and the network

| Check | Meaning | Fix |
|---|---|---|
| `ipv6.nat_available` | The kernel has no IPv6 NAT support (fail), or neither `ip6tables` nor `nft` is installed to check it (warn) | Load `ip6table_nat` (or the nf_tables nat module), or use v6 mode `off` or `routed`. |
| `ipv6.default_route` | The host has no IPv6 default route (fail for modes that need one) | Fix the host's IPv6, or use `hull setup --v6-mode off`. |
| `ipv6.forwarding` | IPv6 forwarding is off (fail) | Set `net.ipv6.conf.all.forwarding=1` (a sysctl file). |
| `ipv6.accept_ra` | Turning on forwarding made the kernel ignore router advertisements, so the host would lose its IPv6 route (fail) | `hull doctor --fix ipv6.accept_ra`. |
| `install.cli_link` | An `/opt/stackhull` install has no `stackhull` command on the host, or the `hull`/`stackhull` links still point at an earlier entry point (warn); `hull` still works | `sudo hull doctor --fix install.cli_link`. A `stackhull` that something else provides is never replaced. The service also re-points the earlier links when it starts. |
| `install.unit_exec` | The unit systemd has loaded still starts an earlier entry point, or the rewritten file has not been reloaded (warn). Judged from `systemctl show`, so drop-ins count; without systemd the unit file is judged and the result says so. The service rewrites only that path, and reloads systemd, when it starts. A customised `ExecStart` is reported and left alone | `sudo hull doctor --fix install.unit_exec` (rewrites the path and reloads systemd; it never restarts the service, so the change takes effect at its next restart). An `ExecStart=` set in a drop-in or another unit file is yours to edit. |
| `install.legacy_env` | The unit's environment (`Environment=` in any unit file or drop-in, or an `EnvironmentFile=`) sets a variable this version reads, such as `HULL_STATE_DIR` (ok, informational). Read from `systemctl show` when systemd can be asked, else from the `Environment=` lines in the unit's drop-ins; only the variable names are read, never the values | Nothing to do: the setting keeps working. Remove the line from the unit or drop-in when you no longer want it. |
| `ipv6.probe.musl`, `ipv6.probe.glibc` | A test container cannot reach the internet over IPv6 (fail), or prefers IPv4 (warn). If the host itself has no IPv6 egress the result is a warn saying so | If the host has no IPv6, fix it or run `hull setup --v6-mode off`. For an egress failure on a host that has IPv6, check the IPv6 masquerade rule and the host firewall. Preferring IPv4 is harmless. With v6 mode `ula` a ULA result is normal. |
| `net.default_network` | The StackHull Docker network is missing, or differs from the settings (fail) | A missing network: run `hull setup`. A different one is never recreated: fix it by hand, or migrate. |
| `net.bridge_host` | A container on the bridge cannot reach the manager on the bridge gateway and the panel port (fail) | Allow the Docker bridge to reach that port in the host firewall. |
| `net.forwards` | A required port forward is open or broken, a port is misconfigured on this host (`config_bad`: not listening on a public address, or the host firewall drops it), or a port could not be proven live for more than 7 days (warn) | Forward the port at your router; `hull forwards list` shows each port's cells and reasons; `hull forwards confirm <id>` once you checked it by hand. The live probe needs Linux and root (`CAP_NET_RAW`). |
| `net.privileged_ports` | Another process holds the edge ports 80 or 443, or a bound app port (fail) | Stop the process holding the port, or move the edge or the app to another port (Settings, Networks & ports; `hull network ports --check`). |
| `net.stack_networks` | A stack network `hull-<stack>` is missing, is not StackHull's, or differs from its stored subnet, IPv6 or `internal` setting (fail); an app is not on it, or a shared-VPN member has no alias on `hull-vpn-gluetun` there (fail); a container that is neither a member, a linked consumer, Traefik nor gluetun is on it (isolation drift, fail); an app is still on the core network after the migration is done (fail). A missing network, or an app not on it, is a warn when the app was **not redeployed since an update**; so is a stored static address that is not the live one. Before the migration (no stored stack networks) it checks the `hull-observe` link network only, as before | For a fail or a "not redeployed" warn: `hull redeploy <app>` for the app it names. For a container it names: `docker network disconnect <network> <container>`. A network that differs is never recreated while apps are attached: stop its apps, `docker network rm <network>`, then redeploy them. |
| `net.segmentation` | The stack-network migration has not run, is running (`done/total` apps), is partial (names the apps not moved), or is in a phase this version does not know (warn); an app's move failed (fail, with the stored reason). Silent once the migration is done | Re-run the migration job (`hull net segment`); it retries the apps that failed. |

See [networking.md](networking.md).

## VPN

| Check | Meaning | Fix |
|---|---|---|
| `vpn.tun` | `/dev/net/tun` is missing (fail) | `modprobe tun`, or enable TUN for the LXC container or VM. |
| `vpn.namespace_stale` | An app behind a VPN lost its network namespace after the tunnel was recreated (warn) | `hull redeploy <app>`. |
| `vpn.shared` | The shared tunnel (`hull-vpn`) is down or unhealthy (fail) | Redeploy the shared VPN from Settings, Shared VPN, and read its log. After a self-update that changes the gluetun image, redeploy it too. |
| `vpn.applied` | A VPN app's container runs outside any tunnel, on the plain network (fail), or a failed shared-VPN join left it stopped (warn) | `hull redeploy <app>` recreates it on the VPN; for the warn, `hull start <app>` does the same. |
| `vpn.egress` | A VPN app's route or DNS is not through the tunnel: a route via `eth*`, no route, or a resolver other than gluetun's, or one of its sidecars has a default route (fail) | `hull redeploy <app>`, then `hull vpn verify` for the full self-test. |
| `vpn.ipv6` | The tunnel has an IPv6 address but the provider drops IPv6 traffic, which stalls apps that try IPv6 first (warn) | Remove the IPv6 address from the WireGuard addresses (or `::/0` from AllowedIPs) in Settings, Shared VPN; switch to an IPv4 endpoint first if the endpoint is IPv6. |
| `vpn.listeners` | Two apps on the shared VPN listen on the same port, declared or not (one namespace has one set of ports, `127.0.0.1` too), so one of them is broken (warn) | Use the app's alternate port, or turn one of the named apps' VPN off, then redeploy it. |
| `vpn.legacy_own` | Apps still keep settings or credentials of the removed per-app tunnel (warn; names only) | Set the shared tunnel up (Settings, Shared VPN) and redeploy them. Their old settings and `<app>.vpn_*` credentials are kept and unused; the warning stays while they exist. To delete both for one app: `PUT /api/apps/<app>/options` with `{"vpn": {"legacy_own": null}}`. |
| `vpn.pending_join` | Apps set to use the shared VPN have not joined it yet, for example an app upgraded from a per-app tunnel (warn; names only) | Set the shared tunnel up (Settings, Shared VPN), then redeploy each app to join it (`hull redeploy <app>`). Until then an app on its old tunnel keeps running there (the summary names it), and its start, restore and secret rotation are refused. In that old tunnel `vpn.egress` checks only its IPv4 route, DNS and sidecar routes (the route row is a skip: its IPv6 is not checked); `vpn.ipv6` checks the shared tunnel only. |
| `vpn.pending` | The shared tunnel's saved settings are not the ones running: its last redeploy failed (for example its health gate, so the previous settings were put back) or has not run yet (warn). When the saved settings are refused, for example an IPv6-only WireGuard address list, it names the field. | Correct the settings in Settings, Shared VPN (`PUT /api/vpn`), then redeploy the shared VPN there (`POST /api/vpn/redeploy`) and read its job log; or put the previous settings back. |
| `vpn.port_filter` | The shared tunnel does not enforce its port filter (fail): a network gluetun joined has no filter rule, a network's DROP after the allowed ports is missing (the whole subnet would be open), a member port is missing from its network's set (the member would be unreachable through the tunnel), a joined network's actual subnet is not the one the filter uses (the network was recreated on a new subnet), or members exist but no joined subnet is known (nothing is filtered). A network gluetun joined but the filter does not cover is named too (a member's sidecar network with no stored subnets). A post-rules file that is not mounted read-only, and a joined network with only IPv6 subnets while the filter has no IPv6 rules (an IPv4-only tunnel), are warns. The check is skipped while the tunnel is not healthy (`vpn.shared` reports that). | Redeploy the shared VPN from Settings, Shared VPN (`POST /api/vpn/redeploy`): it re-creates gluetun with the regenerated `stacks/vpn/files/post-rules.txt`. For a named sidecar network, redeploy the app it belongs to, which stores its subnets. |
| `vpn.port_forward` | Only while port forwarding is on, qBittorrent runs on the shared VPN and the tunnel is healthy (warn only; skipped otherwise). It warns when the provider has given gluetun no forwarded port, when qBittorrent's listen port could not be read, when it differs from the forwarded port, when qBittorrent refused StackHull's stored WebUI login (HTTP 401), or when qBittorrent banned StackHull's address (HTTP 403, about an hour). | No port: check the provider supports forwarding for the chosen servers (see the tunnel log). Mismatch or unreadable: the VPN self-heal tick corrects it within about 30 minutes, or redeploy qBittorrent to apply it now. Refused: fix the WebUI password in StackHull (Apps -> qbittorrent); StackHull stops logging in for about an hour, then tries once. Banned: wait for the ban to lapse; StackHull retries after it. After you change qBittorrent's WebUI password, redeploy the tunnel (`POST /api/vpn/redeploy`), whose `.env` keeps the old credentials until it re-renders. |
| `net.wildcard_published` | Host ports published wider than the exposure rule says (warn; names and ports only, never fixed for you; informational ok when only host-network apps exist). Six lists: `legacy` (an `internal` app still publishes its grandfathered ports), `drift` (an `internal` app's ports are only dropped at its next redeploy), `wildcard` (a `lan`/`domain` app port without a router forward does not bind the current `network.publish_ip_v4`/`_v6`: it still binds the wildcard or an old address; the edge and forward-declared ports are exempt and stay on the wildcard), `p2p` (a shared-VPN member publishes a `p2p` port), `required_published` (an `internal` app has a `forward: required` port open) and `host_network` (a custom app with `network_mode: host`, outside the rule). | `legacy`: `hull app close-ports <app>` (or the panel; it redeploys, so the app restarts). `drift` and `wildcard`: `hull redeploy <app>`; after setting or changing a publish address, also redeploy the shared-VPN members with a published port the address applies to, whose updates are refused with "redeploy <app> first: its shared-VPN change is pending" until then. `p2p`: redeploy the app. `required_published`: closing the port stops the service, so move the app to `lan` or `domain` first. See [security.md](security.md#publishing-apps) and [networking.md](networking.md#host-ports). |
| activity `vpn.boot_tunnel_down` | After a reboot the shared tunnel did not become healthy, so StackHull stopped every shared member rather than let it run unprotected (activity log, not a doctor check) | Fix the tunnel (Settings, Shared VPN, its log), then start the members (`hull start <app>`). |
| activity `vpn.self_heal` | The shared-VPN watch found a member stuck (a dead namespace after the tunnel was recreated, or stopped while the tunnel runs) and queued `vpn.boot_check` to repair it | Read the `vpn.boot_check` job if the member stays down. The watch submits at most once every ten minutes. |
| activity `vpn.self_heal_gave_up` | Three repair attempts did not clear a member, so the watch stopped submitting for it | Read the `vpn.boot_check` job log and the member's log (`hull logs <app>`); the member is re-armed when it is seen healthy or the tunnel container is recreated. |
| `vpn.notes` | Notes about apps behind a VPN (info): Plex published on the domain behind a VPN, and non-web ports that need the provider's port forwarding | Read the note; nothing is broken. |

## GPU

| Check | Meaning | Fix |
|---|---|---|
| `gpu.dri` | There is no render device under `/dev/dri` (fail), or the devices are owned by `root:root`, so no group is added (warn) | Load the driver (`i915`, `amdgpu`) and check the udev `render` group. |
| `gpu.nvidia` | An app asks for an NVIDIA GPU but Docker has no NVIDIA runtime | Install `nvidia-container-toolkit` and restart Docker; `nvidia-smi -L` must list the GPU. |

## Storage

| Check | Meaning | Fix |
|---|---|---|
| `storage.roots` | A root is not a writable directory, or one root is inside another | Fix the paths in Settings, Storage. A missing root is only noted when its nearest parent is writable; setup creates it. |
| `storage.free_space` | A root is low on free space | Free up space. |
| `storage.data_usage` | How full `data_root` is: info from 70 %, a warning from 80 % and 85 %, and a warning marked critical from 90 %. Info while `storage.free_space` already reports `data_root` | Free up space. StackHull deletes nothing by itself. See [Free space](storage.md#free-space). |
| `storage.fs_type` | The filesystem type of each root. A note (a network share, tmpfs or an untested kind) is reported as `info` and never counted as a warning or a failure | Nothing. An unreadable `/proc/mounts` stays a `warn`. |
| `storage.same_device` | Parts of `data_root` are on different filesystems, so hardlinks between downloads and the library fail | Keep `data_root` on one filesystem, mounted once. |
| `storage.hardlink` | A test hardlink inside `data_root` failed | As above. |
| `storage.root_squash` | A network export squashes root, so StackHull cannot set ownership | Allow root for this host on the export, or pre-own the directories as `911:911`. |
| `storage.layout` | The folder layout under `data_root` is incomplete | Run `hull setup`, or the layout fix in Settings, Storage. |
| `storage.ownership` | Folders are not owned by the media user (`911:911` by default). A config subpath a sidecar running as its own image user owns itself (Immich's `postgres/`) is skipped. | Run the ownership fix in Settings, Storage. |
| `storage.mountpoint` | A declared external root is not mounted (fail); apps on it are not started | Mount the filesystem, or change the declaration. StackHull never mounts it. |
| `storage.app_mountpoint` | An app's declared data source is not mounted (fail); that app's deploy and start refuse | Mount the filesystem, or change the declaration. StackHull never mounts it. |
| `storage.virtual_mount` | The mount of an app that streams into the virtual media folder is missing, cannot be read or does not answer (warn). For the [share of Mycelium](storage.md#the-share-of-mycelium) it gives the reason: the app is stopped, the kernel has no `cifs`, the folder is not empty. Silent without the folder or such an app | Follow the reason. Without one, read `hull logs <app>`, then `hull restart <app>`. Other apps and your own media are not affected. |
| `storage.virtual_library` | [Local files first](storage.md#local-files-first): the numbers and the last run. It warns when a run holds still or holds back a large change, none ran for an hour, no Plex library shows the folder, a library still reads the streaming mount itself, or it can't tell whether some local files are still there. While it holds still, nothing changes in Plex. Switched off, it counts the links that are left and the entries StackHull did not make, and warns when the folder can't be read | The hint names the step. `hull storage library --preview` shows what a run would do; `hull storage library --accept` lets one unusually large change pass. |
| `storage.copy_tag` | [The tag for titles that can be streamed](storage.md#a-tag-for-titles-that-can-be-streamed): how many films and series have `virtual-ready`. It warns when Mycelium could not be read (then no title keeps the tag), when Radarr or Sonarr did not give its list of titles or refused a change, the last run was cut off or no run came for three hours (then tags may be wrong), when Sonarr said nothing about single series (they lose the tag), when its record is damaged, and when the setting is off but the tag could not be removed yet. Silent once it is off and the tag is gone | Follow the reason. A title that lost the tag without a warning: the log of the job counts the reasons; "nothing recent says that it plays" means that Mycelium noted no success in the last 45 days, that it found no stream the last time, or that its release was replaced since. Open it once in Mycelium. While it warns about Radarr, Sonarr or missing runs, stop the Maintainerr rules that delete by the tag. `hull schedule run storage.copy_tag` tries again at once. |
| `storage.copy_prepare` | [Titles that are prepared for the tag](storage.md#prepare-titles-for-the-tag): how many have a streamed copy that is ready, are in progress or were left out, and why. It warns when the tag or "Local files first" is off, when it paused for a day after a rate limit or an unexpected answer, when Maintainerr, Radarr, Sonarr or Mycelium did not answer, when the collection was not found, and when its record is damaged. Silent while no collection is named | A pause ends by itself. For a collection: compare the name with Maintainerr, and look whether it is active and holds films or whole series. When a setting was changed inside Mycelium, set it back there. |
| `app.list_sync` | The [daily list sync of Mycelium](apps.md#virtual-media-mycelium): the last run and how many titles it added. It warns when the last try had a problem: Mycelium was stopped, has no MDBList key or no lists, refused the sign-in or answered with an error. Silent while the setting is off | Follow the reason. It tries again the next day; when it could not ask at all (stopped, no key, no lists), `hull schedule run app.list_sync` tries again at once. |
| `app.list_watch` | The [newest season for new series](apps.md#virtual-media-mycelium): titles that were left out and why, a pause after a rate limit, or a look that failed. Silent while the setting is off | Add a title that was left out in Mycelium by hand. A pause ends by itself after an hour. When `list-newest.json` cannot be read, remove it; StackHull starts a new one. It is not in a backup. When it is damaged or gone, the series added before are no longer looked after, so check their seasons in Mycelium. |
| `storage.transcode_capacity` | The Plex transcode scratch is nearly full | Check it with `df -h`; give it more space or clear it. |

See [storage.md](storage.md).

## Edge and apps

| Check | Meaning | Fix |
|---|---|---|
| `edge.running` | Something is routed through the edge (an installed app on `domain` exposure or an enabled external route, with `edge.domain` set) and Traefik is absent, stopped, kept off ports 80/443 by another program, or does not answer `/ping` (fail). Silent while nothing is routed, and while an edge apply is queued or running | `hull edge repair` (or apply the edge from Settings > Domain); `hull edge status` names the reason, for example the program holding port 80 or 443. |
| `edge.panel_proxy_refused` | The panel answers a forwarded host name (`edge.panel_hosts`) and, in the last hour, the bridge listener refused panel requests from a non-public address that is not a trusted panel proxy (warn). With Docker's masquerade rule the address can be this host's own LAN address. Addresses inside any Docker network on this host are never named | If that address is your reverse proxy, `hull edge panel-proxy add <address>` (or Settings > Domain > Panel proxies). Never add an address you do not control. |
| `edge.remote_access` | Remote access is on but its listener is not bound: the address is not on this host, the port is taken (often by a hand-made panel proxy) or it clashes with the manager's own listeners (warn); or a hand-made `hull-panel-proxy.service` still runs (info) | `hull edge remote-access status` names the reason. Stop a hand-made proxy with `systemctl disable --now hull-panel-proxy.service`; otherwise pick another address or port with `hull edge remote-access enable --bind <lan-ip> --port <port>`. The panel retries every 30 s. |
| `edge.external_routes` | An external route is not served because its host is taken by the panel or an app, or its backend no longer validates (fail); or an enabled route has no StackHull login (warn) | Remove the route with `hull routes remove <host>`, fix it with `hull routes set`, or switch it to SSO with `hull routes set <host> --auth sso` (`hull routes list` shows them). |
| `edge.app_login_only` | An app is published on the domain behind its own login only (warn) | Turn "Require StackHull login" on in app detail, Settings, Login, unless that is what you want (new installs now start behind it). |
| `edge.app_login_off` | An app set to its own login has that login turned off (fail) | Turn the app's own login on; the login guard has already switched it back to panel SSO. |
| `edge.raw_tcp` | Raw TCP routes are on but an entrypoint, router or Traefik publish is missing (fail); or an app still publishes its direct host port beside the raw route (warn) | Apply the edge again from Settings > Domain; remove the direct host port once the raw route works. |
| `apps.drift` | An app's running containers, or its stack files (`compose.yml`, `.env`, `files/`), differ from its active deployment (warn). A deployment from before the check has no file baseline and reads unchecked (not a warning). Stale after 48 hours | `hull redeploy <app>`; `hull schedule run system.drift_check` checks again now. |
| `apps.restarts` | A container restarted 3 or more times | Read `hull logs <app>`. |
| `apps.pending_redeploy` | An app runs what an older StackHull rendered: its definition gained a container or a setting since its last deploy (warn). It lists names only, and says whether an app is pending because its definition changed or because it was deployed before the edge domain was set (an app that embeds its own URL, such as Grafana or ntfy, keeps the old URL until redeployed). Traefik is not listed, because the nightly edge check redeploys it | `hull redeploy <app>` for each app listed. An update never redeploys apps by itself, so a container it adds (for example a metrics exporter) only appears at the app's next redeploy, and the app's metrics link shows a checklist step until then. |
| `apps.plex_library` | StackHull could not switch Plex's automatic trash emptying and media deletion off for the virtual media folder, or back afterwards (warn). Silent on a Plex that never had the folder | Set both by hand in Plex, Settings, Library: off while Plex has the folder. `hull links sync plex` tries again when an app is linked to Plex, and so does Plex's next update. See [Plex and virtual media](apps.md#plex-and-virtual-media). |
| `apps.crossseed_dirs` | A crossseed `dataDirs` or `linkDirs` entry is missing on the host, outside its mounts, or not usable by the media user (a link directory must be writable) (warn) | Create the directory, or fix its owner or mode, then `hull restart crossseed`. StackHull changes nothing. |
| `apps.webhook_delivery` | A qBittorrent webhook sink row has no form fields (written by an older release), so the AutoRun script leaves it out; or the last call to a linked sink failed in the past seven days (warn, with the sink, its age and curl's exit code; never a key or URL). Silent when qBittorrent is not installed or no sink is linked | Sync the sink's link (its Connections tab, or `hull links sync`); a sink app that declares no webhook fields needs an update from its author. For a failed call, check that the sink app is running and its API key is current; the record clears on the next successful call or when the sink is unlinked. |
| `links.status` | An `auto` link is in `error` or `conflict`, or it is `pending` with an error other than a deferral (fail); an entry StackHull did not create needs a decision (`exists-unmanaged`, warn). `ok`, `checklist`, `inactive`, a link not yet synced, a link deferred until its consumer's update or its shared-VPN join, and every `manual` or `off` link is silent | Fix the app's error and run `hull links sync` (or the app's Connections tab); a `conflict` or an `exists-unmanaged` entry is adopted with Take over, or the link is set to manual. |

## DNS

Every `dns.*` check but `dns.mode` is silent while `dns.mode` is `off`. They read what the last `dns.reconcile`
run stored; a run older than 12 hours (twice the interval) makes them warn that it is stale. Messages carry
masked names (`<label>.<zone>`) and counts only, never the token, an address or the zone.

| Check | Meaning | Fix |
|---|---|---|
| `dns.mode` | The DNS management mode and the last run (ok) | Nothing; change it under Settings, DNS. |
| `dns.token_scope` | No Cloudflare token, an invalid one, or one that does not see the zone (fail); a write refused with 403 in the last run (warn) | A token with Zone:Read and DNS:Edit for the zone: `hull cert cloudflare-token`. |
| `dns.drift` | Writes failed, or automatic changes were held for review by a rail (stale facts, a family move, the write cap) in the last run (warn) | Read the `dns.reconcile` job log; held items wait under pending review. |
| `dns.pending_review` | DNS changes wait for review (warn) | `hull dns pending`, then `hull dns apply` or `hull dns reject`; or Settings, DNS. |
| `dns.v4_unproven` | A name is IPv6 only because its IPv4 forward is not proven or failed, or its A record still points to an old address because the ports have not answered at the present public IPv4, or an old A record still stands beside the new one until its delete is approved (warn); a name with neither family is unreachable (fail) | `hull forwards list`. For an old address that may never settle by itself: approve the waiting change (`hull dns pending`, `hull dns apply <id>`), or use a manual row with `--v4 nat`; see [When the public IPv4 changes](operator/dns.md#when-the-public-ipv4-changes). |
| `dns.ptr` | With Stalwart: the PTR of the host IPv6 or the public IPv4 is not `mail.<zone>` (warn) | Set it at your provider; it cannot be set in Cloudflare. |
| `dns.dnssec` | The live probe shows the zone does not validate (the DS at the registrar is missing or stale), validation fails outright (fail), or the zone is unsigned while TLSA is on (warn) | Publish the DS record Cloudflare shows at your registrar. |
| `dns.tlsa` | Live probe of what the zone serves, independent of Cloudflare: no served pin matches the served mail key (fail), the record is absent or invalid (fail), the next rotation pin is not published (warn), or a key change is held (warn); TLSA off with pins still published (warn) | `hull dns run`; approve every pin delete together under pending review. |
| `dns.lan_rewrites` | With AdGuard: unscoped legacy StackHull rewrites, an unknown LAN subnet, conflicts with foreign rewrites at StackHull names, or failed writes (warn). The wildcard is never a LAN rewrite. | Remove the foreign rewrite in AdGuard. |
| `dns.mail` | With Stalwart: the DKIM read failed, another MX sits at the apex, or Stalwart still serves the old MTA-STS mode (warn) | Check Stalwart's admin credentials, remove the stray MX by hand, or `hull redeploy stalwart`. |
| `dns.old_zone` | A domain change left a zone behind that may still hold StackHull records (warn). | `hull dns old-zone` lists them; remove what you no longer want in Cloudflare, then `hull dns old-zone --forget`. |
| `dns.machine` | DNS is on hold: this is not the machine that last managed the zone, or that cannot be told (warn) | Only if no other install manages the zone: `hull dns release`, or Settings, DNS. |

## Backups, auth and development

| Check | Meaning | Fix |
|---|---|---|
| `backups.recovery_key_unsaved` | The backup recovery key was never acknowledged (warn), the first-admin setup is not done so the key does not exist yet (warn), or `backups.key` is missing after setup while encryption is on (fail) | Before the first-admin setup, finish it in the panel (the key is created then). Then `hull backup recovery-key`, store it offline, then `hull backup recovery-key --ack`. See [updates-and-backups.md](updates-and-backups.md). |
| `auth.totp_off_domain_mode` | The panel is published on a domain and the second factor is off (warn) | Enrol it in Settings, Sign-in & security; `hull auth totp status` shows it. |
| `auth.session_caps` | A stored session setting is above its cap and is clamped (warn) | Save Settings, Sign-in & security once. |
| `dev.fixture_apps` | `[dev] fixture_apps_dir` is set in `hull.toml` | Remove it; it is for development only. |

## Generation upgrades (`hull app upgrade`)

- **`hull doctor` says `apps.generation_upgrade` warn.** A finished upgrade is older than 7 days and not finalized.
  Roll back (`hull app upgrade <app> --rollback --confirm "roll back <app>"`) or finalize
  (`hull app upgrade <app> --finalize`, which releases the pre-upgrade snapshot). Nothing is removed until you choose.
- **"upgrade to ... available".** An ok notice, not a problem: the older generation stays supported.
  `hull app upgrade <app>` shows the offer, what it keeps and loses, and the operator notes.
- **"no upgrade path shipped yet".** The app runs an older generation and no upgrade is shipped for it; nothing to do.

## Stalwart upgrade

- **Preflight refuses.** `hull app upgrade stalwart --dry-run` prints each refusal and its fix. `generation` or `tag`: the app already runs 1.x, or is not on 0.15.x (update to
  0.15.5 first). `migration_unfinalized`: finalize or roll back the v1 migration. `script` or `pin_missing`: the
  pinned migration script could not be downloaded or does not match its hash (check egress, then try again).
  `data_dir`: redeploy Stalwart, or remove a symlinked upgrade work directory. Disk space is checked too.
- **A job died or was interrupted.** `hull app upgrade stalwart --rollback` accepts a run that is no longer alive:
  before the cutover it removes the work directory and the 1.x store and starts 0.15.5; after it, it restores the
  snapshot. While the job is alive it refuses (`running`).
- **A leftover bootstrap helper.** The one-shot recovery-mode container of the upgrade (and of a generation-1
  first start) is removed by the job; if one is left after a crash, `docker rm -f` it, or let the next
  Stalwart job remove it. It holds no secret at rest.
- **Rollback after the cutover** goes only through the restore of the pre-upgrade snapshot and loses the mail
  received on 1.x since the cutover. State `restore_needed` means the restore itself failed: run the rollback
  again, or restore the snapshot named in the job's verdict by hand (`hull backup restore <set> --app stalwart`). 0.15.5 is not started over a
  0.15 directory that changed while Stalwart was stopped.
- **The verdict shows counts only** (for example "1 account(s) missing"); the names are in the job log.

## Stalwart Exchange and role permissions

- **`hull doctor` says `apps.stalwart_exchange` warns.** Stalwart runs with stale role permissions (the step never
  ran, failed, or last ran for an older release than the one now running): run `hull redeploy stalwart`; if it keeps failing, add the permissions by hand (see
  `docs/operator/mail-exchange.md`). The activity log row `hook.stalwart.role_migration_failed` has the attempt count
  and reason; a reconcile does not retry for an hour (up to a day after repeated failures).
- **`hull stalwart exchange enable` fails with the role text.** The roles are old and Stalwart refused the read: nothing
  was written. Fix the roles (above), then enable again.
- **Stalwart did not answer again after the role step.** Check `hull logs stalwart`, then `hull redeploy stalwart`.

## Daemon metrics

`GET /api/metrics` returns the daemon's own health as Prometheus text (format 0.0.4), admin only: a session
cookie, or the local token from 127.0.0.1. It is read-only and stores nothing; the one Docker-dependent family
(`hull_apps_unhealthy`) reads the panel's attention document, at most 15 s old and shared with its badge, and is
omitted from a scrape (logged) when that build fails rather than reported as zero.

```
curl -H "Authorization: Bearer $(cat <state_dir>/local-token)" http://127.0.0.1:<port>/api/metrics
```

| Metric | Meaning |
|---|---|
| `hull_build_info{version}` | Always 1; the installed version |
| `hull_process_open_fds` | Open file descriptors (Linux only; absent elsewhere) |
| `hull_process_threads` | Live threads |
| `hull_db_connections` | SQLite connections owned by a live thread; a number that only climbs is a leak |
| `hull_jobs{status}` | Jobs `queued` and `running` |
| `hull_jobs_oldest_queued_seconds` | Age of the oldest queued job, 0 when none |
| `hull_jobs_failed_24h` | Jobs that failed in the last 24 hours |
| `hull_scheduler_alive` | 1 when the scheduler loop runs |
| `hull_scheduler_lag_seconds` | How late the most overdue schedule is; small values are normal |
| `hull_sse_job_subscribers` | Open job event streams |
| `hull_log_streams` | Open container log streams |
| `hull_shell_sessions` | Open shell sessions |
| `hull_site_info{site,version}` | Always 1; this install's site id (empty until set in Settings → Site) and version |
| `hull_site_configured` | 1 when the operator set a site id, else 0 |
| `hull_apps_total` | Installed apps, custom and missing-definition ones included |
| `hull_updates_available` | Installed apps with an update offer that is not the held value (any offer counts when nothing is held); a removed app's lingering offer is not counted |
| `hull_apps_unhealthy` | Apps stopped, partially up or failing a healthcheck, counted once each; absent when the attention document cannot be built |

## Scraping the daemon

With Prometheus installed, `scrape/hull-daemon.yml` and `scrape/hull-daemon.cred` appear in its files after the next
links sync (`hull links sync`, or the nightly one). Prometheus reads the daemon on the core network gateway at
`/api/metrics` with the secret `metrics_scrape_token`, valid only for that one GET.

- `hull doctor` line `metrics.scrape` warns "files missing or stale": run `hull links sync`; it rewrites both files and
  restarts Prometheus once.
- It warns that the gateway is unreachable from the observe network: a firewall rule is blocking that bridge from
  the core gateway. Any answer from `/api/metrics` (200, or 401 for a wrong token) counts as reachable.
- The daemon's metrics, which the API keeps admin-only, are readable by anything that can query Prometheus
  (`hull-observe` members, and SSO users when Prometheus or Grafana is exposed), including `hull_build_info` and
  `hull_shell_sessions`.
- No data in the daemon row: check that the `hull-daemon` target is up in Prometheus. A rotated secret means a 401 gap
  until the next links sync picks it up.

## What needs attention

`GET /api/system/attention` (admin, read-only) returns `generated_at`, a sorted `items` list and `counts` per
severity. Each item has `id` (stable across polls, for example `app.unhealthy:sonarr`), `kind`, `severity`
(`critical`, `warning`, `info`), `title`, `detail` (redacted, one sentence), `app_id`, `since` and `action`
(`{label, to}` with `to` an in-app path, or null). The order is severity, then kind, then id. The kinds are
`app.unhealthy`, `app.exited`, `vpn.namespace`, `vpn.tunnel` (the shared VPN tunnel runs but its health check
reads unhealthy), `docker.unreachable` (the Docker daemon cannot be reached; a warning that turns critical once
the loss has lasted three minutes), `job.failed`, `update.available`, `selfupdate.available`,
`selfupdate.failed`, `cert.expiring`, `backup.stale`, `disk.low`, `net.segment`, `exposure.rolled_back` (a manager
stop cut off a change to an app's exposure or sign-in, and the next start put the app back as it was rather than
leave it more exposed; shown for a week, or until a later change to that app succeeds), `jobs.stalled` (a queued
job has waited more than 30 minutes to start; the detail names it and how long the running job has
been going, so a legitimately long job is not mistaken for a fault), `jobs.overdue` (a running job past
the expected limit for its kind is a warning naming the job, the kind and how long it has worked; time it
spent waiting for a lock another job held does not count, and kinds whose runtime grows with data size or
link speed, such as backups, verifies, installs, redeploys and update applies, have no limit; StackHull
does not stop it, the item clears by itself once the job stops running, and a cancel takes effect at the
job's next step; a job run from the command line is cancelled there, not from the Jobs page), `update.interrupted` (an app update
stopped part way and was not restored since; `hull update <app> --rollback` or the app's Roll back action
clears it, as does a later update that applies, a redeploy of the app that succeeds, or the
stack being back on its recorded render; see [updates and backups](updates-and-backups.md)), `rotation.interrupted`
(the manager stopped while it changed a password, so StackHull and the app may hold different ones; rotating it
again clears it, as does a check that the app accepts the stored one), `restore.interrupted`
(a restore of an app, or the rollback of an update, was cut off; it names the folder with the data from before it
and the way out), `jobs.interrupted`
(a job a manager stop or restart cut off in the last 24 hours, grouped by kind and app; it says whether the job
had started and how to repeat it, and clears once the same kind succeeds for that app, or for an interrupted
update once a rollback of that app succeeds; a started update or
rollback of an app that `update.interrupted` already reports is left to that item, any other one is listed here) and
`source.error` (a check that
could not run; the cause is in the manager log, never in the response). The answer is cached for 15 seconds, so
polling it is cheap; it writes nothing and never asks the network.

**In the panel.** The panel asks that route once every 30 seconds (and when you return to its window) and shows the
answer in three places. The first block of the Dashboard says in one sentence how the server is, for example "2 things
need you" or "Everything is running", and the critical and warning items follow under it as cards, four at most, with
"Show all" in the first block when there are more; with nothing urgent there are no cards, and the first block links to
any informational notes. The main menu's "Needs attention" entry (right after Dashboard) opens the full page, which
groups every item under Critical, Warning and Info, and carries a count badge for the critical plus warning items (info
never raises it; the link's name reads, for example, "Needs attention, 3 need attention"). Each item names the app, says
how long ago it began, and has one button or link to the step that helps. These pages change nothing by themselves; only
"Safe updates…" on the app updates item can queue updates, after you confirm them. A refresh that fails keeps the last
items and says so beside them; a first load that fails shows the error and its error id, never that all is well.

A later change adds a kind by calling `stackhull.lifecycle.attention.register(name, fn)` from its own module,
where `fn(ctx)` returns a list of `attention.Item` (`ctx.rt`, `ctx.now`). A source that raises becomes one
`source.error` item and the other sources still report.

## A StackHull update was cut off

A power cut, a killed process or a server restart can stop an update of StackHull itself part way. Your apps are not
part of it and keep running. Give it a few minutes first, then look at the version and the last result on the
StackHull updates page, for example "Updated (interrupted)" or "Failed (interrupted)". The table uses the words of the
result file, `/var/lib/stackhull/selfupdate/<time>.json` (`selfupdate/rollback/<time>.json` for a rollback).

| What was cut off | What you find | What you do |
|---|---|---|
| Only the finisher (the helper process that switches the version) was killed | systemd starts it again and it goes on where it stopped. If it dies at every start, systemd gives up after five and starts StackHull, which closes the record as after a server restart. | Nothing, or as in the rows below |
| The server restarted **before** the switch | The old version runs. The update reads `failed`, reason `interrupted`. | Update again |
| The server restarted **after** the switch | The new version runs. The update reads `ok`, reason `interrupted`. | Nothing; a [rollback](updates-and-backups.md#rolling-back-an-update) is possible |
| The server restarted **during a rollback** | Before its switch: the newer version still runs and the rollback reads `failed`, reason `interrupted`. After it: the older version runs. | If the newer version runs, start the rollback again. Read the note below first |
| The new version does not start | See [the way back by hand](#stackhull-does-not-start-after-an-update). | The steps there |

A record is closed only while StackHull runs, at its start or within 15 minutes. A `failed` one is reported like any
other failed update. When you updated again before an earlier try was closed, the earlier one is closed as `failed`.

**After a rollback that was cut off, changes can be missing.** When the server restarted between "database put back" and
"switched", the newer version runs on the database from before the update. Everything changed since the update is then
missing. The notification, "Needs attention" and the `message` of the record say so and name the only copy that still has
it: `selfupdate/<rollback time>/hull.db` in the state folder. The clean-up keeps the newest such copy; delete its folder
when you no longer need it. Starting the rollback again does not bring the changes back. To stay on the newer version
with them, put that copy back: steps 1, 3, 4 and 6 of
[the way back by hand](#stackhull-does-not-start-after-an-update), with the time of the rollback in step 4. "Needs
attention" keeps saying that the changes are missing until the next update or rollback, also when the steps worked: look
at your settings or at Activity instead. The drill does not test this one.

**When the clock of the server was set back,** StackHull may take an older update for the newest one. A cut-off update
that works can then read `failed`, and a rollback can be refused. The version that runs is still the right one.

**The first update from 2.5.0 or older** is still done by the old version's finisher, and nothing starts that one
again. When the panel does not answer some minutes after such an update was cut off, run:

```bash
systemctl start stackhull
```

If the new version comes up, it closes the record as in the table. If the old one comes up, the update did not happen:
the old version does not close the record, so wait 15 minutes and update again.

## StackHull does not start after an update

Normally the finisher sees that the new version does not come up and puts the old one back by itself. It cannot do
that after a **server restart**: the finisher is gone then, and nothing takes its place. A new version that crashes at
every start after such a restart stays down until you go back by hand. This is a known limit.

Go back by hand only when all of this is true:

- `systemctl status stackhull` shows that the service keeps failing, and `journalctl -u stackhull -n 100` shows why;
- `systemctl list-units 'hull-self*'` lists no unit. If it does, the finisher still works: wait for it;
- `readlink /opt/stackhull/current` names the **new** version. If it names the old one, these steps are not for you,
  with one exception: when the log says `database has unknown migrations`, the way back of an old finisher was cut off
  half way. Then do steps 1 to 4 and 6.

One other case uses these steps while StackHull runs: a cut-off rollback left
[changes missing](#a-stackhull-update-was-cut-off), and you want them back. Then only the second point must be true. Do
steps 1, 3, 4 and 6, with the time of the rollback in step 4; the version stays the newer one.

Run the steps as root, one after the other, and stop when one fails. The paths are those of a default install: when
`state_dir` in `/etc/stackhull/hull.toml` names another folder, use that one instead of `/var/lib/stackhull`.

1. Stop the service, so that nothing writes to the database:

    ```bash
    systemctl stop stackhull
    ```

2. Find the old version and the database copy. The first list must show a `venv-<old version>` next to the new one. In
   the second, the newest `<time>.json` is the update (the time is in UTC, such as `20260102T030405Z`). The folder with
   the same name must hold `hull.db`, the copy made right before the switch, and its size must not be 0.

    ```bash
    ls -l /opt/stackhull
    ls -l /var/lib/stackhull/selfupdate
    ls -l /var/lib/stackhull/selfupdate/<time>
    ```

   If the copy is missing or has 0 bytes, never put it back: leave out step 4 and do the others. The old version then
   starts only if the new one did not change the database yet. If the log says `database has unknown migrations`,
   [restore a backup](updates-and-backups.md#restore-the-manager) made before the update.

3. Keep the present database. The folder must not exist yet; take another name if it does.

    ```bash
    mkdir -m 700 /root/stackhull-before
    cp -a /var/lib/stackhull/hull.db* /root/stackhull-before/
    ```

4. Put the copy back. Do this only when step 3 worked and the copy is there. Settings, jobs and activity since the
   update are lost; they stay in `/root/stackhull-before`.

    ```bash
    rm -f /var/lib/stackhull/hull.db-wal /var/lib/stackhull/hull.db-shm /var/lib/stackhull/hull.db-journal
    cp /var/lib/stackhull/selfupdate/<time>/hull.db /var/lib/stackhull/hull.db
    chmod 600 /var/lib/stackhull/hull.db
    ```

5. Switch back to the old version. The database must be back first: the old version refuses one that the new version
   has changed.

    ```bash
    ln -sfn venv-<old version> /opt/stackhull/current
    ```

6. Start it:

    ```bash
    systemctl start stackhull
    ```

The panel then shows the old version. Turn off `updates.self_update_auto` (Settings, Updates) until a fixed version is
out, or the same version may be installed again. Delete `/root/stackhull-before` when you no longer need it: it holds
the whole database.

The self-update drill ([testing](development/testing.md#the-self-update-drill-testsdrill)) runs the commands of steps
1 to 6 on a test machine.

## Common problems

- **The panel does not load:** `systemctl status stackhull` and
  `journalctl -u stackhull -n 100`. The panel listens on port 8800 by default (`--port` at
  install time).
- **Lost the admin password:** `hull setup --reset-admin`, then `hull setup --issue-token` and open the
  wizard again.
- **Lost the second-factor device:** use a recovery code, or `hull auth totp disable` on the host.
- **A certificate does not issue:** see [certificates.md](certificates.md).
- **Links look stale after a domain change:** `hull links sync`.
- **An update keeps failing:** the app is quarantined between attempts; read the job in Jobs,
  then `hull update <app>` once the cause is fixed (see [updates-and-backups.md](updates-and-backups.md)).
- **StackHull does not start after its own update:** see
  [the way back by hand](#stackhull-does-not-start-after-an-update).
