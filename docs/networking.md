# Networking

## What the edge (Traefik) does

A site's public edge is one built-in container, `hull-traefik` (Traefik v3). It is a helper image that moves
with the StackHull release: it is never installed, upgraded or removed by hand, and it joins every stack
network, the core network and `hull-observe`, so it can reach any app on its own port. Its configuration is
rendered by StackHull (static entrypoints plus one dynamic file per area) and hot-reloaded from files, so a
deploy changes routing without a restart. Only the site that owns the public IP runs an edge; a hub or a
site without domain exposure needs none.

What it is responsible for:

- **HTTP routing.** The panel (`<panel_host>.<domain>`), every app on `domain` exposure (`<app>.<domain>`
  and its extra hosts, e.g. Stalwart's `mail`, `autodiscover`, `autoconfig` and `mta-sts`), and operator
  [external routes](#external-routes). `lan` exposure never goes through the edge. Port 80 redirects to
  HTTPS; the ACME HTTP-01 challenge path is passed to the manager, though certificates are normally issued
  DNS-01 (see [certificates.md](certificates.md)).
- **TLS.** Certificates are issued by StackHull's own ACME client (not Traefik's) and stored per host under
  the state directory (`certs/<name>/v<n>/`). Traefik loads that versioned file, picks the certificate by
  SNI, presents the panel certificate to clients without SNI, and enforces TLS 1.2 or newer. Issuing or
  swapping one host's certificate re-renders only the TLS file; the other hosts and the running cache are
  untouched.
- **Sign-in.** The StackHull SSO login (and the `sso+bypass` paths an app declares) is a `forwardAuth`
  middleware calling the manager's `/api/auth/verify`; only that middleware's `Cookie` response header is
  copied back to the client. An app on `app` auth mode still passes through the same middleware with
  `?mode=strip`, which removes the StackHull sign-in cookie (`hull_sso`) so the app's own login is the only gate.
  `hull_sso` is the only StackHull cookie scoped to the whole edge domain, so it is the only one a browser
  sends to an app's host; it never reaches a backend. The panel's session cookies are host-only (sent to the
  panel's own host and no other) and a host-only cookie of the app's own host passes untouched, which is how a
  StackHull panel behind this edge ([remote access](#remote-access-built-in)) keeps its session. HSTS is
  added on every TLS router.
- **TCP listeners.** The mail app's `routes.tcp` entries (SMTP 25, SMTPS 465, IMAPS 993) are TCP routers by
  SNI with TLS passthrough or termination and **PROXY protocol v2**, so the mail server sees real client
  addresses. The Plex direct route (32400) is a raw TCP passthrough on its own entrypoint. Only entrypoints an
  app actually uses are opened; they are mapped by `edge.tcp_entrypoints` (see [Mail listeners](#mail-listeners-stalwart)
  and [Raw TCP routes](#raw-tcp-routes)).
- **Client addresses.** `forwardedHeaders.trustedIPs` is the stack networks, so apps (and qBittorrent's login
  ban) see the real client IP, not the proxy's. Tautulli believes the address header from anyone, so StackHull
  turns it on there only for a `domain` install with no host port and no extra network of your own. The manager
  in turn trusts forwarded headers only from the local Traefik container.
- **Health and metrics.** `/ping` and Prometheus `/metrics` are on an internal entrypoint (port 8082) that
  only loopback, the core gateways and `hull-observe` may read; Prometheus scrapes it for the edge dashboard.
  The optional Traefik dashboard is served on `<dashboard host>.<domain>` behind the StackHull SSO login.

**The edge comes with the first routed app.** Installing an app (or a stack member) that lands on `domain`
exposure, with `edge.domain` set, checks the edge first. When Traefik is not installed or is stopped, the job
installs or starts it as its own first step (`install edge (Traefik)`), under the edge's lock set, which is
released before the app's own locks are taken. When the edge cannot come up (ports 80/443 held by another
program, a Traefik that does not answer `/ping`, or a failed bring-up) the install stops before it writes
anything and names the reason; `hull edge repair` (or **Repair edge** under Settings > Domain, Edge (Traefik)) fixes the edge, or the app
can go on `lan` instead. The install preview shows this as its `edge` block, and the install dialogs show it as
an **Edge (Traefik)** line: *Running*, *Will be installed and started with this app*, or *Not running* with the
reason, a **Repair edge** button and **Install on LAN instead**. `hull edge status` shows where the edge stands,
and the `edge.running` doctor check fails while something is routed and the edge is not serving. An app on
`lan` or `internal` exposure never touches the edge.

**Why Traefik, and not a lighter proxy.** Traefik's footprint is one Go container: about 73 MiB resident on
a production host serving a panel, around 30 hosts and three mail listeners (image about 183 MiB unpacked).
The lighter candidates each lose something StackHull relies on: Caddy has no built-in L4 TCP routing — SNI
passthrough with PROXY protocol needs the third-party `caddy-l4` plugin and a custom image; nginx (including
LinuxServer.io's SWAG, which is nginx plus its own certbot, fail2ban and cron) needs hand-written stream and
auth-request configuration, has no file-watch reload and SWAG's own certificate management duplicates
StackHull's certificate store; HAProxy has the best TCP layer but no native `forwardAuth`. Saving a few
tens of MiB of RAM would mean rewriting the edge renderer and its tests and shipping custom images, so the
edge stays Traefik.

## Networks at a glance

Every network StackHull creates, and what is on it. The detailed sections below explain each one.

| Network | Who is on it | How it gets there | Addressing | IPv6 |
|---|---|---|---|---|
| `stackhull` (core) | the manager, Traefik, `hull-vpn-gluetun`, and any app not yet segmented | created at setup; the manager and Traefik are always on it | a `/24` chosen at setup from free RFC 1918, or your own | follows `network.v6_mode` |
| `hull-arr` | Arr automation apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-media` | Media servers apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-downloads` | Downloads apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-mail` | Mail apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-files` | Files and documents apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-network` | Network apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-remote` | Remote access apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-security` | Security apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-manage` | Management apps, Traefik, any linked consumer | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-observe` | Observe apps, Traefik, any linked consumer, the six download-pipeline exporters | an app's containers join their own stack net in the compose file; Traefik joins every net; a consumer joins live while a link is active | a `/24` from the 10.89–10.99 pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed`; a host upgraded from 1.6.1 keeps the legacy IPv4-only `hull-observe` |
| `hull-custom` | custom apps | a custom app joins it on install; custom apps cannot declare links | a `/24` from the same pool; lower half dynamic | a random `/80` in `ula`/`nat66`; none in `off` or `routed` |
| `hull-<app>-vpn` | a VPN member's helper sidecars (paperless's gotenberg, tika and redis, trawl's redis) | created with the member's VPN; internal, with no gateway and no NAT | a `/24` from the same pool, kept | a `/80` only while IPv6 is on |
| `hull-vpn-gluetun` (project `hull-vpn`) | the shared tunnel; it has no bridge of its own | it joins the core network, each member's `hull-<stack>`, and each member's `hull-<app>-vpn` | it uses those networks' addresses | follows `network.v6_mode` |

`hull net` runs the stack-network migration (`hull net segment`) and manages the timed grants (`grant`/`grants`/`revoke`); the panel's Settings, Networks & ports page offers the same grants under "Temporary access". The networks themselves are inspected with `hull doctor`, which reports them with `net.stack_networks`, `net.segmentation`, `net.grants`, `vpn.trust_zone` and `vpn.port_filter`.

## The core network

There is a **core** dual-stack Docker bridge, `stackhull` by default (`network.name`),
created at setup. It is the management and edge backbone: the built-in Traefik and StackHull's own
helper containers sit on it, and an app stays on it until the per-stack networks arrive (below).
Apps reach each other by name (`http://sonarr:8989`); nothing needs a host port for that.

- **IPv4:** a `/24` chosen at setup from free RFC 1918 space (checked against host routes and other
  Docker networks), or your own subnet (`/16` to `/28`, `hull setup --v4-subnet 172.31.0.0/24`).
- **IPv6**, by `network.v6_mode` (`hull setup --v6-mode ...`):

| Mode | What it is |
|---|---|
| `nat66` (default) | A generated `/80` inside the documentation range `2001:db8::/32`: each per-stack and sidecar network is carved from the fixed pool `2001:db8::/48`, while the core network's `/80` sits in a random `/48` of the `/32` (so it is usually outside that pool). It is masqueraded to the host's address. Containers treat it as global, so they prefer IPv6 for dual-stack destinations. Needs Docker's `ip6tables`. |
| `ula` | A `/80` carved from one persisted ULA `/48` (`network.ula_pool`), so every ULA network shares that prefix; masqueraded. Containers then prefer IPv4 (shown as a note). Needs `ip6tables`. |
| `routed` | A delegated global prefix you supply; Docker admits only published ports. The prefix must route to the host. |
| `off` | IPv4 only. |

The lower half of each subnet is Docker's dynamic pool; a pinned static address comes from the upper
half. **The subnets and gateways are fixed once the network exists**: the manager itself listens on the gateway
address, and StackHull never recreates a network that has containers on it. A stored gateway that differs from the
running network's can still be corrected: `PUT /api/settings/network` accepts the network's own gateway, or `null`
when that is the default (the first address of the subnet), and refuses any other value.
The one exception is the upgrade that introduces the stack networks, which stops
`hull-observe`'s members, recreates that network (a Docker network's subnets cannot change in place) and
starts them again — see [updates-and-backups.md](updates-and-backups.md#the-stack-network-migration).
The doctor checks the network and IPv6 egress (`net.default_network`, `ipv6.*`, see
[troubleshooting.md](troubleshooting.md)). The IPv6 egress check connects to `network.probe_target`, a `host:port`
(`www.google.com:443` when unset). Set another one under Settings, Networks & ports, Advanced
(IPv6 test target; `PUT /api/settings/network`) if that name is blocked. It must
be a host name with an IPv6 address (an AAAA record); an IPv4 address is refused, because the check could never pass.

## The stack networks

Apps are segmented by **stack**. Every stack in `apps/stacks.py` gets its own bridge, `hull-<stack>`
(`hull-arr`, `hull-media`, `hull-downloads`, `hull-mail`, `hull-files`, `hull-network`, `hull-remote`,
`hull-security`, `hull-manage`, `hull-observe`), and custom apps share `hull-custom`. An app's containers
join their own stack's network. A consumer's **main container** (never a sidecar such as a metrics
exporter) also joins a provider's stack network **only while it has an active link there**; removing
or turning off the link drops the join, with no redeploy. The join is applied live from the link state,
so a link change leaves the consumer's rendered compose unchanged, and the next reconcile disconnects a
sidecar join an older release left behind. The live reconcile never disconnects the core network: a
stray core join is cleaned only by the stack-network migration (`hull net segment`, its `_drop_core` step).

Every stack net follows `network.v6_mode` except `routed`, which gives it no IPv6 at all: a random `/80`
in `ula` and `nat66`, and none in `off`. `routed` is never given a `/80` per net — that mode needs an
operator-supplied prefix for each one, and StackHull does not invent one — so the upgrade migration is refused
outright while `v6_mode` is `routed` and an upgraded host stays on the legacy shared net until you switch
to `ula` or `nat66`; a fresh install in `routed` still segments, with IPv4-only stack nets. The dual-stack
and `ip_range` allocations shown above and here are a fresh host's; on a host upgraded from 1.6.1,
`hull-observe` keeps the legacy IPv4-only net. It gets an IPv4 `/24` from the
10.89–10.99 pool checked against host routes and existing networks, and an `ip_range` of the lower half of
each subnet. Its subnets are recorded when it is created and never change. The built-in Traefik and the
manager reach every net, so a domain route (Traefik to an app's own port) works whatever net the app is on.

A host with an existing `stackhull` net at `10.11.12.0/24` and an Observe net at `10.89.0.0/24` allocates:

| Network | Purpose | IPv4 | IPv6 (`ula` mode) |
|---|---|---|---|
| `stackhull` | core: manager, Traefik | 10.11.12.0/24 | `fd10:11:12::/80` |
| `hull-observe` | the Observe stack | 10.89.0.0/24 | a random `/80` |
| `hull-<stack>` (each other stack) | one per stack | the next free `/24`s from the pool (`10.89.1.0/24`, `10.89.2.0/24`, …) | a random `/80` per net |
| `hull-custom` | custom apps | the same pool | a random `/80` |

A fresh host has no `hull-observe` yet, so its stack nets start at the first free candidate, `10.89.0.0/24`:
the exact subnets are whatever the pool and the host's existing routes give, and the doctor prints them.

These are Docker-internal ranges only. Each bridge gives the host one gateway address on its subnet
and nothing more; StackHull adds no interface, route or listener to the host. An existing host is moved onto
the stack networks by a one-time, health-gated job during the update that introduces them; see
[updates-and-backups.md](updates-and-backups.md#the-stack-network-migration).

## Apps by stack

Every installable app belongs to exactly one stack, and its home network is that stack's `hull-<stack>`:

| Stack | Apps | Network |
|---|---|---|
| Arr automation | bazarr, jackett, lidarr, maintainerr, profilarr, prowlarr, radarr, seerr, sonarr, whisparr | `hull-arr` |
| Media servers | audiobookshelf, clyde, jellyfin, mycelium, plex, stash, tautulli, threadfin, wizarr | `hull-media` |
| Downloads | autobrr, byparr, cleanuparr, crossseed, flaresolverr, qbittorrent, qui, sabnzbd, trawl | `hull-downloads` |
| Mail | snappymail, stalwart | `hull-mail` |
| Files and documents | immich, paperless, sftpgo | `hull-files` |
| Network | adguard, better-ccflare, wg-easy | `hull-network` |
| Remote access | betterdesk, chrome, cortendesk, firefox, rustdesk | `hull-remote` |
| Security | vaultwarden | `hull-security` |
| Management | code-server, heimdall, homepage, portainer | `hull-manage` |
| Observe | alloy, grafana, loki, ntfy, prometheus, uptime-kuma | `hull-observe` |

The Observe stack's `hull-observe` also carries the six download-pipeline exporters (see [The Observe network](#the-observe-network)). An app's stack is fixed by its definition; a StackHull update can move it, and the next redeploy puts it on the new network.

## What the isolation covers

The segmentation is **container to container only**. Host-published ports (`lan` binds) and Traefik
routes (`domain`) are unchanged: a container still reaches a published port through the host, and an
app still reaches another by DNS on a shared net. What closes is the flat lateral reach that one
bridge gave every app to every other app's internal ports (Vaultwarden, Stalwart, the Arrs).

- A container reaches its own stack's containers, the containers of any provider it is linked to
  while that link is active, and, if it is a VPN member, everything in the shared tunnel's namespace
  (see [VPN](#vpn)). Traefik and the manager reach every net.
- A container whose manifest names another app in `extra_hosts` joins that app's stack net for good
  (it is in the compose file, not tied to a link). Like a link join, that reach goes both ways and covers
  the whole stack. No shipped app does this, and custom apps cannot declare `extra_hosts`.
- IPv6 egress is NAT66 to the host's own address in `nat66` and `ula`, as on the core net. `routed`
  is the only mode that needs a delegated prefix.
- A `network_mode` of `host`, `none` or `container:` is untouched: those containers are not attached
  to a bridge at all. (The Docker API proxy is `none`; it has no net to join.)

## Temporary access for browsers and admin tools

After segmentation a browser or admin tool reaches other apps only by domain through Traefik. Some
tasks need raw internal access for a while — claiming Plex at `plex:32400` from a headless browser,
poking an app's internal API. A **timed grant** gives one installed tool live access to one app's
home network for a bounded time (1 minute to 24 hours; default one hour):

```
hull net grant firefox plex --for 1h     # firefox reaches every app on hull-media until 14:05
hull net grants                          # the active grants and their countdown
hull net revoke 3                        # or: hull net revoke firefox plex
```

The panel's Settings, Networks & ports page offers the same under "Temporary access". A grant connects the tool's
containers to the network with **no extra aliases** (it is a visitor: Docker still registers the
container's own name there, but none of the app's StackHull aliases), so the
whole stack on that network becomes reachable in both directions, not just the app you named. It never
changes compose, so a grant or revoke does not redeploy anything.

The join is removed at expiry or on revoke; a job runs every minute, and once at daemon startup so an
expiry that happened while the daemon was down cannot leave the join forever. Grants are refused for an
app still on the core network (nothing to bypass), for the edge and `hull-observe`, for a tool on the
shared VPN (its main has no network of its own), for a target on a network the shared tunnel joins (it
carries a VPN member, so joining it would expose every VPN member), for the edge as a tool, for a tool and an app that already share a network, and
outside the duration bounds. A second grant of the same tool to the same network extends the expiry,
never stacks. `hull doctor` lists active grants (`net.grants`, a warn while one is open) and fails if an
expired grant is still joined. Every grant, extension, revoke and expiry is recorded in the activity log
with the apps and the network — never an address.

Grants are admin-only, bounded and audited, but any installed app can be the tool (not just browsers), so
choose the tool deliberately: whatever runs in it can reach the whole granted network until expiry.

## Adding and removing

What each change does to the networks, to reach, and whether it needs a redeploy. "No" means it is
applied live: the join is added or dropped on a running container without re-rendering its compose.

| Operation | Effect on networks | Effect on reach | Redeploy? |
|---|---|---|---|
| Install an app | creates its `hull-<stack>` if missing; the app's containers join it, and `hull-observe` if the app declares that link (as the exporters do) | its own stack only, plus any provider it is linked to | n/a (it is the install) |
| Remove an app | its containers leave every net; `hull-<app>-vpn` is removed if nothing else uses it; the stack net stays for the rest | removed | no (other apps are untouched) |
| Add a link (same stack) | no new join: both are already on `hull-<stack>` | unchanged | no |
| Add a link (other stack) | the consumer's main container (only) live-joins the provider's `hull-<stack>`; the consumer's compose does not change | both ways across that whole stack net, for that one container | no |
| Turn off or remove a link | the consumer's main is live-disconnected from the provider's net (a core join stays until the migration's `_drop_core`) | removed | no |
| Timed grant (add, expire, revoke) | the tool live-joins the target's net with no aliases; the join is removed at expiry or revoke | the whole target stack, both ways, until expiry | no |
| Turn an app's VPN on | its main moves into `hull-vpn-gluetun`'s namespace; gluetun is re-rendered to join the member's nets, and its sidecars move to `hull-<app>-vpn` | members reach each other on localhost; others reach only the filtered ports | yes (the app and the tunnel) |
| Turn an app's VPN off | the reverse: it returns to its stack net and `hull-<app>-vpn` is removed | removed with the tunnel | yes |
| Set or clear a static address | no new net: the address is pinned on the app's home net | matters only to an `extra_hosts` entry that targets another app: that entry renders the target's static address, so the target must have one pinned | yes (an options change redeploys the app) |
| Add an `extra_hosts` target | the named container statically joins the target's stack net in the compose file | the whole target stack, both ways | yes (it is in the compose file) |
| Add a custom app | it joins `hull-custom`; it cannot declare links | `hull-custom` only | n/a (it is the install) |
| A StackHull update changes an app's stack | its home network becomes the new `hull-<stack>` at its next redeploy; until then `net.stack_networks` and `net.segmentation` report it | follows the new net | yes |
| Roll back the stack-network migration | every app returns to the core network; the stack joins are removed | back to the flat core network | yes |

`hull network show` lists the static addresses and host binds (`hull network ports` the latter); an app's
Overview shows the live addresses and networks it is on, and Settings → Shared VPN shows the members.
`hull doctor` reports the result with `net.stack_networks`, `net.segmentation`, `net.grants`, `vpn.trust_zone`
and `vpn.port_filter`.

## Static addresses

Addresses are **dynamic by default**: Docker gives each container an address from its net's lower-half
pool, and names (Docker DNS plus the StackHull aliases) carry reach, so nothing depends on an address. A static
address matters only when an `extra_hosts` entry targets another app: that entry is rendered from the
target app's static address, so the target must have one pinned. An `extra_hosts` target is an app id or
`gateway` (a literal IP is refused, and `gateway` needs no pin), and no shipped app declares one today, so
most hosts never set a static address.

Pin one through the app option `network.static_v4`/`network.static_v6` (the CLI writes those), and
clear it with `none`. A pinned address comes from the upper half of the net's subnet, and conflicts are
refused. `auto` instead asks StackHull to pick and keep a stable address for you; nothing moves it on a
redeploy.

```
hull network set-ip sonarr --v4 10.89.1.200     # pin a v4 on sonarr's stack net
hull network set-ip sonarr --v6 none            # clear its pinned v6
hull network show                               # every pinned address
```

The panel offers the same in app detail, Network.

## Host ports

An app that is published on the LAN (`lan` exposure) gets host ports. They are bound per family
(`0.0.0.0` and/or `[::]`, or specific host addresses). The allocator checks recorded ports, live
Docker and host listeners. A port is never changed behind your back, with one exception: when a **new**
install's web port is already taken (two apps that both serve on 8080, say), StackHull takes the next free
port instead, records it as that app's bind and says so in the install log (D48). Only the web port moves:
a port a manifest fixes (a torrent peer port, RustDesk's range) keeps failing with the hint. An installed app and
any port you set yourself are never moved, and a retried first install picks again. A moved web port is published
on the LAN only: if the app later goes to a domain or `internal`, the port is dropped (nothing is published past
SSO), and it comes back, the same number, if the app returns to `lan`. The Open links and the Address control show
the moved port.

```
hull network ports                       # every host bind
hull network ports --check 8080/tcp      # is it free? suggests one if not
hull network bind sonarr 8989/tcp --host-port 18989 --family both
hull network bind sonarr 8989/tcp --remove
```

Apps published on a domain go through the built-in Traefik on ports 80 and 443 instead, and get no
host port of their own. An `internal` app publishes no host port at all (D52); see
[security.md](security.md#publishing-apps).

### The publish address

By default a `lan` or `domain` host port binds the wildcard (`0.0.0.0` and `::`). Set
`network.publish_ip_v4` and/or `network.publish_ip_v6` (Settings, Networks & ports via
`PUT /api/settings/network`, for example `{"publish_ip_v4": "192.168.1.5"}`) and every bind that names no host
IP of its own uses that address instead. A bind with its own `host_ip_v4`/`host_ip_v6` keeps it, and a family
with no publish address stays on its wildcard. The address applies to app ports without a router forward. The
edge (80/443 and Traefik's TCP entrypoints such as the mail ports) and forward-declared ports (for example AdGuard's
DNS-over-TLS) stay on the wildcard, because the router forward targets them and the forward check and the DNS
A-record proof read them. Rules:

- A v6 publish address needs IPv6: with `v6_mode: off` the setting is refused, naming `publish_ip_v6`; clear the
  address before turning IPv6 off. StackHull does not check that the host holds the address (the settings load without a
  host); only the deploy fails, when Docker cannot bind it (the redeploy or update of that app fails).
- The first-install port pick (D48) probes the publish address for an app port without a router forward; a
  forward-declared web port probes the wildcard, because that is where it binds.
- Setting an address rewrites no stored bind. An installed app moves to it on its next redeploy; until then
  `hull doctor` lists it under `wildcard` in `net.wildcard_published`. Setting or changing an address also marks the
  shared-VPN members with a published port the address applies to as pending, so redeploy those members (and anything the check lists): until
  then their updates are refused with "redeploy <app> first: its shared-VPN change is pending".

### Peer ports on the shared VPN

A `p2p` port (qBittorrent's 42069 is the shipped case) is never published on the host while the app runs on the
shared VPN: peers reach it through the tunnel's forwarded port, not the host's real address. Provider port
forwarding is opt-in: turn on `port_forwarding` in the shared VPN settings (`PUT /api/vpn`). It works only with
gluetun's forwarding providers: Private Internet Access, ProtonVPN, PrivateVPN and Perfect Privacy; `custom`
and every other provider are refused when you save. StackHull then sets qBittorrent's listen port to the provider's
forwarded port, follows it when the provider changes it (the VPN self-heal tick, about every two minutes, re-reads
it) and `hull doctor` (`vpn.port_forward`) compares the actual listen port with the forwarded one. If you change
qBittorrent's WebUI password, redeploy the tunnel afterwards: its `.env` keeps the old credentials until it
re-renders.

With a `custom` provider gluetun cannot negotiate a port, so the provider's static forwarding rule decides it:
set qBittorrent's **Torrent listen port** to the port the provider forwards to your tunnel address. The tunnel
opens exactly that setting's value on its own interface (every VPN-routed app's `p2p` ports, never a host bind),
and changing the setting recreates the tunnel on the member's next redeploy, closing the old port. Nothing here
assumes a number: a different installation with a different rule sets a different value.

A named provider outside that forwarding list gets no static list either: gluetun cannot confirm a port for
it, so inbound peers need one of the four forwarding providers above, or `custom` with the setting matched to
the provider's rule. Changing a member's listen port marks its shared-VPN state pending until the member is
redeployed: until then its updates are refused with "redeploy <app> first: its shared-VPN change is pending".

## Mail listeners (Stalwart)

StackHull manages six listeners on Stalwart, the same on both generations: 25 (SMTP), 465 (SMTPS), 587 (submission),
143 (IMAP, STARTTLS), 993 (IMAPS) and 8080 (HTTP, management, bridge only). On generation 1 they are
`x:NetworkListener` objects that StackHull creates and reconciles over JMAP instead of `server.listener.*` keys in
`config.toml`; the PROXY-protocol trusted networks and the forwarded-for hops are set the same way. Forwards and
the edge's TCP passthrough on 465 and 993 do not change with the generation.

## Raw TCP routes

Some apps ask for a **raw TCP route**: a whole port served by the edge instead of a `https://` host. It is
opt-in per host in **Settings → Domain → Raw TCP routes** (`edge.raw_tcp`, off by default), and an app
declares the route in its definition; the bundled Plex app declares one on 32400 (Plex's own client port). A
raw route exists only while the app is exposed on the **domain**: on `lan` the app's direct host port is the
path, and on `internal` nothing is published.

What a raw route does and does not do:

- Traefik listens on the route's **own entrypoint** and port (Plex: `plex-direct` on 32400) and forwards the
  raw bytes to the app's container port. One entrypoint per route: a catch-all TLS route cannot share a port
  with a route that is matched by name.
- **No StackHull sign-in.** The route carries no HTTP, so there is no forwardAuth and no panel check. The app's
  own login is the only gate, which is why an app that declares a raw route must have its own login
  (`own_login: true`).
- **No TLS termination by us.** Traefik forwards the raw byte stream to the app, so Plex answers with its
  own certificate (its `plex.direct` chain or the StackHull certificate for `plex.<domain>`) and native
  clients keep direct play instead of falling back to the relay; nothing on the route inspects the
  protocol. A plain `http://` request on the same port also works, because Plex reads the protocol from
  the first bytes.
- The port must be **forwarded at your router**, like any other published non-web port; `hull forwards list`
  checks it and `hull forwards confirm <id>` marks one you tested by hand.
- Every client arrives from the Traefik container's address, not its own (the app sees no client address and
  there is no PROXY protocol): Plex classifies all of them as LAN. Do not rely on Plex's "allowed without
  authentication" network list for anything you care about.
- The route's port may not collide with the panel's HTTP or HTTPS port, Traefik's ping port, another TCP
  entrypoint, or another app's raw port. An operator entry in `edge.tcp_entrypoints` named after the route
  (`plex-direct`) overrides the port the app declares.

Plex's direct host port (64209 at install) keeps working while the raw route runs in parallel, so you can test
32400 before anything changes. Once it is confirmed, remove the direct port with `hull network bind plex 32400/tcp
--remove` (or on the app's Settings → Network tab); turning `edge.raw_tcp` off closes the raw port again and
leaves the direct one as it was. `hull doctor` reports `edge.raw_tcp` (warn) while the direct port is still there
and (fail) when the entrypoint, router or Traefik's publish is missing. Only the single client port is routed:
Plex's Companion (8324), DLNA (32469), GDM discovery (32410-32414/udp), SSDP (1900) and mDNS (5353) are not.

## Port forwards

A published non-web port (DoT/DoQ, SFTP, mail, a relay) needs a forward at your router. StackHull checks each one
every 6 hours (`hull schedule run net.forward_check` runs it now) and shows a matrix per port:

```
$ hull forwards list
adguard:853/udp  verified
  v4  tunnel: verified (arrival)   hairpin: verified (arrival)
  v6  tunnel: no_vantage (tunnel_no_v6)   hairpin: verified (arrival)
```

- `tunnel` sends from the VPN tunnel (the full path from the internet); `hairpin` sends from the host to its
  own public address (IPv4) or through the IPv6 gateway (IPv6), which proves the router's forward but not the
  ISP's edge.
- `arrival` means StackHull saw its own test packet arrive on the host's uplink, so a port whose app never answers
  can be proven too. This needs Linux and root (`CAP_NET_RAW`); without it the cell says why.
- With no live sender, StackHull checks the host itself: `config_ok` (listening on a public address, no firewall drop)
  or `config_bad` with the reason. This is never `verified`. A `config_bad` port needs a fix on the host
  (the listener or the host firewall), not at the router.
- A port is `verified` when every family it is published on has a verified cell. `hull forwards confirm <id>`
  marks a port you checked by hand; `hull forwards list --json` gives the same matrix as data.

## Extra networks

An app can be attached to a macvlan, ipvlan or extra bridge network **in addition to** the bridge,
never instead of it, for example to give it its own address on the LAN.

```
hull network extra add lan --driver macvlan --parent eth0 --v4-subnet 192.168.1.0/24 --v4-gateway 192.168.1.1 --v4-ip-range 192.168.1.240/28
hull network attach plex lan --v4 auto --gw-priority 10
hull network detach plex lan
hull network extra rm lan --detach
```

`--gw-priority` picks which network carries the container's default route. A static IPv6 on macvlan
breaks when the ISP rotates the prefix; the panel warns about it.

An extra network's subnet must not overlap the default network, another extra network, a stack network, a VPN
sidecar network, a Docker network or a host route. It may sit inside a `network.ipam_exclude` range: you chose it on
purpose.

## Subnet allocation

Every subnet StackHull picks (the default network at setup, the stack networks, a VPN app's sidecar network, `hull-observe`)
comes from one allocator, in the `10.89.0.0/16` to `10.99.0.0/16` pool for IPv4. It runs in one database
transaction and avoids: the host's routes and interfaces, every Docker network, every stored stack and sidecar
subnet, the default and extra networks, and `network.ipam_exclude`. A network that already exists is never moved.
`hull doctor` (`net.stack_networks`) warns when two stored subnets overlap, when one sits inside an excluded range, or
when a network's gateway or driver differs from its stored row.

## Keeping StackHull off a remote LAN

The host only avoids ranges it can see: routes, interfaces and Docker networks. A LAN behind a VPN peer or a
site-to-site link has no route on the host, so StackHull could pick a subnet inside it. List such ranges in Settings,
Networks & ports, "Keep StackHull off these ranges" (one CIDR per line), or `network.ipam_exclude` in the settings. Rules: at most 32
entries, no duplicates, no host bits set, and nothing wider than /8 (IPv4) or /32 (IPv6). It only steers new picks;
a network that exists keeps its subnet. If the list leaves no free /24 the pick fails with a message naming it.

## The Observe network

Loki, Prometheus and Alloy have no login of their own, so they must not sit where every app can reach them.
Each defaults to the domain behind the StackHull sign-in, or internal on request; they never take a LAN port.
`hull-observe` is the Observe stack's own bridge under the per-stack model (created and addressed like every
other stack net, following `network.v6_mode`):

| App | Networks |
|---|---|
| Loki, Alloy | `hull-observe` (their stack net) |
| Prometheus | `hull-observe` (its stack net) |
| Grafana, ntfy, Uptime Kuma, Homepage | `hull-observe` (their stack net) |
| Traefik | every stack net, `hull-observe` included (Prometheus scrapes its metrics port 8082; only loopback, the core gateways and the `hull-observe` subnets may read `:8082`, a stack-net source is refused) |
| `<app>-exporter` (Sonarr, Radarr, Lidarr, Prowlarr, SABnzbd, qBittorrent) | its app's stack net + `hull-observe` |

StackHull keeps Traefik's subnets in qBittorrent's trusted reverse-proxy list on every configure (so its login ban hits
the real client, not Traefik); entries the operator added are preserved.

No app keeps a core-net attachment for Traefik's sake: Traefik joins `hull-observe` itself, so a
`domain`-exposed Prometheus or Alloy is reached through the stack net.

A media app, a custom app or any app in another stack cannot resolve `loki`, `prometheus` or `alloy`, and
cannot connect to their addresses, unless it holds an active link to one of them (a consumer joins a provider's
stack net while the link is active).

The six exporters are sidecars of their apps, and the only sidecars that may join `hull-observe` (an allowlisted pair
of app and sidecar, never a custom app). Each is on its app's stack net to reach the app by name and port (through the
shared VPN's alias when the app is routed), and on `hull-observe` so Prometheus reaches it. An exporter is never in the
app's VPN namespace, publishes no port and gets no route. It is attached the same way whether or not its app uses
the VPN.

- **StackHull makes the network.** It is created on the first install or redeploy of an Observe app: a bridge following
  `network.v6_mode`, with the labels `io.stackhull.managed=true` and
  `io.stackhull.network=stack:observe`, its IPv4 `/24` from the same 10.89–10.99 pool as every stack net
  and, when the host has IPv6, one random `/80`, recorded with its subnets like the others. Nothing on it keeps
  a static address unless you pin one. It is
  removed with the last Observe app, unless something StackHull did not put there is still attached. Because a Docker
  network's subnets cannot change in place, the upgrade that introduces stack networks recreates the existing
  IPv4-only `hull-observe`: its members are stopped, the network is removed and created again from its stored
  subnets, and the members are re-upped and health-gated. The rollback recreates it IPv4-only.
- **A network of the same name that StackHull did not make** stops the install, with a message: StackHull never adopts or
  removes it. Remove or rename it.
- **What stays open.** Fourteen containers can still reach Loki, Prometheus and Alloy: the seven Observe apps,
  Traefik (Prometheus scrapes it) and the six exporters. The network is not `internal`, so a container on it keeps
  its outbound access, Loki included. The host itself reaches every container, as before.
- **What an exporter exposes.** An exporter's `/metrics` is open to any container on its app's stack net, because
  it is on that network to reach the app: another container in the same stack can read an Arr's library and history
  counts and health issues, SABnzbd's speed and queue length, and qBittorrent's transfer rates and torrent states.
  Reading `/metrics`
  needs no credential; the one an exporter holds stays in its own environment. See [security.md](security.md#documented-exceptions).
- **The doctor** checks every stack net with `net.stack_networks`: it fails when a net is missing, is not StackHull's,
  holds a container that is not a member, a member is not on it, or a consumer is on a provider net with no
  active link; the hint is `hull redeploy <app>`. When the app has **not been redeployed since a StackHull update** that
  changed its definition (`apps.pending_redeploy` lists it), the same problem is a warn, "not redeployed since
  the update", because the redeploy is the fix and an update never does it for you. It warns when a net is left
  with no member (`docker network rm hull-<stack>`). `net.segmentation` reports the migration itself (below).

## VPN

Apps that support it can run behind a WireGuard or OpenVPN tunnel (gluetun), with a kill switch: if
the tunnel is down, the app has no network beyond the bridge and the LAN subnets you list.

There is one tunnel (`hull-vpn`), configured once in Settings, Shared VPN. An app joins it when you turn its VPN
on and leaves when you turn it off. Turning it on is refused while the tunnel is not set up, when the
app has a static address, or when its ports clash with another member's. To fix a clash, use the app's
alternate port or turn one app's VPN off.

Turn it on in app detail, VPN. The app's ports, name and LAN access move to the tunnel, so other
apps still reach it by name. A few apps cannot use a VPN (traefik, sftpgo, wg-easy, stalwart,
adguard, betterdesk); the panel shows why.

- The tunnel joins exactly the stack networks its members need, and only those: a VPN member's
  container runs in the tunnel's namespace, so its endpoints are the tunnel's. Members share one trust
  zone: they reach each other on localhost, and `hull doctor` warns (`vpn.trust_zone`) while your VPN
  members span stacks. Other apps reach only a filtered set of ports (below).

- **Port filter.** gluetun itself accepts every port from every network it joins, so StackHull writes
  `stacks/vpn/files/post-rules.txt` and mounts it read-only at `/iptables/post-rules.txt`. The networks
  are the core network, every stack network a member joins, and each member's own internal sidecar
  network (`hull-<app>-vpn`, where its helpers such as paperless's gotenberg and tika live): on each one
  only the TCP ports of the members that use it are open (IPv4 and IPv6), and the rest of that subnet is
  dropped. A sidecar network therefore carries its own member's ports and no other member's. On core the
  ports are every member's, so the edge, host-published ports and not-yet-segmented apps keep working;
  gluetun's control port (8000, moved to 18000 when a member holds 8000 or 9999 — gluetun's two
  reserved listeners) is listed for the documented
  operator access even though it binds `127.0.0.1` only today. An IPv4-only tunnel gets no IPv6 rules. Rules match the network's subnet, never an
  interface name, and apply only to new connections, so the members' own replies are unaffected. The
  allowed ports are `ACCEPT`ed on their subnet and the rest of it is `DROP`ped; the verdict is never
  `RETURN`, because these rules sit in gluetun's INPUT chain whose policy is `DROP`. gluetun runs the
  file once per process start (a VPN reconnect does not re-run it; a container restart does). The file
  is part of the `hull-vpn` render hash: a change re-creates gluetun on the next `vpn.redeploy`. `hull doctor`
  checks it (`vpn.port_filter`): the running tunnel must have a rule for every network it joined — no
  rule, a subnet the network no longer has, a network address family the filter lacks, a DROP missing
  after the allowed ports, an older `RETURN`-based filter, or a missing member port all fail it
  ("restart hull-vpn"); a missing mount is a warning.

- An app's helper containers (paperless's gotenberg, tika and redis, trawl's redis) get no direct route
  to the internet or the host's DNS while it runs behind the tunnel. They sit on a
  per-app internal Docker network, `hull-<app>-vpn`, which has no gateway and no NAT; the app reaches
  them by their usual names. Its subnets are picked from the same pool as the StackHull network and kept.
  Remove the app, or turn its VPN off, and the network goes with it.
- `/dev/net/tun` must exist on the host (`vpn.tun`).
- After the tunnel is recreated, its apps are restarted so they join the new namespace; the doctor
  reports any left behind (`vpn.namespace_stale`).
- A failed join fails closed. If joining the shared VPN fails and the app's old container was not in a
  tunnel, StackHull leaves it stopped (the log and activity say so) instead of starting it on the plain
  network; starting the app recreates it on the VPN. A start never reuses a VPN app's old plain
  container. The doctor fails while a VPN app runs outside a tunnel and warns while a failed join holds
  one stopped (`vpn.applied`); the panel marks the app "VPN not applied".
- StackHull looks every two minutes for an app that runs outside the tunnel although its VPN is on. It stops
  such an app, sends one message and shows it under Needs attention. The app stays stopped, and a start or a
  restart is refused, until you redeploy it: only a redeploy builds the container from the present settings. An
  app whose VPN you just turned on or off and did not redeploy yet is left alone.
- When the tunnel is not healthy after a boot, its apps stay stopped and one message names them. They start
  again by themselves once the tunnel is healthy.
- One namespace has one set of ports, 127.0.0.1 included. After an app joins, installs or updates on
  the tunnel, StackHull reads the namespace's live listeners; a port that two members hold, or that a
  member lost to another, fails the job (an update is rolled back), and the doctor reports it
  (`vpn.listeners`).
- A provider that hands out an IPv6 address but drops IPv6 stalls apps that try IPv6 first; the
  doctor reports it (`vpn.ipv6`) with the fix.
- A WireGuard tunnel needs an IPv4 address. A list of WireGuard addresses with only IPv6 ones is refused
  on save (`vpn.wireguard_addresses`), because gluetun's health check dials over IPv4 and such a tunnel
  never turns healthy. IPv4-only and dual-stack lists are fine.
- On a host with IPv6 off (`network.v6_mode: off`) a WireGuard list with an IPv6 address is refused on save:
  remove the IPv6 address, and the tunnel blocks IPv6. Settings saved before IPv6 was turned off stay readable;
  a redeploy with new settings refuses them, and the doctor names them (`vpn.ipv6`).
- When you change the tunnel's settings and redeploy it (Settings, Shared VPN) but the new tunnel does not turn
  healthy, the redeploy fails and the previous settings run again. Its log says so, and the new settings
  stay saved but not running (pending). The doctor warns (`vpn.pending`) until a redeploy with corrected
  settings succeeds, or you put the previous settings back. While settings are pending, `hull vpn verify`
  and `vpn.ipv6` judge the tunnel that is running (the address families in its `WIREGUARD_ADDRESSES`),
  not the saved settings; they use the saved settings only when the running tunnel cannot be read.
- A new tunnel with an IPv6 address is checked for IPv6 before any app moves onto it: when you change
  the tunnel's settings (for example its WireGuard addresses to `192.0.2.2/32, 2001:db8::7/128`) or the
  first app joins, StackHull connects over both families through the new tunnel (up to 3 tries, about 20 s).
  When IPv4 connects and IPv6 does not, the redeploy fails with "the new tunnel's IPv6 does not route:
  fix its IPv6 address or remove it, then redeploy. The previous tunnel keeps running." The previous
  settings run again, the new ones stay pending (`vpn.pending`), and no app was moved. A join to an
  unchanged tunnel is not checked, and a check that cannot run only logs a warning (`vpn.ipv6` still
  reports a later drop).
- A port other than web traffic (for example a torrent listening port) needs the provider's port
  forwarding.

### What the tunnel joins, and who can join

`hull-vpn-gluetun` (the Compose project is `hull-vpn`) has no bridge of its own. It joins the core network,
each member's `hull-<stack>`, and each member's internal `hull-<app>-vpn`. In the tunnel's namespace every
member listens on the same ports, so the port filter opens, per network, only the ports of the members
that network carries:

| Network gluetun joins | Ports open on its subnet |
|---|---|
| core `stackhull` | every member's published ports, plus gluetun's control port 8000 (18000 when a member holds 8000 or 9999); this keeps the edge, host-published ports and not-yet-segmented apps working |
| a member's `hull-<stack>` | only the ports of the members on that stack |
| a member's `hull-<app>-vpn` | only that member's ports (its helpers use it) |
| any other port on those subnets | dropped |

The members share one namespace, so they reach each other on localhost whatever stack they are in: that
is the trust zone, and `hull doctor` warns (`vpn.trust_zone`) while your members span stacks. For example,
qBittorrent and Chrome on the VPN can open each other, qBittorrent reaching Chrome's web port on
`127.0.0.1:3001` (derived from the code, not measured). The port filter above covers connections *into*
the tunnel only: a member can still connect out to any port of any container on a network the tunnel
joined. See [security.md](security.md#network-isolation) for the
boundary; whether to tighten it was an operator decision, taken 2026-12-06: today's behaviour is
documented and accepted. An
IPv4-only tunnel gets no IPv6 rules and IPv6 is off inside its namespace; an IPv6-only tunnel is
refused. `hull doctor` checks the live filter (`vpn.port_filter`).

These apps can run behind the VPN (their manifest marks them `vpn`):

| VPN-capable (`vpn` capability) | Not VPN-capable |
|---|---|
| `autobrr`, `bazarr`, `byparr`, `chrome`, `code-server`, `crossseed`, `firefox`, `flaresolverr`, `heimdall`, `jackett`, `jellyfin`, `lidarr`, `maintainerr`, `paperless`, `plex`, `portainer`, `profilarr`, `prowlarr`, `qbittorrent`, `radarr`, `seerr`, `snappymail`, `sonarr`, `stash`, `tautulli`, `threadfin`, `trawl`, `vaultwarden`, `whisparr`, `wizarr` | `adguard`, `alloy`, `audiobookshelf`, `better-ccflare`, `betterdesk`, `cleanuparr`, `clyde`, `cortendesk`, `grafana`, `homepage`, `immich`, `loki`, `mycelium`, `ntfy`, `prometheus`, `qui`, `rustdesk`, `sabnzbd`, `sftpgo`, `stalwart`, `uptime-kuma`, `wg-easy` |

The right column is refused when you try. Seven of them carry an explicit reason in the app (AdGuard is
the LAN's DNS server, Stalwart needs a clean sending IP on port 25, WG-Easy is itself a VPN server, SFTPGo
and the three remote-desktop servers need their clients to connect straight to their ports); the rest simply
have no tunnel support. SABnzbd is in the right column: it listens on 8080 like qBittorrent, and one
namespace has one 8080, so it never runs behind the tunnel.

Turn the VPN on or off in app detail, VPN (the panel); the CLI has `hull vpn verify` but no toggle.
Turning it on is refused while the tunnel is not set up, when the app has a static address, or when its
ports clash with another member's. Settings → Shared VPN lists the members, and an app's Overview shows
the networks and addresses it is on.

### Upgrading from a per-app tunnel

Older releases could give an app its own tunnel. That mode is gone. After the upgrade:
- an app that had one is a member of the shared tunnel, and its old settings are kept unused;
- there is no outage at the upgrade: the app keeps running in its old own tunnel until you redeploy it
  (`hull redeploy <app>`). Set the shared tunnel up first (Settings, Shared VPN), because the redeploy fails without
  it. Until the app has joined, its start, restore and secret rotation are refused, a link sync skips its
  restart and keeps the link pending (it syncs again once the join's health gate passed), and `hull doctor`
  lists it (`vpn.pending_join`);
- the redeploy stops the app, then its old `hull-<app>-gluetun`, and joins it to the shared tunnel. If the join
  fails before the app's own `up`, the app goes back onto its old tunnel (or stays stopped when that tunnel is
  not healthy). Once the app's `up` has run there is no way back: that `up` removes the old container (it is
  in no compose file of the app any more), and a failure from then on leaves the app on the shared tunnel,
  fail closed. Otherwise the old container is removed once the app has passed its health gate, or when the
  app is removed; a stop only stops it;
- its old settings and `<app>.vpn_*` credentials are kept and unused, and `hull doctor` lists such apps
  (`vpn.legacy_own`). To delete both for one app, send `PUT /api/apps/<app>/options` with
  `{"vpn": {"legacy_own": null}}`.

### After a reboot

Apps on the VPN join `hull-vpn-gluetun` from another Compose project, so Compose cannot order them; Docker starts the
tunnel first, and StackHull puts the rest right. When the manager starts it queues the job `vpn.boot_check`
(in the background; the panel never waits for it). The job waits for `hull-vpn-gluetun` to be healthy
(up to 5 minutes). If the tunnel is not healthy by then, it stops every running shared member and
records `vpn.boot_tunnel_down`; the apps stay wanted-running; start them once the tunnel is healthy (`hull start <app>`). If it is
healthy, it recreates each wanted member that is stopped, on a replaced namespace, or outside a tunnel.
An upgraded app that has not joined yet and still runs in its own old tunnel is left alone.
Either way one `vpn.boot_check` entry in the activity log says what it did.

### Self-heal between reboots

Every two minutes StackHull makes one inline check of the shared VPN, without a job of its own. When a
member that should be running is stopped while the tunnel runs, or sits in a namespace the tunnel no
longer has (the gluetun container was recreated), the watch queues the same `vpn.boot_check` job that
startup uses, as the system actor, and records a `vpn.self_heal` activity entry naming the stuck
members. It does nothing while no app uses the shared VPN or while the tunnel is unhealthy or still starting; a
mount-held member, a member busy with its own job, and a tick during a backup, a `vpn.boot_check` or
a `vpn.redeploy` are left alone. It submits at most once every ten minutes, and after three attempts
that do not clear a member it stops for that member and records `vpn.self_heal_gave_up`; a member seen
healthy again, or a recreated tunnel container, re-arms it.

## Leak protection

Guarantees, checked at any time with `hull vpn verify` (and the cheap subset by the doctor,
`vpn.egress`):

- The main container lives in the tunnel's network namespace; its routes leave through the tunnel device.
- Fail closed: with the tunnel down, gluetun's firewall drops traffic and the app has no other way out.
- A shared-VPN join that fails leaves the app stopped, on the shared tunnel, or (an upgraded per-app tunnel
  app whose join failed before its `up`) back on its own old tunnel, never on the plain network.
- IPv6 is dropped on an IPv4-only tunnel. An IPv6-only tunnel is refused.
- DNS goes through gluetun (the namespace resolver is gluetun's, never Docker's or the host's).
- Sidecars of a VPN app sit on an internal-only network with no default route.
  A host upgraded from a release before this one keeps its existing sidecars on the default network until
  the app is redeployed (`hull redeploy <app>`); until then `hull vpn verify` and the doctor (`vpn.egress`, which
  checks each sidecar's default routes but not its direct connect) fail that app's sidecar rows.
- The doctor (`vpn.applied`) fails for an app that runs outside a tunnel, and after a reboot the
  `vpn.boot_check` job brings shared members back only onto a healthy tunnel.

`hull vpn verify` prints an app by check table (applied, route, bypass, dns, public-ip, sidecars) and
exits 1 on any failure. It prints no addresses; the tunnel's public IP is reported as present yes/no.
The bypass connect needs a target: gluetun's own health target when it sets one, else
`hull vpn verify --target host:port` (in the panel: Settings, Shared VPN, Check for leaks with your own test
address); without one that check is skipped.

Accepted caveats:

- Every VPN member shares one namespace, so the members reach each other on localhost, whatever stack they are in
  (`hull doctor` warns with `vpn.trust_zone` while your members span stacks). A container outside the tunnel reaches
  only the members' listed ports, and on a stack network only those of the members on that stack (see the table above).
- An operator `lan_subnets` entry skips the tunnel by design. IPv4 entries must be RFC 1918 (`/16` or longer);
  IPv6 entries must be RFC 4193 unique-local (`fd00::/8`, `/48` or longer), and a global IPv6 prefix is refused.
  A **newly added** entry that contains the StackHull network needs confirmation (the 409
  `guardrail_confirmation_required`, acknowledged as `vpn.lan_subnets`), while one that contains only the host's
  default gateway — IPv4 or IPv6 — is still a warning.
- Portainer controls Docker: containers it starts are not on the VPN.

## External routes

An external route publishes a backend that is not a StackHull app (a router UI, a hypervisor UI, a NAS) on
`https://<host>.<domain>` through the built-in Traefik. It needs `edge.domain`; without it a route is kept
but not served (`pending`).

```
sudo hull routes add nas http://192.0.2.5:5000
sudo hull routes add pve https://192.0.2.6:8006 --no-tls-verify
sudo hull routes set nas --disable
sudo hull routes list
sudo hull routes remove nas
```

- The host is one DNS label. It must not be the panel's host, an installed app's host or another route's
  host; installing an app whose host is a route's host is refused until the route is removed.
- The backend is `http(s)://host[:port]` with no path. Loopback, link-local, unspecified, multicast, broadcast
  and reserved addresses (also wrapped in NAT64 or 6to4), `localhost` names and numeric-looking names
  are refused. `--no-tls-verify` accepts an https backend's self-signed certificate.
- A new route asks for the StackHull login first (`--auth sso`, the default). `--auth none` publishes the backend
  to the internet with only its own login; it needs a recent re-auth in the panel, and `hull doctor` warns
  (`edge.external_routes`) while such a route is enabled.
- The default certificate covers every enabled route's host that is served (no conflict, still valid).
- An install can take over a route's host (`hull install <app> --take-over-route <host>`). For 7 days
  `hull app takeover-undo <app>` removes the app, keeps its data and puts the route back;
  `GET /api/apps/<app>/takeover` says whether that is possible, until when, and why not. It is refused while another
  job of the app or a migration runs.
- Editing a route the migration imported makes it yours: a migration rollback no longer removes it.
- A migration from v1 imports v1 Traefik's file-provider routes it can map, with `--auth none` as in v1; see
  [migration-from-v1.md](migration-from-v1.md).

### Import and export

`hull routes import FILE` (or Settings > External routes, or `POST /api/edge/external-routes/import`) adds
many routes at once. It shows a preview first (`create`, `update`, `unchanged`, `skip` with the reason, or
`conflict` with the owner of the host) and writes nothing until you confirm; the write needs a recent re-auth
and queues one edge apply. Every route goes through the same checks as `hull routes add`. Existing routes are
skipped unless you pass `--update-existing`. The file is at most 256 KiB and 500 routes. `hull routes export`
writes the current routes in the first format below, and importing that file back reports every stored route
as `unchanged`; a stored route whose host now conflicts with the panel, an app or a group shows `conflict`,
and stored data that is no longer valid shows `skip` with the reason.

```yaml
# StackHull routes file (version: 1)
version: 1
routes:
  - host: nas                        # one label under edge.domain
    backend_url: http://192.0.2.5:5000
    tls_verify: true                 # optional, default true
    auth: sso                        # optional, sso (default) or none
    enabled: true                    # optional, default true
```

```yaml
# Traefik dynamic file
http:
  routers:
    nas:
      rule: Host(`nas.example.com`)
      service: nas
  services:
    nas:
      loadBalancer:
        servers:
          - url: http://192.0.2.5:5000
```

A Traefik file is mapped route by route; its routes default to `auth: sso`. Traefik middlewares, paths,
TLS options and `{{ env }}` templates are not carried: a router that depends on them is skipped with a
reason. The edge only serves routes StackHull writes, so a Traefik file is never copied into it as it is.

### The panel behind a reverse proxy

A site without a domain of its own (an observe hub, or any second site) can reach its panel through the edge of
the site that has one. StackHull has this built in: **remote access** (`edge.remote_access`, off by default).

#### Remote access (built in)

On the site to reach (this host, LAN address `192.168.1.20`; the edge site connects from `192.168.1.1`):

```
hull edge remote-access enable --from 192.168.1.1 --host hub.example.com
```

StackHull then also listens on `192.168.1.20:9444` (`--bind` and `--port` choose others; without `--bind` it
uses the host's primary LAN address, the source address of its default route, and prints it; a public address is
never picked). The bind and edge addresses must be private (RFC 1918 or `100.64.0.0/10`); a public one is refused
unless `--allow-public` (`allow_public`) is given, and `hull doctor` then warns. That listener:

- accepts connections **only** from the `--from` addresses (`edge.remote_access.allow`); any other peer is
  dropped before a byte of HTTP is read, and an empty list drops everyone;
- answers only the panel's host names (`<panel_host>.<domain>` and `edge.panel_hosts`, where `--host` adds the
  name) and the observe ingest host names (`observe.ingest_hosts`, ingest paths only); any other `Host` gets a 400;
- treats the edge like a trusted panel proxy **on this listener only** (the same address reaching the manager
  any other way is not trusted, and nothing is added to `edge.panel_proxies`): the client address is the last
  `X-Forwarded-For` entry the edge sent when it is an IP address (else the edge's own address);
  `X-Forwarded-Proto: https` is set; `Host`, `X-Forwarded-Host` and `X-Forwarded-Port` keep the edge's port
  when it is not 443 (an edge on `https_port` 8443), so the same-origin check, WebSockets and HSTS work as on
  the site's own domain. Removing an address from `allow`, or turning remote access off, also ends that
  edge's open event streams and WebSockets;
- serves the whole panel, server-sent events and WebSockets, and the observe ingest paths, with no extra hop.

`hull edge remote-access status` shows whether it is listening and prints the line to run **on the edge site**:

```
hull routes add hub http://192.168.1.20:9444 --auth sso   # serves hub.example.com on an edge site whose domain is example.com
```

An edge route is one label under the edge site's own `edge.domain`, so the line names the domain it assumes.

`--auth sso` keeps the edge site's StackHull login in front; the remote panel still asks for its own sign-in.
The panel's own session cookies pass the edge (only the edge's domain-wide `hull_sso` is removed), and a panel
reached this way never sets or clears `hull_sso`, so it cannot sign you out of the edge site. The edge site must
run the same StackHull release (2.1.0 or newer): an older edge strips every `hull_*` cookie, so the remote
panel's login never sticks and sends you back to its sign-in page (nothing leaks; upgrade the edge site).

Trust is by address: every process and container on the edge host that connects from an `allow` address is
trusted as the edge proxy, so its forwarded client address is believed. Keep `allow` to dedicated edge hosts;
the panel's own login (and TOTP) still applies to every request. The local token, the metrics scrape token and
the detailed health answer are never accepted through this listener.
`hull edge remote-access disable` closes the listener (the settings are kept). The panel has the same controls in
**Settings → Remote access**: the on/off switch, the listen address (filled in from the host's primary
LAN address), the port, the edge addresses and **Allow public addresses**, the live listening state with the reason when
it is not up, and the `hull routes add` line to copy for the edge site. The names it serves come from **Panel hosts**
under **Settings → Domain**. The setting is also editable with
`PUT /api/settings/edge` (`remote_access`: `enabled`, `bind`, `port`, `allow`, `allow_public`; changing it from a
browser session asks for your password again like the panel proxies, and each change is an `edge.remote_access`
row in the activity log with the old and new values), and `GET /api/edge/remote-access` reports
`bound`, `error`, `suggested_bind` and `route_hints`. The bind address must be a LAN address of this host: not
loopback, link-local, multicast, inside a StackHull network or on a Docker bridge. An edge address must not be
inside a StackHull network, the core gateway or one of this host's own addresses. While remote access is on,
the port must not be the manager's own port or an edge port. If the address is missing or the port is taken, the panel keeps running, retries every
30 s and `hull doctor` warns (`edge.remote_access`). The doctor also names a hand-made
`hull-panel-proxy.service` that still runs: stop it (`systemctl disable --now hull-panel-proxy.service`) once
remote access is on. Do not keep both: through a hand-made proxy listed in `edge.panel_proxies` the remote panel
is a trusted HTTPS panel host, so a login there can still set its own `hull_sso` on the shared edge domain (and
overwrite the edge site's sign-in cookie); through the built-in listener it never does.

#### Any other reverse proxy

Any reverse proxy you run still works. Two `edge` settings, both empty by default
(`PUT /api/settings/edge`), say what the panel accepts:

- `panel_hosts` — fully qualified hostnames (`panel.example.com`) the bridge listener accepts in its `Host`
  header, besides `<panel_host>.<domain>` and the listener's own `<gateway>:<port>` address. The loopback
  listener stays loopback-only.
- `panel_proxies` — IPv4 addresses of the proxies whose requests reach the whole panel over the bridge
  listener as Traefik's do, and whose `X-Forwarded-For` and `X-Forwarded-Proto` headers are believed: `https`
  origins pass the same-origin check and HSTS is added. List the peer address **as this panel sees it**: for a
  proxy running on the panel's own host that connects to the bridge listener it is often the host's
  core-gateway address (e.g. `10.89.0.1`), not the edge host's address. Docker's masquerade on host-local
  traffic can instead make it the host's own LAN address (e.g. `192.168.1.20`), so list the address the panel
  actually logs as the peer (`bridge request refused: <method> <path> from <address>` while it is not listed),
  not the one you expect. Loopback, unspecified, multicast and reserved
  addresses are refused, and the bridge listener is IPv4-only. Only list an address you control; the panel
  does not prove the peer is the proxy you meant, and removing an entry revokes its trust at once.

To trust such an address, run `hull edge panel-proxy add <address>` on this host (`hull edge panel-proxy list` shows the list, `hull edge panel-proxy rm <address>` removes one; `hull edge panel-host` does the same for `edge.panel_hosts`; both lists are also editable under Settings → Domain in the panel). When the panel answers a forwarded host name and the bridge listener refused a non-public address in the last hour, `hull doctor` warns (`edge.panel_proxy_refused`) with the address it saw and that exact command. Nothing is trusted on its own: add an address only when it is your reverse proxy, because its forwarded headers are believed. Every edit, from the CLI or the panel, writes the whole list, so two edits made at the same time keep only the last one; changing either list from the panel asks for your password again when the last sign-in is older than the re-auth window.

Such a proxy runs on the site's own host and forwards to the bridge listener's core-gateway address
(`http://<gateway>:<port>`), sending the public hostname as `Host` and `X-Forwarded-Proto: https`; it should
accept connections from the edge's address only. It must forward the edge's `X-Forwarded-For` header
unchanged (or set it to the real client address) and must not append its own peer address: the panel takes the
last entry as the client for login limiting and the audit log, so a proxy that replaces or strips it makes
every remote client share one address. On the edge site an external route (`--auth sso` keeps the StackHull
login in front) points at the proxy. The remote panel still asks for its own sign-in.

## The network map

`GET /api/network/map` (admin session) returns one picture of how networking is **configured**, not how Docker
currently looks. It reads the database and the registry only — no Docker call, no lock and no job — so it answers
even while a segment, link or grant job is running. A panel page for it is planned.

- `networks[]`: the core net, every `stack_networks` row, `hull-observe` (kind `link`), declared link nets and the
  configured extra networks, with subnets, `home_apps` and `visitors`.
- `apps[]`: each installed app's `home`, segmentation `segment` state, VPN flag, published `ports` (with `wildcard`
  and a `p2p` flag for declared peer-to-peer ports), `wildcard_published` and `publish_legacy`, plus its `memberships` — each tagged with
  `via` = `link_net`, `extra_hosts`, `edge` or `tunnel` (compose-time joins, `live=false`) or `provider` or `grant`
  (runtime joins, `live=true`).
- `grants[]`, `vpn`, `segmentation` and `host` echo the grants, the shared tunnel, the migration state and the
  publish addresses (`network.publish_ip_v4/_v6`).
- `errors[]` names any section that could not be read (`source` + fixed `message`); the rest stays intact.
  `segmentation.apps[].last_error` is redacted and cut at 300 characters.

The distinction matters: a `link_net`, `extra_hosts` or `edge` membership exists in the rendered compose and appears
after a redeploy, while a `provider` or `grant` membership is added to the running container live.

## Locks on live joins

A live join or leave of an app's containers (`stack_net.reapply`) needs `app:<id>`; creating or removing a StackHull network
needs `network`; a job that does both takes `network` first (canonical order: `network` before `app:*`). Where each
caller stands:

| Call site | Job kind | Declared locks | `app:<id>` held at the call |
|---|---|---|---|
| `redeploy._compose` | `app.redeploy`, `app.start`, `app.restart`, `secret.rotate`, startup reconcile, vpn, segment | the app (plus `network` where it can create one) | yes; `app.start`/`app.restart` add `network` when `creates_network` |
| `migrate/cutover._bring_up`, `migrate/edge.cutover_edge` | `migrate.apply` | `network`, `edge` (driver) | yes: `ctx.locked("app:<id>")` around each app's bring-up and `app:traefik` around the edge bring-up, nested after `network`/`edge` |
| `backups/restore`, `lifecycle/edge._bring_up`, `switch` start/redeploy, `net/extra_jobs`, `stalwart_upgrade` | their own jobs | the app (via the job's declaration) | yes, through `redeploy._compose` |
| `backups/run.py` (`_app_part`) | `backup.run` | none declared; takes `app:<id>` per app | yes (inside the per-app scope) |
| `updates/apply.py` | `update.apply` | `network`, `app:<id>` | yes |
| `links/reconcile._reapply` | `links.sync` and hooks | per link `app:cons`, `app:prov` | `_reapply_one` keeps a held lock, else takes it with a 5 s wait; busy or out of order is skipped, the reconcile repairs |
| `segment.py` reapply / reapply_all | `net.segment` | `network` + every installed app | yes (`held=True`) |
| `net_grants` create / revoke / expire | API thread, `net.grant_expire` | none; `app:<tool>` (expire: `network` + `app:<tool>`) | yes, 5 s bound, then a queued `net.stack_reconcile` |
| `stack_net.reapply_all` | `net.stack_reconcile` | none; per app `network` + `app:<id>` | yes, busy apps skipped |

`stack_net.reapply` and `reapply_app` raise `LockNotHeld` when `app:<id>` is not held; nothing swallows it, so a
caller with a wrong lock declaration fails loudly. The setup job and the read-only `plan_setup` preview stay outside this set (see `net/ipam.allocate`).

## GPU

Apps that support it (Plex, for example) take `gpu: dri` (`/dev/dri` passthrough, with the device
groups added) or `gpu: nvidia` (needs `nvidia-container-toolkit`). Choosing a mode the host cannot
serve is refused with the fix (`gpu.dri`, `gpu.nvidia`).

### App switch relink

`app.switch` keeps `network` and the `app:*` locks of both apps, `from`'s consumers and every app linked to them
(`links.reconcile.peers_of`) for the whole job, including the relink (`on_app_installed(lock=False)`). If the set
changed while the job was queued, it aborts before any change. A relink that fails, or that would need the lock of an
app outside that set (`app:<peer> is not held`), sets `degraded` and `degraded_apps` in the switch report. `hull doctor`
warns (`switch.relink_degraded`) and names the fix: `hull links sync <app>` for each degraded app. A sync of one app
(`hull links sync <app>`) or of everything clears that app once none of its auto links errored; a sync of a single link,
provider or capability clears nothing.
