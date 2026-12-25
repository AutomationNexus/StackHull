# Observe

StackHull's Observe stack (Prometheus, Loki, Grafana, Alloy and ntfy) watches the machines you run. Since 2.0 it
gets data by **push**: a Grafana Alloy on each Proxmox host and each StackHull site sends metrics and logs to
the hub, and the hub stores them. This page covers what the hub keeps, the dashboards, the alerts and where
alerts go. To add a host, see [Observe agents](observe-agents.md); for several sites, see
[Federation](federation.md).

## What the hub stores

| Data | Where | Default retention |
|---|---|---|
| Metrics | Prometheus | 90 days on a hub, 15 days elsewhere |
| Logs | Loki | 30 days on a hub, 14 days elsewhere |

Change them with `observe.retention_metrics_days` and `observe.retention_logs_days` (`hull settings show
observe`). StackHull writes Prometheus' and Loki's own settings from them and restarts the app only when the
value changed.

Prometheus has a basic-auth login and Loki sits behind a login gateway. StackHull generates both passwords,
configures every client with them (Grafana, Alloy, the ingest receiver, health checks) and, behind the StackHull
sign-in, adds the Prometheus login to the requests the edge forwards, so you see no prompt. See
[security.md](security.md).

## Dashboards

Grafana's read-only StackHull folder holds the overview dashboard and six more:

| Dashboard | Shows |
|---|---|
| StackHull estate (`hull-estate`) | expected, silent and scraped agents, seconds since each last push, sites, scrape targets down, unhealthy apps |
| StackHull Proxmox (`hull-proxmox`) | node up, node CPU and memory, storage use, every guest with its running and start-at-boot state |
| StackHull hosts (`hull-hosts`) | target up, failed systemd units, CPU, memory, load per core, filesystems, network |
| StackHull containers (`hull-containers`) | per-app up, CPU, memory and network, from the daemon's own container figures |
| StackHull probes and certificates (`hull-probes`) | probe success, HTTP status, duration and days until each certificate expires |
| StackHull storage and backups (`hull-storage`) | filesystem and Proxmox storage use, ZFS pools not online, SMART health when scraped, days since the last backup, last backup result and guests without a backup job |

They filter by `site` and `agent` (the Proxmox and hosts dashboards also by `hull_target` and `host`). To change one, copy it in Grafana.

## The Fleet page

The panel's Fleet page and `GET /api/observe/agents` read the pushes: each site's state (`ok`, `stale`,
`waiting`, `no-token`, `disabled`), its version, its apps and its updates. A site that is stale or has never
pushed shows no facts rather than healthy ones. See [federation.md](federation.md#fleet-view).

## Alerts

While at least one agent target is scraped and Grafana has the Prometheus datasource, StackHull provisions one
rule group, `observe`, in the Grafana folder `StackHull alerts` (file `alerting/observe-rules.yml` in Grafana's
provisioning directory). The rules are read-only in Grafana and evaluated every minute. Every rule carries a
`severity` label (`critical` or `warning`) and `component=observe`.

| Rule | Fires when | For | Severity |
|---|---|---|---|
| Observe agent silent | an expected agent has not pushed for `observe.agent_silent_s` (180 s), or never pushed | 1m | critical |
| Scrape target down | an agent cannot scrape a target (`up` is 0) | 5m at least | critical |
| Probe failed | a blackbox probe fails | 3m | critical |
| Proxmox node down | a Proxmox node is not online in its cluster | 3m | critical |
| ZFS pool degraded | a ZFS pool is not online | 5m | critical |
| SMART health check failing | a disk's SMART overall health fails (needs the opt-in SMART scrape) | 5m | critical |
| Backup failed | the newest backup run of a guest failed | 1m | critical |
| Certificate expires within 7 days | a probed TLS certificate expires in under 7 days, or has expired | 10m | critical |
| Certificate expires within 21 days | the same, in under 21 days | 10m | warning |
| Filesystem over 85 percent | an ext, xfs, btrfs, zfs or f2fs filesystem is over 85% full | 10m | warning |
| Proxmox storage over 85 percent | a Proxmox storage is over 85% full | 10m | warning |
| Memory pressure | a host has less than 10% of its memory available | 15m | warning |
| Failed systemd unit | a unit is in the `failed` state | 5m | warning |
| Guest stopped that starts at boot | a VM or container with "start at boot" is not running | 5m | warning |
| Backup overdue | a guest's newest backup is older than its job's schedule allows, plus two hours | 10m | warning |
| Guest with no backup job | no enabled backup job covers a guest | 60m | warning |

A target with `alerts` turned off still gets scraped and shown on the dashboards; its series carry
`hull_alert="off"`, which every rule skips. When Grafana cannot evaluate a rule (Prometheus is restarting or
unreachable), every rule keeps its last state, so a restart neither fires nor resolves
them. When the last agent is removed, the file is replaced by one that deletes the rules by uid.

"Observe agent silent" is the only rule that notices missing data. Nothing here watches the hub itself: when the hub,
its Prometheus or its Grafana is down, no alert is sent. Check the hub from another machine if you need to know.

### Where alerts go

StackHull provisions Grafana's **notification policy** from your notification channels. Do not edit the
policy tree in Grafana: StackHull owns it and rewrites it on the next sync.

- Contact points `StackHull ntfy` and `StackHull email` come from the enabled ntfy and SMTP channels under
  Settings, Notifications. With neither, StackHull resets the tree to Grafana's own.
- **critical** goes to ntfy and email immediately (grouped by alert, site and agent) and repeats every 4 hours
  while it fires.
- **warning** goes to email only (to ntfy when there is no email channel), grouped for a few minutes and
  repeated every 12 hours.
- An alert of your own without a severity uses the default route.

Muting the `ntfy-local` channel in Settings, Notifications also mutes Grafana's ntfy route; mute email the same
way. The ntfy topic follows the channel, so subscribe to the topic shown under the channel; see
[apps.md](apps.md). The SMTP password reaches Grafana as a secret file, not as text in its settings.

## Settings

| Setting | Meaning |
|---|---|
| `observe.agents` | the agents that push to this hub, with their scrapes and probes (hub only) |
| `observe.retention_metrics_days`, `observe.retention_logs_days` | how long Prometheus and Loki keep data |
| `observe.agent_silent_s` | how long an expected agent may stay quiet before the silent alert (default 180) |
| `observe.ingest_hosts` | host names that answer the ingest paths only |
| `federation.role`, `federation.hub_url`, `federation.push_logs` | this install's role and, for a spoke, its hub |

The panel's Observe page edits the same settings and mints tokens (shown once, after a password confirmation).

## From 1.x

`observe.targets`, the pve-exporter app and pull federation are gone. The first start of 2.0 turns each
Proxmox target into a `node` agent and each federation site into a `site` agent, all "waiting for first push",
and removes the old scrape files and stored credentials. A node-exporter target that cannot be folded into an
agent is listed by `hull doctor`. Mint a token for each agent, install the pushing side, and the agent turns
`ok`. See the 2.0.0 entry in the changelog.
