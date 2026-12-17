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

When the last target is removed or disabled, the file is replaced by one that deletes the rules (`deleteRules`, by
uid), because Grafana keeps a provisioned rule whose file is simply removed. A host that never had a target gets no
file. Grafana restarts only when the file's contents change.

### Where alerts go

No rule names a contact point: Grafana routes them through its **default notification policy**. With ntfy
installed and linked, StackHull provisions the ntfy contact point (topic `hull-grafana`); open Alerting, then
Notification policies in Grafana, and set the default contact point to ntfy (the Grafana app's checklist says the
same). StackHull does not provision a policy, because a provisioned one makes the whole policy tree read-only.

Grafana does not send alert email in this release.
