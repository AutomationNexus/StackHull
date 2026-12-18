# Federation

Federation lets one StackHull install show a read-only view of several independent sites. Each site
keeps its own database, settings and apps; nothing is merged and nothing is moved. Since 2.0 it is
**push-only**: every site sends its own metrics and logs to the hub, and the hub never connects to a
site. The examples use `example.com` and RFC 1918 addresses such as `192.168.1.10`.

## Connect two sites in 5 minutes

```
  site (role: spoke, id: node-b)                                 hub (role: hub)
+---------------------------+   POST https://ingest.example.com/api/observe/ingest/{metrics,logs}
| Grafana Alloy             | ----------------------------------------------->  +-----------------------+
| (metrics + logs)          |   Authorization: Bearer <agent token>             | StackHull API (ingest)|
+---------------------------+                                                   | -> Prometheus, Loki   |
                                                                                +-----------------------+
```

A site opens one outbound HTTPS connection to the hub's ingest host. Nothing on the hub connects to a
site, so a site behind NAT, a VPN or a firewall needs no inbound rule.

1. On the **hub**, set the role, name the ingest host and register the site as an agent:

   ```sh
   hull federation role hub
   hull observe agent add node-b --kind site --name "HomeServer" --site node-b
   hull observe agent token mint node-b      # prints the token once; copy it now
   ```

   The ingest host is a name that points at the hub's edge (for example `ingest.example.com`), listed in
   `observe.ingest_hosts`; see [Observe agents](observe-agents.md#the-ingest-host).

2. On the **spoke**, set the role, the hub and this site's identity, then store the token:

   ```sh
   hull setup --role spoke --site-id node-b --site-name "HomeServer"
   hull federation role spoke --hub-url https://ingest.example.com
   hull federation status
   ```

   Then store the token the hub minted on the spoke with `hull federation push-token set` (it prompts, or
   reads `--stdin`). It is entered from the command line only: the panel and the setup wizard show whether it
   is stored, and never take or show the value. `hull federation push-token clear` removes it.
   `hull federation status` prints what is still missing.

3. On the hub, `hull observe agent list` shows the site as `waiting` until its first push, then `ok`.

## What a site is

A site is one StackHull install with a short identity, `site.id` (for example `node-b`). The hub stamps every
series and log line it receives from an agent with that agent's `agent` and `site` labels, taken from the
authenticated token and never from what the sender claims. A site without an id still runs, but cannot be told
apart from another one, so set the id first.

Each install keeps its own notification channels: nothing is synced. A site with an identity (`site.name`,
else `site.id`) prefixes every notification title with it, for example `[HomeServer] Certificate failed:
default`, so the operator sees which install sent the message.

**Traefik is a site edge, not part of the hub role.** The site that owns the public IP runs the built-in edge
and its certificates; the hub's ingest host is routed through whichever edge reaches it.

## Roles

| Role | What it does |
|---|---|
| `off` | The default. The site pushes nothing and accepts no pushes. |
| `spoke` | Pushes its metrics, and its logs unless `federation.push_logs` is off, to `federation.hub_url`. |
| `hub` | Accepts pushes from the agents registered in `observe.agents` and shows a fleet view. |

Only a hub lists agents. On any other role the ingest routes answer `404`.

## The token flow

A push token is minted on the hub, for one agent, and shown **once**.

1. `hull observe agent token mint <id>` (or **Mint token** on the panel's Observe page, which asks for your
   password) creates the token. The hub keeps only its SHA-256 digest; nothing can show it again.
2. The token reaches the sender by a path you choose: piped over SSH into a root-only file for a Proxmox
   host (see [Observe agents](observe-agents.md)), or stored on a spoke with `hull federation push-token set`.
3. Rotate by minting a second token, switching the sender over, then revoking the old one:
   `hull observe agent token revoke <id> <token-id>`. Tokens overlap while both are live, and a revoked token
   stops working on the next request.
4. `hull observe agent rm <id>` removes an agent and revokes its tokens.

A token is never logged, returned by a read route, written to a rendered file or taken as a command argument.

## What is central and what is not

Central to a hub:

- The metrics and logs the agents push, in the hub's Prometheus and Loki, with the hub's retention
  (default 90 days of metrics, 30 days of logs; `observe.retention_metrics_days` and
  `observe.retention_logs_days`).
- The agent list, the token digests and each agent's last push, in the hub's database.
- The Fleet view and the alert rules, which read what was pushed.

Never central, and never copied or controlled by a hub:

- Site databases, settings, installed apps, updates and credentials.
- A spoke's own push token (the hub holds only a digest).
- Any write to a site: the hub makes no outbound call to one.

Each site keeps working with the hub off: its Alloy queues and retries, and its own Prometheus and Loki keep
their data. The hub keeps working with a site off; that site is shown `stale` and alerts as silent.

## Fleet view

The Fleet page and `GET /api/observe/agents` combine two things. The hub measures the time of each push
itself, so a wrong clock on a site cannot hide an outage. The facts about a site (its version, apps, unhealthy
apps and available updates) come from the metrics it pushed.

| State | Meaning |
|---|---|
| `ok` | The agent pushed recently. |
| `stale` | It pushed before, but not within `observe.agent_silent_s` (default 180 seconds). |
| `waiting` | Registered with a token, but nothing has arrived yet. |
| `no-token` | Registered, but no live token. |
| `disabled` | Not expected (`--not-expected`); it is listed and never alerts. |

A stale or never-seen site reports `null` facts, never `0`, so a broken push is never shown as healthy.

## Fail-closed behaviour

- The ingest routes check the bearer token **before** reading the request body. A missing, wrong or revoked
  token is `401`; a hub with no live tokens, or with no Prometheus or Loki, refuses (`401` or `503`) rather
  than accepting.
- The ingest host answers only the two ingest paths; every other path on that name is refused.
- Requests are bounded: over the size or series limits they are refused with `413`, malformed ones with `400`,
  and when the receiver is busy it answers `429` with `Retry-After`.
- The hub overwrites any `agent` or `site` label a sender supplies.

`hull doctor` reports an agent with no token, one that never pushed or fell silent, a hub whose Prometheus or
Loki is missing, and a spoke that cannot push (`observe.agents`, `observe.ingest`, `observe.push`,
`observe.legacy`).
