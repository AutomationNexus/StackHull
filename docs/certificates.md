# Certificates

StackHull gets TLS certificates from Let's Encrypt with **lego**, keeps them in its own
certificate store, and serves them from the built-in Traefik. Apps that terminate TLS themselves
(plex, stalwart, sftpgo) read the same files. Certificates need a domain (`edge.domain`, set in the
setup wizard or Settings, Domain).

## Modes

| Setting | Values | Meaning |
|---|---|---|
| `certs.challenge` | `http01`, `dns01_cloudflare` | How Let's Encrypt checks that you own the names |
| `certs.staging` | `true` (default), `false` | Staging or production Let's Encrypt |
| `certs.wildcard` | `true`, `false` | Legacy only: `<domain>` and `*.<domain>` for the old `default` certificate; needs `dns01_cloudflare` (hosts with a domain use per-host certificates) |
| `certs.email` | an address | The ACME account contact |
| `certs.consumers` | a list of apps | Apps that read the certificate files themselves (opt-in) |

### Staging first, then production

`certs.staging` is **on** by default. The wizard says: "Use staging until the setup works;
production has rate limits." A staging certificate is not trusted by browsers, but it proves the
whole path (DNS, ports, challenge, swap) without spending Let's Encrypt's production rate limits.
Once a staging issue succeeds, turn staging off (Settings, Certificates) and issue again:

```
hull cert issue --wait
hull cert status
```

### HTTP-01

lego writes the challenge token to the manager's webroot, and Traefik serves it on
`/.well-known/acme-challenge/`. **The internet's port 80 must reach `edge.http_port`** (a router
port-forward when the edge listens on another port). Before an issue, the preflight checks that the
A/AAAA records of every name point at this host.

### DNS-01 with Cloudflare (and wildcards)

DNS-01 needs no inbound port, and it is the only way to get a wildcard. Store a Cloudflare API token
with the DNS edit permission for the zone. The CLI reads it from **stdin only**:

```
hull cert cloudflare-token < token.txt
```

No command prints the token again. Set `certs.challenge` to `dns01_cloudflare`.

## Per-host certificates

With a domain set, StackHull keeps **one certificate per host** instead of one shared wildcard.
The rows follow what the edge publishes right now, and are created and removed automatically
(`kind = host` in `hull cert status`):

- the panel host (`<panel_host>.<domain>`), also the edge's default certificate;
- every installed app on the `domain` exposure: one certificate named after each of its host names
  (group hosts included). A certificate **consumer** (stalwart, sftpgo, plex, adguard) gets a single
  certificate covering all its names, named after its primary host — on the `lan` exposure too, since
  it reads the certificate files directly and has no Traefik route (a consumer cannot be moved to
  `internal` while per-host certificates are in use, and a render or a consumer choice that would
  leave one there is refused); AdGuard's, on the `domain` exposure, also carries
  `*.<adguard host>.<domain>` for its DoT/DoQ ClientIDs when the challenge is `dns01_cloudflare`
  (HTTP-01 cannot validate a name that has no explicit record);
- every enabled external route's host (`<host>.<domain>`);
- the Traefik dashboard host when it is enabled.

Each certificate is ordered, renewed, swapped, edge-checked and verified on its own: a failure or a
reissue for one app never touches another app's certificate or restarts it. Apps assigned to a
named certificate (below) stay on that certificate. Host certificates follow `edge.domain` and
`certs.challenge`; `certs.wildcard` does not apply to them. The DNS reconciler publishes an explicit
A/AAAA record for every host. The only wildcard record is the nested `*.<adguard host>.<domain>`,
published whenever the challenge is `dns01_cloudflare` and AdGuard is installed on `domain`
exposure — the AdGuard certificate carrying that name has to be issued before port 853 is bound, so
the record cannot wait for the DoT target (HTTP-01 cannot validate a wildcard; the wildcard covers
one label under the zone, so a nested host deeper than that gets no record). Its A record follows
the same HTTPS reachability proof as the AdGuard host itself. The flat `*.<domain>` record below
never comes back on its own.

