# DNS management (Cloudflare)

StackHull can keep your Cloudflare zone in step with the host: the records for the panel, the apps you
publish, the mail server and a few extras. It is **off by default**. This page uses `example.com`, the
documentation prefix `2001:db8::/32` and RFC 1918 addresses such as `192.168.1.10` as examples.

## What StackHull manages, and what it never touches

StackHull manages only records it **owns**. Ownership is a tag in the record's Cloudflare comment
(`managed by Stackhull [<source>]`). A record without that tag is **foreign**:

- StackHull never edits, re-tags or deletes a foreign record on its own. A foreign record that blocks a wanted one
  (for example a different A at the same name) is listed, and *adopting* it is a review item you approve.
- StackHull never turns proxying on: it creates a record DNS-only (orange cloud off) and, when it updates a
  record you already proxied, it keeps the live proxying setting as it is rather than switching it off. It never
  touches NS, SOA or the zone's settings, and never deletes a record it does not own.
- A record StackHull owns that is no longer wanted is a **delete in review**, never automatic. A DKIM key is only
  listed (remove it by hand after checking).
- The sources: the panel and each published app (A/AAAA), manual rows, the mail set, CAA and TLSA.

Records are matched by `(type, name, source)`; a changed TTL or comment is an update in place.

The tag is read with the product name spelled either `Stackhull` or `StackHull` (`managed by Stackhull [<source>]`), so a record carrying either spelling is owned and is not rewritten just to change the spelling. Backups written with either owner value restore the same way. An update rewrites the note in the current spelling; new writes use it too.

## Families: IPv6 and IPv4

- **AAAA** comes from the host's global IPv6 (for example `2001:db8::10`). Docker bridges are ignored.
- **A** is published only when the *inside forward check* proved that the NAT forwards the port to this host.
  The public IPv4 is learned from outside; it is cached and marked stale when the last fetch failed. With no
  proof, StackHull keeps a live A of its own as it is and creates none by itself. `hull dns status` and Settings, DNS show
  the proof per port: `ok`, `no` or `unknown`.
