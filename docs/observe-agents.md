# Observe agents

An **observe agent** is a Grafana Alloy that pushes metrics (Prometheus `remote_write`) and logs (Loki push)
over HTTPS to the hub. StackHull 2.0 watches hosts that way instead of reaching into them: the hub makes no
outbound call, so a host behind NAT or a firewall needs only outbound HTTPS. The examples use `example.com`
and RFC 1918 addresses.

There are two kinds, registered on the hub:

| Kind | Runs on | What it pushes |
|---|---|---|
| `node` | A host StackHull does not run on, such as a Proxmox VE node. It is the Alloy `.deb` installed by hand. | The host's own metrics (node exporter collectors, ZFS, textfile), its journal, the scrapes and probes you list for it |
| `site` | Another StackHull install. It is that site's bundled Alloy app. | The site's own `/api/metrics`, its container logs, its probes |

The hub is itself a site agent that pushes to itself over the StackHull bridge, so its own status looks like
any other site's.

## Register an agent

On the hub:

```sh
hull observe agent add pve1 --kind node --name "Proxmox node 1" --site home
hull observe agent add node-b --kind site --name "HomeServer" --site node-b
hull observe agent list
```

`hull observe agent list` shows each agent's kind, site, live token count and last push; a new one is
**waiting for first push**. An agent added by hand is expected at once and alerts if it never pushes; one
created by the 2.0 upgrade becomes expected on its first push. The hub stamps every series and log line from an agent with that agent's `agent`
and `site` labels, whatever the sender claims. Scrapes and probes of an agent (below) are edited with the
agent on the panel's Observe page, or in the `observe.agents` settings.

## Install a node agent

1. **Install Alloy** on the host from Grafana's Debian repository, pinned to the version the bundled Alloy
   app uses (1.22.0 in this release; see [apps.md](apps.md)): find the exact package version with
   `apt-cache madison alloy`, then `apt install alloy=<that version>` and `apt-mark hold alloy`; or install the
   matching `.deb` from Grafana's release page, whose checksum you verify. Stop and disable a host
   `prometheus-node-exporter` if one runs: the agent config replaces it.
2. **Render the config** on the hub, and the other files with `bundle`:

   ```sh
   hull observe agent config pve1 > config.alloy
   hull observe agent bundle pve1 --out ./pve1-agent
   ```

   `config` prints text only. `bundle` writes an empty or new directory (use `--force` to reuse one) with
   `config.alloy`, a `hull.env` template, a systemd drop-in, the Proxmox backup-status script and timer, and a
   README listing where each file goes. No file holds a secret: the push token is referred to as
   `sys.env("HULL_INGEST_TOKEN")`.
3. **Mint the token** on the hub. It is printed once, alone on stdout. Pipe it straight into a root-only
   environment file on the host, so it never appears in a shell history, an argument or a file you copy around:

   ```sh
   hull observe agent token mint pve1 \
     | ssh root@pve1.example.com 'umask 077; { printf "HULL_INGEST_TOKEN="; cat; } > /etc/alloy/hull.env'
   ```

   The file must be owned by root with mode `0600`; check it with `stat -c '%a %U' /etc/alloy/hull.env`. The
   bundle's `hull.env` lists any other variable a scrape needs (a bearer token, a basic-auth password or an
   SNMP community); add those lines to the same file on the host.
4. **Install the files** the README lists: `config.alloy` as `/etc/alloy/config.alloy` and the drop-in as
   `/etc/systemd/system/alloy.service.d/hull.conf` (it reads the environment file and gives Alloy access to the
   journal), then:

   ```sh
   systemctl daemon-reload && systemctl enable alloy && systemctl restart alloy
   systemctl is-enabled alloy   # must say enabled
   ```

   The Alloy deb installs its unit **disabled**. A plain `restart` runs the agent until the next reboot and
   then it stays down, which the hub reports as a silent agent. `enable` makes it start at boot; `restart`
   (rather than `enable --now`) makes an Alloy that already runs read the new config.
5. **Proxmox nodes:** install the backup script, service and timer, create the textfile directory the README
   names, and `systemctl enable --now hull-backup-metrics.timer`. The script reads the backup jobs with `pvesh`
   and writes `hull_backup_*` series, including each guest's expected backup interval. Guests marked as a
   template are left out. StackHull never installs it over SSH.