**Upgrading from a shared certificate:** the first start after the upgrade creates the host rows,
keeps the old `default` certificate as Traefik's fallback, and queues the host certificates. Once
every desired host row serves a production certificate whose names cover all of its names,
`default` is retired and its directory is pruned. `hull cert issue` (no `--name`) queues every host
certificate that still needs one. While the old shared wildcard certificate's row exists,
`certs.wildcard` is on and AdGuard's DoT target is active, the legacy flat `*.<domain>` DNS record
is kept so existing `<clientid>.<domain>` DoT/DoQ clients keep resolving; the reconciler removes it
as undesired when `default` is retired (or `certs.wildcard` or the DoT target is turned off). The
reconciler writes only with `dns.mode = auto`.

## Multiple named certificates

Besides `default`, you can add named certificates for other base domains, and assign apps to them.

```
hull cert add media --domain media.example.com --wildcard --challenge dns01_cloudflare
hull cert cloudflare-token --name media < token.txt
hull cert assign plex-companion media      # an app id, then the certificate name
hull cert assignments
hull cert issue --name media --wait
```

- `default` is reserved: it follows `edge.domain` and the `certs.*` settings, and the panel always
  stays on it. Assigning an app to `default` un-assigns it.
- An app assigned to a named certificate is published on that certificate's base domain.
- A named certificate needs names before it is issued: `<base>` and `*.<base>` for a wildcard,
  otherwise the hosts of the `domain`-exposed apps assigned to it. `hull cert status` says why one is
  not issued. Host certificates are created and removed automatically and cannot be assigned,
  edited, given a token or removed individually.
- Two certificates may not cover the same name. An add, a domain change or an assignment that would
  overlap another certificate is refused, because the served certificate would be ambiguous.
- A named certificate may have its own Cloudflare token (`--name`); without one it uses the shared
  token.
- Certificate consumers (plex, stalwart, sftpgo, adguard) are never assigned to a named certificate;
  each reads its own host certificate (standalone, or the legacy `default` before the per-host
  migration has finished).
- `hull cert rm <name>` removes a named certificate that no app is assigned to.

## Renewal

- A daily check renews any certificate with fewer than **30 days** left. Each certificate backs off
  on its own for 24 hours after a failure, so one broken certificate does not stall the others.