- A proof counts only for the address it was made for, for 24 hours. When the public IPv4 changes, the A records
  of the panel, the apps and the mail host move by themselves as soon as the ports answer at the new one. Until then
  they keep the old address, and the change waits in the review queue. See
  [When the public IPv4 changes](#when-the-public-ipv4-changes). An address that could not be learned in this run is
  never written without your review.
- A manual row set to `nat` is the exception: its A follows the public IPv4 without a proof, because StackHull
  cannot test the ports of another host.

### When the public IPv4 changes

The ports are tested from the server itself, through the public address. **That test may never succeed**, even when
the server can be reached from outside: one required port is closed, or the router does not send traffic from
inside back in (no hairpin NAT, also called NAT loopback). The A records then keep the old address for as long as
you do nothing. Doctor `dns.v4_unproven` names them, and each one waits as an update in the review queue; the entry
says when the old address does not answer for this server either.

1. Run `hull forwards list` and open the ports that are missing. When they answer, the next run moves the records.
2. If the ports are open (test them from a mobile connection, not from your LAN), approve the change:
   `hull dns pending`, then `hull dns apply <id>`. This is needed again after every change of the address.
3. If the address changes often and the router has no hairpin NAT, add a manual row for the name:
   `hull dns manual add <name> --v4 nat`. Its A follows the public IPv4 without a test. The row takes over the whole
   name, so add `--v6-suffix` to keep an IPv6 address there. Then approve the delete of the old record: until
   then both A records stay in the zone, and doctor `dns.v4_unproven` warns. In `review` mode the new record waits
   too: approve it first, or the name has no address in between. The reason of the delete says so.

An A record that carries the present public IPv4 is never offered for deletion because a test failed, however often
that happens, so an approved change stays. The same holds for the record of a manual row you removed, while an app
or StackHull itself still uses the name; when the public IPv4 changes later, that record gets the same change in
the review queue. An A record with another address can be offered for deletion after
several failed tests, but only while another address of the name is live at Cloudflare (one that waits
in the review queue does not count).

## Modes

| Mode | What StackHull does |
|---|---|
| `off` | No Cloudflare call at all: no scheduled or triggered run, no write and no read. `hull dns verify`, `hull dns plan --fresh` and `hull dns import` (and the page's token check, preview and import) answer "DNS management is off: switch it to review first"; the doctor's `dns.token_scope` says the token is not checked. `hull dns plan` still shows the last stored plan. |
| `review` | Plans on a schedule and queues every change for you. Writes nothing. |
| `auto` | Applies the automatic changes (create, update of its own records). Deletes, adopts and anything touching a foreign record still wait for review. |

Every apply is guarded: a write cap per run (`dns.write_cap`, default 20; a restore past the cap needs
`--force`), a backup of the StackHull records before each apply, and no apply while the plan is unsafe. Applying
queued review items takes a backup first, checks each item against the live record and skips it if the record
changed since review; nothing in the queue applies without an explicit approval.

**Host and node moves are automatic.** When the facts explain an address change, it is one systematic move and not
a stray bulk edit: an A update whose new address is the fresh public IPv4, or an AAAA update whose old address is
outside the host's new `/64` and that lands in that `/64` with its suffix kept or on the host's own new address (a
re-addressing inside the same `/64` is not a move). Those updates pass the family-wipe guard on their own and do not
count toward `dns.write_cap`, so moving a host to a new provider or a new IPv6 prefix can update every record in
one `auto` run. Creates, unexplained updates and metadata-only updates (TTL or comment drift) in the same plan are
still counted and held when they exceed the cap, and deletes always wait for review. In `review` mode nothing is
written: switch to `auto` before an expected move (the stale-facts guard still holds any address StackHull cannot
vouch for on that run).

Storing a Cloudflare token does not change the mode. `off` is the default and makes no Cloudflare call at all,
even with the token and domain set; pick **Review** or **Auto** under Settings, DNS (or `hull dns status` to see
the current mode) when you want StackHull to plan or write records.

## One install per zone

**Only one StackHull may manage a zone.** The owner comment does not name an install, so a second StackHull on the
same zone (a restored one, a copied disk, a cloned VM) would take the records for its own. StackHull therefore
remembers which machine manages the zone: a hash of the machine id and of its network cards' own addresses.

When StackHull runs on a machine that does not match, DNS is **on hold**. In `auto` mode every change then waits in
the review queue, whatever explains it, and no DNS backup can be restored. The apps go on running. Settings, DNS,
`hull dns status` and doctor `dns.machine` say why.

| What happened | Hold? |
|---|---|
| The IPv6 prefix changed | No. The records move by themselves. |
| The public IPv4 changed | No. The records move once the ports answer there; until then [the change waits for review](#when-the-public-ipv4-changes). |
| A network card was added, renamed or put in a bond | No. |
| The real network card appeared after a virtual one (a VPN or bridge) | No. The real card counts from then on. |
| The only network card, or the machine id, was replaced; the system was installed again | Yes, until you release it. |
| StackHull was restored from a set of another machine, or its disk was copied | Yes, until you release it. |
| StackHull was restored on the machine it runs on | Normally no; yes if the set names another machine or would make DNS more active, or if StackHull cannot tell from the set. |
| The machine id or the cards cannot be read | Yes, for as long as that lasts. |
| The first run after an update from a version that did not remember the machine | No. This machine is remembered. |

A restore on the same machine normally needs no release. DNS goes on hold when the set names another machine (also
this one before its network card was replaced), when it would make DNS more active than it is now, for example from
`off` to `auto` or from `review` to `auto`, or when StackHull cannot tell which machine the set is from. Then run
`hull dns release`. One exception: when StackHull was installed again on this machine and DNS has not been
switched on since, its own set brings DNS back without a hold. So it does when the old database cannot be read.

**To release it**, first stop the other install, or set its DNS mode to `off`. **The other install does not learn of the
release**: on its own machine it is not on hold, so it goes on writing its own addresses, and the two would overwrite
each other. Then run `hull dns release` (it asks; `--yes` skips that and is needed without a terminal), or choose
**Release the hold** under Settings, DNS (asks for your password). From then on this machine manages the zone, and
in `auto` mode a run starts at once.

While the hold lasts:

- You can still approve single changes with `hull dns apply <id>`. Each one writes the live zone.
- Certificates that use the DNS challenge go on renewing: the challenge record is written by the certificate order
  itself, not by a DNS run. A new name gets no record, so its certificate order fails and says so.
- Certificates that use the HTTP challenge renew only while their names point to this machine.
- A mail key change waits for its TLSA pin, and the renewal goes on with the present key.

**What StackHull cannot see:** a copy that keeps both the machine id and the card address of the original looks like
the same machine. Give a cloned VM a new card address and a new machine id, or set the DNS mode to `off` in it
before it reaches the network. The same goes for copies made before StackHull remembered its machine.

## Changing the domain

The zone id is cached for the current `edge.domain`, so a new domain is looked up and managed in its own zone.
The records StackHull created in the previous zone stay there, still tagged with the owner comment. StackHull
remembers the zone you left (its name, id and the time of the change) and never writes to it. Review-queue rows
from the old zone may still be listed until the next run, but applying them cannot touch the old zone.

A stale A, AAAA or CNAME in the old zone can keep pointing at this host long after the move, so:

- `hull dns old-zone` (needs DNS in `review` or `auto`; while it is `off` nothing is read and the command only prints the zone id) lists the old zone's records that carry the owner comment (names masked like the other DNS
  output). It only reads: the stored token must still be able to read that zone. If it cannot, the command prints
  the zone id and says so; open that zone in Cloudflare.
- `hull dns old-zone --export <file>` writes the same records as JSON (mode 0600, no token). The file names the
  zone and the records, so keep it private.
- Remove what you no longer want in Cloudflare yourself; StackHull has no delete for the old zone. Then run
  `hull dns old-zone --forget` to clear the note.

Doctor `dns.old_zone` warns while the note exists. A host that changed its domain before this note was kept has
nothing remembered; clean that old zone up in Cloudflare by hand.

## The token

Create a Cloudflare API token with **Zone: Read** and **DNS: Edit** for the one zone. There is no separate
DNSSEC permission: the status read used by TLSA is covered by DNS Read/Edit. Store it under Settings → Certificates
or with `hull cert cloudflare-token` (reads stdin; the Cloudflare
token also used by the DNS-01 certificate challenge, secret `cloudflare.dns_token`), then check it with `hull dns verify`. It is never shown or logged. A token with
DNS write on the zone can change every record in it: scope it to this one zone and keep it out of other tools.
Doctor `dns.token_scope` verifies it and reports a 403 on a write (DNS:Edit missing).

## First enable: review, import, accept, approve, auto

1. Set the domain (Settings, Domain) and store the token.
2. Set the mode to **review** (while it is `off`, StackHull makes no Cloudflare call, so `hull dns verify` and the
   import refuse), check the token with `hull dns verify`, then `hull dns run`. Read the plan (`hull dns plan`, or Settings, DNS, Records;
   "Show records already in sync" lists what already matches).
3. **Import**: `hull dns import` reads the zone and suggests manual rows for records you already have (a NAS, a
   router, a CNAME). Accept the ones you want with `hull dns accept <id>`; the rest stay foreign and untouched.
4. **Approve** the review items you agree with: `hull dns pending`, then `hull dns apply <id...>` (needs a recent
   re-auth). Reject what you do not want with `hull dns reject <id...>`; a rejection is remembered.
5. When a run shows nothing you would reject, switch the mode to **auto**.

## Manual records

A manual row (`hull dns manual add`, or Settings, DNS, Manual) is named relative to the zone (`nas`, or `@` for
the apex):

- **host**: an IPv6 *suffix* such as `::20`. StackHull joins it to the host's current /64, so a prefix change moves
  the record with it. The A is `nat` (the public IPv4; it follows a new address at once, without a port proof), `none`, or a fixed IPv4. An optional
  **LAN address** (for example `192.168.1.20`) feeds the LAN rewrites below.
- **cname, txt, mx, srv, caa**: a fixed value (`srv`: `<weight> <port> <target>` plus a priority; `caa`:
  `<flags> <tag> "<value>"`).
- Disable a row to keep it and publish nothing; remove it and its records become a delete in review.

## The review queue

Everything StackHull will not do by itself waits in the queue (Settings, DNS, Review; `hull dns pending`): deletes,
adopts, changes that touch a foreign record, and the move of an A record to a public IPv4 that is not proven yet. A queued item is tied to the exact live record, so an approval
never moves to a record that changed since. Approving in the panel needs a recent re-auth; the CLI on the host does not ask for one. Doctor `dns.pending_review`
counts the waiting items. After an approval that deleted an A or AAAA record a DNS run starts at once. In `auto` mode it
writes the record that takes its place, in `review` mode it only refreshes the queue.

### Records a previous owner's note marks

A record that another tool tagged with a note in the same shape (`managed by <one word> [<source>]`, the word not
StackHull's own) is foreign. When it is an exact copy of a record StackHull wants (same type, name, content,
TTL and MX priority) and the note names the same source, its adopt is queued with the reason
"carries a previous owner's note (`<word>`)". It is still a review item; nothing re-stamps it by itself.
`GET /api/dns/pending` marks these rows with `restamp: true`.

- In the panel, Settings, DNS, Review queue has **Rewrite owner notes** for exactly these rows. It lists the records
  and asks first, then does what `--apply` below does.
- `hull dns restamp` lists those queued adopts (count, totals per type, names masked). It writes nothing.
- `hull dns restamp --apply` prints the count, asks for confirmation (`--yes` skips the question; without a
  terminal `--yes` is required, exit 2; answering no also exits 2) and approves exactly the listed items. It
  approves them by their item key, which covers the action, the wanted record and the live record, not by
  queue id: a queue id can be reused by a different change queued while you read the list, and that change is
  never approved this way. A backup is taken first and each row is checked against the live record, then
  skipped if it changed since review. A row under an approved key that is not a re-stamp is refused unwritten.
- The write sends the new note alone (a comment-only PATCH), so content, TTL and the proxied state are never
  touched. Right before it, the fresh live record is checked once more; a record that is no longer an exact
  copy is skipped with the reason and stays queued.
- Every row that was not applied is printed with its reason (no longer queued, changed since review, refused,
  or the Cloudflare error). The command exits 0 only when every listed row was re-stamped, and 1 when any was
  skipped or failed (exit 3: no answer in time). Run `hull dns run`, then `hull dns restamp` again to see what is left.
- The write cap (`dns.write_cap`) does not limit an approval from the queue, so `--apply` writes every listed
  row. The CLI on the host does not ask for a re-auth; the API asks a panel session for one.
- `hull dns restore` cannot put a previous note back. The pre-apply backup (a database row, listed by
  `hull dns backups`) holds the records with their old notes, but a restore only writes records that carry
  StackHull's note in the backup: in that backup the re-stamped records were foreign, so they are not restored.
  **Restoring a backup taken before a re-stamp deletes the re-stamped records**: they now carry StackHull's
  note and the backup has no StackHull record of that identity, so the restore treats them as records to
  remove (a DKIM record, or a TLSA pin an approval could not delete either, is kept). The names stop resolving
  until a run creates them again (in `review` mode only after you approve the create). The deletes count toward
  the restore's write cap.
- While DNS is `off` the command approves nothing and Cloudflare is not called.

Run `--apply` only when you mean it: it writes your zone.

## Backups and restore

Before each apply StackHull stores a snapshot of its own records (the newest 20 are kept). List them with
`hull dns backups`; restore with `hull dns restore <id>`, or under Settings, DNS, Backups (asks for your password).

A restore makes StackHull's records equal to the backup, so **it deletes every StackHull record that was added after
the backup was made**: an app published since then loses its name until the next run creates it again (in `review`
mode only after you approve it). Foreign records are never touched. A DKIM record, or a TLSA pin that an approval
could not delete either, is kept, with the reason.

- Before it writes, the panel and the command say how many records it creates, changes and deletes, and name each
  one it deletes. `hull dns restore <id> --dry-run` shows only that. The numbers are computed again when it starts.
- The command then asks. `--yes` skips the question; without a terminal `--yes` is required (exit 2).
- More writes than `dns.write_cap` need `--force`.
- A backup of another zone is refused, and `--force` does not change that. A backup made before StackHull kept the
  zone is judged by its names: each must be in the present domain. An old backup without any record is refused.
- While DNS is [on hold](#one-install-per-zone), no backup is restored. Release the hold first.

## Mail: DKIM, MTA-STS, PTR

With Stalwart installed, StackHull publishes the mail set on `mail.<zone>`: MX, SPF, DMARC, TLS-RPT, the MTA-STS TXT
and the DKIM selectors, plus the SRV and autoconfig CNAMEs.

- **DKIM** keys are read from Stalwart. While the read is unknown, DKIM records are neither created nor
  deleted. A selector Stalwart no longer serves is only listed.
  On Stalwart 1.x there is no `config.toml` to read: StackHull takes the DKIM TXT records from the domain's
  generated DNS zone file (JMAP `dnsZoneFile`), keeping the same selectors across the upgrade, so the
  published records stay valid.
- **MTA-STS** starts in `testing` (`dns.mta_sts_mode`); switch to `enforce` once the reports look clean.
- **While `mail.<zone>` has no address** in a run, the whole `mail` family is kept as it is.
- **PTR** (reverse DNS) is set at your hosting provider, not in Cloudflare. It must name `mail.<zone>`; doctor
  `dns.ptr` warns when it does not. StackHull cannot set it.

## CAA, DNSSEC and TLSA

- **CAA** (`dns.caa`, on by default) allows only Let's Encrypt to issue for the zone, with an `iodef` report
  address (`dns.report_address`).
- **DNSSEC** is turned on in Cloudflare (Zone, DNSSEC); you then add the DS record at your registrar. StackHull never
  changes it. The DNS page shows the state Cloudflare reports; doctor `dns.dnssec` validates it **live** by asking
  a public validating resolver to check the chain from your registrar's DS down to the zone's DNSKEY (the AD bit).
  A zone signed in Cloudflare whose DS is missing or stale at the registrar therefore fails even though Cloudflare
  shows it signed. When the probe cannot reach a resolver (no outbound UDP/TCP 53), doctor falls back to the cached
  Cloudflare fact.
- **TLSA / DANE** for SMTP (`dns.tlsa`, off by default) publishes `3 1 1` pins at `_25._tcp.mail.<zone>`. It
  is published only while DNSSEC is `active` and Stalwart serves a StackHull certificate. While the DNSSEC state is
  unknown, the live pins are kept as they are. Doctor `dns.tlsa` asks the public resolvers what the zone actually
  serves, independently of Cloudflare, and requires a pin for the served mail key **and** the published
  next-rotation pin; a pin set that only the manager believes in is not enough.
- **Key rollover**: the pin for the next key (`tlsa:next`) is published *before* a new certificate key is
  served, and an old pin is removed only after no served key needs it. A key change is **held** until its pin
  is live: doctor `dns.tlsa` warns `a mail key change is held until its TLSA pin is live`. A hold is normal for
  a short while after a renewal with a new key and ends by itself once the pin is published. If `dns.tlsa`
  fails (no pin matches the served key), DANE senders refuse mail: fix that first.
- Turning DNSSEC off while TLSA is on leaves the pins published (with a warning), so senders do not lose them.

## LAN rewrites

`dns.lan_rewrites` is **off by default** (Settings, DNS, "LAN rewrites"). With AdGuard Home installed and the
setting on, StackHull makes LAN clients reach a name at its LAN address (for example `192.168.1.10`) without a hairpin
through the router.

A plain AdGuard DNS rewrite answers every client, including remote DoT, DoQ and DoH users, who would be handed
a private address they cannot reach. So StackHull writes AdGuard **user rules** scoped to the host's LAN instead:

```
|app.example.com^$dnsrewrite=NOERROR;A;192.168.1.10,client=192.168.1.0/24
|app.example.com^$dnsrewrite=NOERROR;AAAA;2001:db8::10,client=192.168.1.0/24
```

The rule starts with a single `|` (exact match). The usual `||name^` form would also match every subdomain, so a
rule for the apex would answer the whole zone.

The `client` modifier lists the host's LAN IPv4 network (from its default-route interface) and, when the host
has one, its ULA IPv6 network, separated by `|`. A remote client keeps the public answer. The `AAAA` rule is
needed: a `$dnsrewrite` for `A` alone makes AdGuard answer `AAAA` empty for the name. If the host's LAN subnet is
unknown StackHull writes nothing (doctor `dns.lan_rewrites` warns).

StackHull keeps its rules between the comment lines `! Stackhull-BEGIN lan-rewrites ...` and `! Stackhull-END lan-rewrites`. It reads
your user rules, swaps only that block and writes the rest back unchanged; do not edit inside the markers and keep
both lines (a missing marker makes StackHull refuse to write). A plain rewrite of your own at the same name is a
conflict (AdGuard applies plain rewrites first) and is not changed. The wildcard `*.example.com` is never
rewritten.

Upgrading: a stored `dns.lan_rewrites: true` stays on (the settings store cannot tell a stored default from a
choice), but the first run deletes the plain rewrites older versions created (only those StackHull owns) and writes the
scoped rules instead. Turning the setting off, or the mode to `off`, removes the block on the next run. No
Cloudflare call is made for this.

## Troubleshooting by doctor check id

| Check | Meaning and fix |
|---|---|
| `dns.mode` | Which mode is on. `off` silences the other checks (`dns.token_scope` reports "DNS management is off" and makes no Cloudflare call). |
| `dns.token_scope` | No token, an invalid token, the zone not visible (Zone:Read), or a 403 on a write (DNS:Edit). Store a valid token and run `hull dns verify`. |
| `dns.drift` | The last run failed or left automatic changes unapplied. Run `hull dns run` and read `hull dns plan`. |
| `dns.pending_review` | Items wait for you: `hull dns pending`. |
| `dns.v4_unproven` | A name has no proven IPv4 forward (and no IPv6: it is unreachable). Fix the router's port forward; see [networking.md](../networking.md). Or an A record still points to an old address: see [When the public IPv4 changes](#when-the-public-ipv4-changes). |
| `dns.ptr` | The reverse DNS of the mail host is not `mail.<zone>`. Set it at your provider. |
| `dns.dnssec` | Live probe: the zone does not validate (no AD bit; usually the DS at the registrar is missing or stale), validation fails outright (fail), or the zone is unsigned while TLSA is on (warn; TLSA stays unpublished). Falls back to the cached Cloudflare fact when no resolver answers. |
| `dns.tlsa` | Live probe of `_25._tcp.mail.<zone>`: no served pin matches the served mail key (fail), the record is absent or invalid (fail), the next rotation pin is not published (warn), or a key change is held (warn). See the rollover above. |
| `dns.lan_rewrites` | Unscoped legacy rewrites from StackHull still exist (the next run removes them), the LAN subnet is unknown, the rules are not in sync, or a foreign rewrite conflicts. |
| `dns.mail` | A mail record does not follow Stalwart (a DKIM read failed, MTA-STS not served). |
| `dns.old_zone` | A domain change left a zone behind that may still hold StackHull records (warn; silent while DNS is `off`). List them with `hull dns old-zone`, remove what you no longer want in Cloudflare, then `hull dns old-zone --forget`. |
| `dns.machine` | DNS is on hold because another machine may manage the zone. See [One install per zone](#one-install-per-zone). |

A check that says the DNS run is stale or has not run means the schedule has not fired yet: `hull dns run`.
