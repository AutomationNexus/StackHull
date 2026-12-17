# Observe targets

StackHull's Observe stack (Prometheus, Grafana, the pve-exporter) can watch hosts it does not run apps on. Each
host is an **observe target** in the `observe` settings group:

- `node`: a host running a Prometheus node exporter, scraped directly (for example `10.0.0.5:9100` or
  `node-1.example.com:9100`, optionally over https and with basic or bearer auth).
- `pve`: a Proxmox VE host or cluster (for example `192.168.1.20:8006`), scraped through the pve-exporter app with a
  read-only API token.

The links sync writes one scrape file per enabled target into Prometheus, the pve-exporter's modules, and the alert
rules below. A target's credential is kept in the secret `observe-target-<id>` and never appears in a scrape file, a
log line or an API answer.

## From the command line

The target list is the `observe` settings group; `hull observe` edits it through the local API and also stores
each target's credential. A node exporter on the LAN without auth:

```sh
hull observe target add nas --kind node --address 192.168.10.20 --name "Storage box"
```

A node exporter behind a reverse proxy with basic auth (the password comes from stdin, never an argument):

```sh
printf '%s\n' "$NODE_PASSWORD" | hull observe target add edge --kind node \
    --address edge.example.com:443 --scheme https --path /node/edge/metrics \
    --auth basic --auth-user scraper --secret-stdin
```

A Proxmox VE host with a read-only API token `monitor@pve!prom`. Make it a privilege-separated token and give it the
`PVEAuditor` role on `/` and nothing more: the pve-exporter only reads. It sits on `hull-pve`, a network only
Prometheus shares, because it would send the token to any host a caller names. Add one `pve` target per Proxmox
cluster, not one per node: the exporter reads the whole cluster through any node, so a second target in the same
cluster scrapes every series twice. Without a pipe, `--secret-stdin` asks for the token value with echo off:

```sh
hull observe target add pve1 --kind pve --address 10.0.0.2 \
    --pve-user monitor@pve --pve-key-name prom --role hypervisor --secret-stdin
```

Then check and apply:

```sh
hull observe target list           # id, kind, address, enabled, credential stored or missing (+ plain-HTTP warning)
hull observe target test pve1      # builds the scrape configuration, then probes the host once
hull observe sync                  # writes the scrape files now instead of waiting for the next sync
hull observe target remove pve1    # the stored credential goes with it
```

`test` runs from the StackHull host, not from the Prometheus container: a node target is fetched at
`<scheme>://<address><path>` with its credential, a pve target at `https://<address>/api2/json/version` with its API
token. It uses no proxy, follows no redirect, reads at most 64 KiB, gives up when the whole request takes more than
10 seconds and reports the HTTP status and a fixed phrase, never the credential or the target's answer. Changing a
target's kind, address, scheme, TLS check, auth or login removes its stored credential, so store it again with
`--secret-stdin`. A loopback or unspecified address (`127.0.0.0/8`, `::1`, `0.0.0.0/8`, `::`, `localhost`) is
refused: Prometheus would scrape its own container, not the host, so use the host's LAN address or DNS name. A
link-local address (`169.254.0.0/16`, `fe80::/10`) and a multicast or broadcast address (`224.0.0.0/4`, `ff00::/8`,
`255.255.255.255`) are refused too, and an IPv4 address must be written as four decimal numbers without leading
zeros (`192.168.1.20`, not `127.1`, `2130706433`, `0x7f000001` or `010.0.0.1`). Private (RFC 1918) addresses are the
normal case and are accepted. A target saved by an earlier release whose address these rules now refuse is left
out when the settings load (a warning names its id) and is no longer scraped; add it again with a LAN address or
DNS name, then store its credential again.

Before `test` connects it resolves the name and refuses the probe if any answer is a loopback, link-local,
unspecified or multicast address; it then connects to one of exactly the addresses it checked, while TLS still
checks the certificate against the name. One check per target runs at a time; a second one while it runs is
refused (HTTP 409).

A node target with `--auth basic` or `--auth bearer` over `--scheme http` is accepted, but its credential crosses
the network in clear text: `add` and `list` warn about it, and the panel shows the same warning on the target. Use
`--scheme https` when the host offers it.

Older releases ignore the `observe` setting but leave the `observe_*` scrape files in Prometheus, which keeps
scraping them. Remove the targets (`hull observe target remove <id>`) before downgrading.

The API routes behind these commands are `GET /api/observe/targets`, `PUT`/`DELETE
/api/observe/targets/{id}/secret` (body `{"value": "..."}`; the value is never returned), `POST
/api/observe/targets/{id}/test` and `POST /api/observe/sync`; the target list itself is `/api/settings/observe`. From a
panel session the credential routes and the test need a recent password confirmation; the CLI's local token
passes.

## Dashboards

Grafana's read-only dashboards folder (the one the overview dashboard is in) holds two more for the targets:

| Dashboard | Shows |
|---|---|
| StackHull Proxmox (`hull-proxmox`) | node up, node CPU and memory, storage use, every guest with its running and start-at-boot state |
| StackHull hosts (`hull-hosts`) | target up, failed systemd units, CPU, memory, load per core, filesystems, network |

Both filter by the `hull_target` (the target id) and `host` variables. To change one, copy it in Grafana.

## Alerts

While at least one target is scraped and Grafana has the Prometheus datasource, StackHull provisions one rule group,
`observe`, in the Grafana folder `StackHull alerts` (file `alerting/observe-rules.yml` in Grafana's provisioning
directory). The rules are read-only in Grafana and evaluated every minute.

| Rule | Fires when | For | Severity |
|---|---|---|---|
| Observe target down | Prometheus cannot scrape a target (`up` is 0) | 3 scrape intervals, at least 3m | warning |
| Observe targets not scraped | fewer targets are scraped than configured, or none at all (a dead-man check) | as above | critical |
| Filesystem over 85 percent | an ext, xfs, btrfs, zfs or f2fs filesystem of a node target is over 85% full | 10m | warning |
| Proxmox storage over 85 percent | a Proxmox storage is over 85% full | 10m | warning |
| Memory pressure | a node target has less than 10% of its memory available | 15m | warning |
| Failed systemd unit | a unit is in the `failed` state (needs the node exporter's systemd collector) | 5m | warning |
| Guest stopped that starts at boot | a VM or container with "start at boot" is not running | 5m | warning |
| Proxmox node down | a Proxmox node is not online in its cluster | 3m | critical |

Every rule carries the labels `severity` and `component=observe`. A target with `alerts` turned off still gets
scraped and shown on the dashboards; its series carry `hull_alert="off"`, which every rule skips (use it for a host
whose guests are stopped on purpose). The dead-man check expects one series per scraped target with alerts on.
When Grafana cannot evaluate a rule (Prometheus is restarting or unreachable), every rule but the dead-man check
keeps its last state, so a restart neither fires nor resolves them; the dead-man check fires.

When the last target is removed or disabled, the file is replaced by one that deletes the rules (`deleteRules`, by
uid), because Grafana keeps a provisioned rule whose file is simply removed. A host that never had a target gets no
file. Grafana restarts only when the file's contents change.

### Where alerts go

No rule names a contact point: Grafana routes them through its **default notification policy**. With ntfy
installed and linked, StackHull provisions the ntfy contact point (topic `hull-grafana`); open Alerting, then
Notification policies in Grafana, and set the default contact point to ntfy (the Grafana app's checklist says the
same). StackHull does not provision a policy, because a provisioned one makes the whole policy tree read-only.

Grafana does not send alert email in this release.