- One failure is tried again sooner: a name with no A or AAAA record yet (see
  [A new name and its DNS record](#a-new-name-and-its-dns-record)).
- `hull cert renew [<name>]` queues an issue only when one is due, and waits. `--all` queues every due
  certificate.
- `hull cert renew <name> --force` issues even when nothing is due, for example after you changed the
  names or want to prove the swap. Mind the production rate limits.

## A new name and its DNS record

A certificate can only be issued once its name has a DNS record. The DNS preflight checks that before anything
is requested, so a missing record never costs an order at Let's Encrypt.

- With `dns.mode = auto`, StackHull writes the record of a new app or route itself. The certificate waits for
  that: the DNS run that creates the record queues it. StackHull reads its own list of the zone for this and does
  not ask a DNS server early, because that server would remember "no such name" for some minutes. When no record
  will come (the address of the name is not proven), the certificate is still tried once after the DNS run.
  A wildcard record that someone else adds does not release a waiting certificate at once; the daily check does.
- With `dns.mode = review`, the certificate is tried at once, as before, and again when you approve the new
  record.
- When the preflight still finds no address, StackHull tries again after about 10 minutes, at most 5 times, and
  then goes back to the 24 hours. You get one `cert_failed` notification, after the last of these tries. This
  applies to `auto`, and in `review` mode after an approval.
- With `dns.mode = off`, nothing changes: create the record first, then run `hull cert issue --name <host> --wait`.
- While DNS is [on hold](operator/dns.md#one-install-per-zone), a new name gets no record from a run, so its
  certificate is tried at once and the failure is reported. Renewals with the DNS challenge go on as usual. Renewals
  with the HTTP challenge work only while the name points to this machine; doctor `dns.machine` warns from the start.

The very first certificate of a new install is still yours to start (setup wizard, Settings or
`hull cert issue`), or the daily check starts it.

## The swap and the restarts

A new certificate is put in place under one lock, so nothing serves a half-written state:

1. The new version is written next to the old one (`certs/<name>/v<N+1>/`).
2. Traefik is pointed at the new version.
3. **Edge check:** the manager connects to the published HTTPS port and compares the served
   certificate with the new one. If it does not match, Traefik goes back to the old version, the
   new one is deleted, the certificate is marked failed and you get a `cert_failed` notification.
   Nothing else moved.
4. `current` is switched to the new version, and old versions are pruned (two are kept).
5. **Consumers**, one at a time: each is **really restarted** (plex, stalwart, sftpgo and adguard read the
   files at start), health-checked, and its TLS ports are checked against the new certificate (plex
   32400, stalwart 993 and 465). A failing consumer is notified and skipped; the job fails at the
   end and the daily safety net retries.
6. You get a `cert_renewed` notification.

A crash in the middle is resumed when the manager starts. A daily safety net compares what each
endpoint serves with `current` and repairs a stale consumer.

Before the swap waits for its lock, a certificate the CA has just issued is kept in
`certs/<name>/issued/` (same permissions as a version). If the manager stops, the job is cancelled or
the lock wait fails, the next issue swaps that certificate in without placing a new order, and the
manager queues that issue when it starts. The kept copy is removed once its version is stored and
served. It is also removed when it no longer fits (wrong key, names missing, expired, other staging
setting) or when its swap has failed twice. After the first failed swap it waits out the 24 h backoff
like any failed issue.

Just before lego runs, the certificate records an unfinished attempt. If the manager dies inside
lego, that record stays visible in the status and engages the 24 h backoff instead of ordering again
at once. While the issue is still running it does not count as a failure.

A raw TCP route is not a consumer and does not change any of this: the edge forwards the connection to the
app without terminating TLS, so the app keeps its own certificate decision (Plex serves its `plex.direct`
chain or the StackHull certificate for `plex.<domain>`) and the render never touches the certificate files.
The swap restarts Plex and verifies 32400 as above; the raw route serves again afterwards.

## Stalwart 1.x takes the StackHull certificate

On Stalwart generation 1 (see [apps.md](apps.md)) StackHull mounts its certificate (`/opt/certs/current/fullchain.pem`
and `privkey.pem`) into the container and registers it as the default certificate over JMAP; the built-in ACME of
Stalwart is off, so one component renews and StackHull restarts the consumer on a swap as before. The upgrade's verify
step compares the leaf served on 465 and 993 with the StackHull one and rolls back when they differ. Generation 0 keeps
its `config.toml` certificate keys.

## DNS-over-TLS and DNS-over-QUIC (AdGuard)

AdGuard serves all three encrypted transports through the app's own name, and each device is told apart by a
ClientID:

- **DoH:** `https://adguard.<domain>/dns-query/<clientid>` (Traefik terminates TLS; the ClientID is the last
  path segment).
- **DoT:** `tls://<clientid>.adguard.<domain>` (Android: Private DNS hostname `<clientid>.adguard.<domain>`).
- **DoQ:** `quic://<clientid>.adguard.<domain>`.

The ClientID is the first label of the name a DoT/DoQ client connects to: AdGuard's server name is
`adguard.<domain>`, so AdGuard's host certificate (`adguard.<domain>`) carries the nested
`*.adguard.<domain>` SAN, and with the `dns01_cloudflare` challenge the zone publishes a matching
`*.adguard.<domain>` A/AAAA record (HTTP-01 cannot validate a wildcard). The `.adguard` label is what
keeps client names out of the app namespace; the reconciler publishes no flat `*.<domain>` record (one
kept while the legacy shared wildcard certificate still serves is removed once it retires).

**Upgrading from a release that used `<clientid>.<domain>`:** the certificate reissues with the nested SAN,
AdGuard's server name moves to `adguard.<domain>`, and `<clientid>.<domain>` stops identifying a client.
Re-point each device to `<clientid>.adguard.<domain>`; DoH clients need no change. There is no flat fallback:
AdGuard has one server name, so the two schemes cannot coexist. Until the reissued certificate is mounted,
AdGuard keeps the old `<clientid>.<domain>` server name, so existing clients keep working across the upgrade;
the renewal hook switches to the nested name once the certificate carries it. The nested DNS record is created
by the normal DNS reconcile as soon as the challenge is `dns01_cloudflare` and the desired AdGuard host
certificate asks for that name — before 853 is bound, since the certificate issue needs it. A certificate
issue that runs before the record exists fails the DNS preflight and is tried again (see
[A new name and its DNS record](#a-new-name-and-its-dns-record)).

**Automatic on a fresh install**. When AdGuard was set up through its first-run
wizard by StackHull (not adopted or migrated from v1) and the certificate challenge is DNS-01
(`dns01_cloudflare`), the `adguard.dot_reconcile` job (about every 15 minutes, and after an adguard install or
redeploy, a certificate issue or a certificate settings change) does steps 1 and 2 for you: it queues the
AdGuard host certificate (on a legacy host without host rows it turns `certs.wildcard` on and queues
`default` instead), adds `adguard` to `certs.consumers`, waits until AdGuard reports a valid
certificate pair covering `*.adguard.<domain>`, and binds 853/tcp and 853/udp with one redeploy, **only once
AdGuard's allowed clients hold at least one ClientID** (Settings, DNS settings, Access settings in AdGuard).
While that list is empty it never binds 853, so your resolver is never opened to anyone. It reads the list only to
count ClientIDs, from the stored `AdGuardHome.yaml`, and never changes it. Each step is recorded in the activity
log (`adguard.dot.*`, counts and ports only). It runs once: if you later unbind 853, turn the wildcard off or
drop adguard from the consumers, it records that and leaves it. Under http-01 it changes nothing (the challenge
is never switched) and `hull doctor` says so as `apps.adguard_dot`. Step 3 (the router forward) always stays
yours; the forward notice tracks it.

A non-empty **allowed clients** list is AdGuard's allowlist mode: it answers only the listed entries, so a
ClientID alone refuses every other client, your LAN included. Add the LAN subnet(s) next to the ClientIDs (or
keep the list empty while 853 is unbound); `hull doctor` reports the state as `apps.adguard_dot` and warns while
the list holds ClientIDs but no subnet entry, before and after the bind. An unbind is recorded as
`adguard.dot.unbound`; the job stays in its terminal `done` state and the doctor goes quiet.

1. Use DNS-01 and add `adguard` to `certs.consumers` (its host certificate carries `*.adguard.<domain>`).
2. Bind 853/tcp and 853/udp for adguard (`hull network bind` or Settings).
3. On the router, forward 853 tcp and udp to the host (IPv4 dst-nat) and accept 853 tcp and udp for the
   host in the IPv6 firewall.
4. On each device: Android Private DNS `<clientid>.adguard.<domain>`; iOS and other clients
   `tls://<clientid>.adguard.<domain>` (DoT) or `quic://<clientid>.adguard.<domain>` (DoQ).

StackHull sets AdGuard's encryption settings itself (server name = `adguard.<domain>`, the certificate under
`/opt/certs/current/`, the web UI and DoH stay behind Traefik). It leaves an encryption setup that has its own
certificate alone, and it never changes AdGuard's allowed or disallowed clients (it only counts the allowed
ClientIDs): with the allowed clients empty and 853 bound by hand, anyone who reaches port 853 can use
your resolver. `hull doctor` reports the result as `apps.adguard_tls`.

StackHull enables AdGuard's plain-HTTP DoH (`http.doh.insecure_enabled`) on the configure path, so a fresh install
and an adopted or migrated AdGuard all get it: Traefik terminates TLS and hands DoH to AdGuard over HTTP. It also
adds Traefik's network to AdGuard's `dns.trusted_proxies`, so DoH clients keep their own addresses instead of all
looking like Traefik and sharing one login bucket. Until `http.doh.insecure_enabled` is on,
`https://adguard.<domain>/dns-query` answers 404; `hull doctor` reports the state (and a live `/dns-query` probe)
as `apps.adguard_doh`.

## Verify

```
hull cert verify [<name>] [--json]
```

This is read-only. It does a TLS handshake against the edge and every consumer port and reports the
served serial against the expected one. Use it after a renewal, or when a client says the
certificate is old. A mismatch found on a schedule sends `cert_verify_failed`.

## Troubleshooting

- **The issue fails on HTTP-01:** check that port 80 from the internet reaches `edge.http_port`,
  and that the A/AAAA records point at this host. `hull doctor` lists the edge ports
  (`net.privileged_ports`).
- **The issue fails on DNS-01:** check the token's zone and permission; store it again with
  `hull cert cloudflare-token`.
- **Browsers warn about the certificate:** staging is still on. Turn it off and issue again.
- See [troubleshooting.md](troubleshooting.md) for every doctor check.