`hull observe agent show pve1` reports `ok` after the first push. To rotate a token, mint a second one,
replace the value in the environment file, restart Alloy, then `hull observe agent token revoke pve1 <token-id>`.

A node agent's config scrapes what you list for it (kinds `node_exporter`, `pve-exporter`, `cadvisor`,
`generic`, `ha`, `snmp`). A Proxmox API token for the Proxmox exporter stays in that exporter's own
environment on the host; StackHull does not hold it.

### Proxmox exporter (`pve-exporter` scrapes)

A `pve-exporter` scrape (every Proxmox node the 2.0 upgrade turned into an agent has one) reads
[prometheus-pve-exporter](https://github.com/prometheus-pve/prometheus-pve-exporter) on the node itself, at
`localhost:9221`, with its module `default`. StackHull does not install it; on the node, as root:

1. Create a read-only Proxmox API token for it (role `PVEAuditor`), for example:

   ```sh
   pveum user add hull-observe@pve
   pveum acl modify / --users hull-observe@pve --roles PVEAuditor
   pveum user token add hull-observe@pve exporter --privsep 0
   ```

   The token value is shown once; it goes into the config file below and nowhere else.
2. Install the exporter in its own virtual environment, under a system user:

   ```sh
   apt install python3-venv
   useradd --system --no-create-home --shell /usr/sbin/nologin pve-exporter
   python3 -m venv /opt/prometheus-pve-exporter
   /opt/prometheus-pve-exporter/bin/pip install prometheus-pve-exporter
   ```

3. Write `/etc/prometheus/pve.yml` with mode `0640`, owner `root`, group `pve-exporter`
   (`install -d -m 0755 /etc/prometheus`, then `install -o root -g pve-exporter -m 0640 /dev/null
   /etc/prometheus/pve.yml` and edit it). Paste the token value into the file with an editor rather than on a
   command line:

   ```yaml
   default:
     user: hull-observe@pve
     token_name: exporter
     token_value: <the token value>
     verify_ssl: false   # the node's own API on localhost uses its self-signed certificate
   ```

4. Install `/etc/systemd/system/prometheus-pve-exporter.service`, which listens on loopback only:

   ```ini
   [Unit]
   Description=Prometheus exporter for Proxmox VE
   Wants=network-online.target
   After=network-online.target

   [Service]
   User=pve-exporter
   Group=pve-exporter
   ExecStart=/opt/prometheus-pve-exporter/bin/pve_exporter --config.file /etc/prometheus/pve.yml --web.listen-address 127.0.0.1:9221
   Restart=on-failure
   NoNewPrivileges=yes
   ProtectSystem=strict
   ProtectHome=yes
   PrivateTmp=yes

   [Install]
   WantedBy=multi-user.target
   ```

5. `systemctl daemon-reload && systemctl enable --now prometheus-pve-exporter`, then check it answers on loopback
   only: `curl -s 'http://127.0.0.1:9221/pve?module=default&target=localhost' | head` and
   `ss -ltn 'sport = :9221'` (the listener is `127.0.0.1:9221`, never `0.0.0.0` or `*`).

The scrape's `target` parameter is the host part of its address (`localhost` for an upgraded node), which the
exporter asks on port 8006. Keep the version you install pinned (`pip install prometheus-pve-exporter==<version>`)
and upgrade it deliberately, like Alloy.

### Optional: SMART disk health

`smartctl_exporter` is **not** installed or scraped by default. To use it, run the exporter on the host
yourself (it listens on `127.0.0.1:9633` by default; a node agent may name its own host by a loopback address)
and add one generic scrape to that agent on the hub:

| Field | Value |
|---|---|
| id | `smart` |
| kind | `generic` |
| address | `127.0.0.1:9633` |

Once `smartctl_device_smart_status` is pushed, the "SMART health check failing" alert rule can fire. Without
the scrape, the rule has no data and stays quiet.

## Install a site agent

A StackHull site pushes with its own Alloy app; no package is installed by hand.

1. On the hub, `hull observe agent add node-b --kind site ...` and `hull observe agent token mint node-b`.
2. On the site, `hull federation role spoke --hub-url https://ingest.example.com`, then store the token with
   `hull federation push-token set` (CLI only; the panel shows whether it is stored). `hull federation status` says
   what is missing.
3. The site keeps logging to its own Loki and also pushes a second copy to the hub, unless
   `federation.push_logs` is off.

Upgrade the hub to 2.0 first, then the sites; the 2.0.0 entry in the changelog has the upgrade notes.

## The ingest host

Agents reach the hub through the hub's edge on a host name you choose, for example `ingest.example.com`:

- Point its DNS at the edge and list it in `observe.ingest_hosts` (`hull settings show observe`). That setting
  tells the hub to accept the name and makes it the default ingest URL in generated agent configs. It does
  not create an edge route: route the name to the hub's panel listener on the edge or reverse proxy in front
  of the hub, without a sign-in, for the two ingest paths only.
- A hub with no public edge of its own is reached through another site's edge: turn on remote access on the
  hub (`hull edge remote-access enable --from <edge-ip>`), then on the edge site add an external route for the
  ingest name to the hub's listener with no login, e.g. `hull routes add ingest http://192.168.1.20:9444
  --auth none`. The listener answers an `observe.ingest_hosts` name on the ingest paths only. See
  [networking.md](networking.md#the-panel-behind-a-reverse-proxy).
- That name carries **no StackHull sign-in** (agents are not people) and answers only the two ingest paths,
  `POST /api/observe/ingest/metrics` and `POST /api/observe/ingest/logs`. Any other path on it is refused,
  so the panel is never reachable through it.
- Every request needs a live agent token, checked before the body is read. See
  [federation.md](federation.md#fail-closed-behaviour) for the size limits and what is refused.

## Prometheus and Loki logins

From 2.0 the hub's Prometheus has a basic-auth login and Loki sits behind a login gateway; both passwords are
StackHull-managed secrets. Everything StackHull runs (the ingest receiver, Grafana's datasources, Alloy, the
health checks) is configured with them automatically. In a browser the edge adds the Prometheus login behind
the StackHull sign-in, so you meet no password prompt. Do not point your own clients at either app without the
login; reveal it with `hull credentials reveal prometheus web_password` if you must.

## How you find out a host is down

| Alert | Fires when | Severity |
|---|---|---|
| Observe agent silent | An expected agent has not pushed for `observe.agent_silent_s` (default 180 s, plus a short allowance for flush lag), or has never pushed | critical |
| Scrape target down | An agent cannot scrape one of its targets for 5 minutes | critical |
| Probe failed | A blackbox probe has failed for 3 minutes | critical |

The silent-agent rule runs on the hub's own clock, so a host that stops pushing is noticed even when the host is
down entirely and cannot report anything itself. An agent registered with `--not-expected` is listed but never
alerts. It is the only rule that notices missing data, and nothing watches the hub itself: while the hub, its
Prometheus or its Grafana is down, no alert is sent. See [observe.md](observe.md#alerts) for the full rule list and where alerts go.

## Probes

An agent can run blackbox probes from its own network, so the check sees what that host sees. Each probe has a
module (`http`, `tcp` or `icmp`), a target (an `http(s)` URL without credentials, `host:port`, or a host), and
optional interval and alerts switch. Typical uses are the LAN gateway or a switch (`icmp`), the other site's
public URL (`http`) and a TLS certificate (the probe also feeds the certificate-expiry rules: a warning at 21
days and a critical alert at 7). An `icmp` probe needs a raw socket; the bundled drop-in grants it. A node agent
may probe its own host by a loopback address; a site agent may not.

## After an upgrade from 1.x

The 2.0 upgrade turns each 1.x observe target and federated site into an agent, but it keeps their 1.x
credentials (`federation-token`, `federation-<site>`, `observe-target-<id>`): a rollback to 1.x restores only
the database and needs them. 2.0 never reads them. While they exist, `hull doctor` lists them by name:

```text
info observe.legacy 3 1.x observe credential(s) kept for a rollback to 1.x: federation-token, ...
```

Once the agents push and you no longer need a way back to 1.x, delete them:

```sh
hull observe legacy list           # names only, never a value
hull observe legacy purge          # names them, then asks; off a terminal pass --yes
```

The purge deletes only stored credentials with those 1.x names, never another secret, and records the names it
deleted in the activity log. After it, a rollback to 1.x has none of these credentials: re-enter them there.
