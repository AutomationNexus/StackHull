# Updates and backups

## App updates

### How a new version is found

Every 6 hours (`updates.schedule`), StackHull asks each app's registry for the digest of the
image tag it runs and compares it with the deployed digest. Registry logins come from Settings,
Registries; registries are contacted over HTTPS only (a registry on loopback may use plain HTTP).
`hull update --check` runs the check now.

```
hull update --check          # look for new digests now and list the results
hull update --check <app>    # one app
hull update <app> --dry-run  # what an update would change
```

### When updates are applied

- Each app has an **auto-update toggle** (app detail, Updates). It is **off by default for every
  app**: StackHull finds and lists updates ("update available") but applies none until you apply it by hand or
  turn the toggle on for that app. With it on, patch and minor releases apply on the schedule and a major
  never does. The upgrade to v1.2.0 switched the toggle off once for every app already installed; a toggle
  you turn on afterwards stays on.
- `updates.notify_only_default` (Settings, Updates; true by default) keeps newly installed apps off. If you
  turn it off, a new app starts with its manifest default instead. The onboarding **Updates** step asks once and
  recommends **Safe auto**, which turns this off for the apps installed from then on.
- Each app also has an **update profile** (app detail, Settings; also listed on the Updates page):

  | Profile | What it does |
  |---|---|
  | **Pinned** | Stay on the current image. StackHull stops checking the app and drops its stored offers; unpin and check again to resume. |
  | **Notify** | Never applied automatically; an available update is announced (panel, digest, notifications). |
  | **Safe auto** | Patch and minor updates at or below the tested ceiling apply on the schedule, inside the window. Majors and untested releases still ask first. Only this profile turns the schedule on. |
  | **Manual** | Never applied automatically and never announced; the Updates page still lists what it finds. |

  The old auto-update toggle is the same bit: Safe auto is on, the other three are off. Signing out of a
  profile's promise is never automatic — a major, an above-ceiling release and a held or rolled-back offer
  always need a manual, re-authenticated apply.
- Scheduled updates run inside the **update window** (`updates.window`, 03:00 to 05:00 host time
  when unset).
- `hull update <app>` updates one app now, whatever its toggle; `hull update --all` updates every app
  that has an update, respecting the toggles. `hull update --all --safe` previews and applies only the safe
  version offers (patch/minor/track, at or below the ceiling, not held) and never a digest-only move.
  The panel's **Apply all safe** button runs the same plan, after showing it.
- Once a week, a digest notification reports how many updates are available and how many are safe to
  apply; the Attention inbox shows the same split whenever an offer is waiting.
- The built-in helper images (Traefik, lego, the probes, gluetun) are never updated by the updater.
  They are pinned and follow the StackHull release.

### Version offers

Catalog apps pin an exact version. Besides the digest check, StackHull lists the registry's tags and
offers a newer release in the app's series (`hull updates ls` shows each container's running version, the
offer and why it is blocked).

- **Patch and minor** offers are applied by the schedule when the app's auto-update toggle is on, inside the
  update window.
- **A major** offer is never applied by the schedule. It is **manual**: read the release notes, then
  `hull updates apply <app> --allow-major`. It asks for confirmation (or pass `--yes`); the panel asks first too.
- **How the bump reads.** The panel colours the bump class: a patch is a quiet badge, a minor is blue
  (informational), a major is amber. Red is never used for a bump class — it marks a **warning the move
  carries**, a breaking change or a required migration, so a routine major is not made to look broken.
- **A warning the move carries** has two sources. The app's definition (`update.risks` in its `app.yml`) names a
  release version at which the app's own notes say something breaks or its data is migrated; that entry is
  curated against the notes, so it outranks anything read from them (one exception: a migration read from a
  note outranks a curated breaking entry, because a migration is the stronger warning). An update that crosses
  several such entries shows all of them, the oldest first. And an app whose
  definition names a source (`update.notes: {provider: github, repo: owner/name}`) can have its real upstream
  release notes read from GitHub: `hull updates notes <app>` (or the "Read release notes" disclosure in the panel,
  on the Updates page and in an app's Actions tab, shown only where a source is defined) gives the notes for the
  newest five releases the offer crosses, and a `Breaking:` or `Migration required:` line in **any** release the
  offer crosses — shown or not — becomes the red banner. The read is **only ever on request**: the
  scheduled check never fetches a note, an answer is kept for six hours (`--refresh`, or "Check for newer
  notes", asks GitHub again, at most once a minute), a failed re-read keeps showing the last notes read, marked
  with when they were read and why the newer read failed,
  pre-releases and drafts are left out, and the text is always shown as plain
  text, never HTML. An app with no source shows only its configured link, if it has one.
- **Tested ceiling:** every catalog app records the newest version line StackHull has tested
  (`update.ceiling` in its `app.yml`). A newer release is still listed, as "not yet validated", but is never applied
  automatically. The tiers:

  | Tier | Meaning | Applied by the schedule | Manual apply |
  |------|---------|-------------------------|--------------|
  | validated | at or below the ceiling | yes (toggle on, patch or minor) | `hull updates apply <app>` |
  | untested | above the ceiling | never | `hull updates apply <app> --allow-untested` (confirms; `--yes`) |
  | known break | the app's definition blocks it | never | refused, with the reason |
  | exempt | rolling builds and helpers carry a reason instead of a ceiling | as validated | as validated |

  `--allow-untested` is independent of `--allow-major` (a major above the ceiling needs both) and is not accepted
  for `--all`. The panel asks for your password again for it, like a major. A host already running above a ceiling
  is untouched and never downgraded. `hull doctor` reports `updates.ceiling`: ok with a note for each untested offer,
  `warn` once one has waited over 60 days. Update StackHull first: a newer release may already validate it.
- **Blocks:** a release the app's definition blocks is never offered, and StackHull never goes to a lower version.
- **Skip:** `hull updates skip <app> <tag>` stops offering that version.
- **Hold:** `hull updates hold <app> <tag>` stops the schedule from applying it; only a manual apply takes it.
  `hull updates unhold <app>` clears the hold.
- **Floating tags** (`latest` and similar): a new digest on such a tag may be a new major, so StackHull first tries to
  identify the release the digest is. An identified release follows the rules above. A tag it cannot identify
  is **manual only**: the schedule never applies it, and a manual apply moves it onto the pin's track without
  passing a block. Because the running version is unknown, that move may be older than what runs now: it needs
  the same confirmation as a major (`--allow-major`; the panel says "the running version could not be
  identified").
- **Apps taken over from 1.x** keep the image they ran until their first update. StackHull shows the version that
  really runs: the release in the registry with the same digest, else the version the image's own label names, else
  `unknown`. A tag can be built again after the image was pulled, so the label is believed although the registry has
  another digest under that version now; a version the registry does not list at all is not. The step of an offer
  counts from that version. `unknown` needs the same confirmation as a major, and
  neither the schedule nor **Apply all safe** takes it. Finding the version recreates no container. The label
  `io.stackhull.tag` on a running container can still name the catalog's version until the app's containers are
  next recreated for another reason.
- **Containers without version offers** (some sidecars): when a StackHull release raises the pinned tag, the
  container keeps its image and the tag that image was pulled under until the update is applied. The new image is
  offered as a digest update. There is no version to compare, so the step can be a major: the schedule and
  `hull update --all` leave it alone; start it with `hull update <app>`. A new build under the pinned tag is applied by the
  schedule as before. `hull update --all` names the apps without a version to compare under its list. An app from 1.x
  without version offers also waits for you, is listed as `unverified` and needs `--allow-major`.
- **`series_mismatch` after the upgrade to v1.2.0:** a floating-tag app installed before it has no recorded
  release yet and can show this notice until its next redeploy or update relabels it. It applies nothing; a
  redeploy clears it.
- **Re-auth:** in the panel, applying a major or unverified offer, skip, hold and unhold ask for your password
  again when your last sign-in is not recent.
- The schedule notes the major and held offers it left alone in the activity log, once each.

### What an update does

One job per app, under the app's lock:

1. **Pull** the new images by digest. A failed pull ends the job with nothing changed.
2. **Snapshot** the app's compose project and config.
3. Render the compose project with the new digests and start it.
4. **Verify** that the containers were recreated on the new digest, then the **health gate**
   (every container running except a non-essential metrics exporter, the app's health probe answering).
5. On failure, **roll back**: restore the snapshot, start the previous digests (kept locally, so no
   pull is needed), check again, and send `update_rolled_back`.

Config the app writes between the snapshot and the health verdict is lost if the update rolls back.

**Quarantine:** after a failed scheduled update, the app is skipped for 15 minutes, doubling after
each further failure, up to 24 hours. A manual update ignores the quarantine, and a success clears
it.

**Roll back by hand** (asks for re-auth in the panel):

```
hull update <app> --rollback
```

Everything the app stored since the date of the snapshot is replaced, for example mail, passwords or
accounts. A path the app's snapshot leaves out (a cache, for example) is not put back; the old version runs
on the present data there. The preview names the date and those paths.

The replaced folder is not deleted. It is kept beside the app's folder as
`<folder>.hull-before-rollback-<job>` (inside it as `.hull-before-rollback-<job>` when the app's folder is a
mount point), so you can take single files out of it. The job log and the activity list show the path. Backups
leave it out. The next successful update of the app deletes it, a scheduled one too, so copy what you need
first; you can also delete it by hand. A rollback needs free space for both folders and does not start without it.

A rollback that fails or is cut off leaves such a folder too, and it may hold the only copy of the app's newer
data. StackHull never deletes that one: the job log names it, and you delete it when you no longer need it.

**A rollback that failed or was cut off has to be run again**, the update's own one too. Until one ends well, the
version and the data of the app may not fit, so StackHull refuses a redeploy and an update with "The last rollback of `<app>` did not finish. Roll it back
first.", and Needs attention shows "Rollback of `<app>` did not finish". The next run uses the same snapshot. It finds
the folder the cut-off one had moved, takes the paths the snapshot leaves out from there, and keeps that folder.
Nothing is refused when the update's own rollback had put the old data back and only the start of the old version
failed, or when a redeploy or a rollback of the app has succeeded since. Release 2.4.2 did not record whether the data
was back: such an app is free when its containers are the old version's.

A rollback is refused, with the reason, when the app's VPN was turned on or off since the snapshot, or when the
snapshot would bring back a port, a network or a fixed address the present settings no longer have. Nothing is
stopped then.

When the snapshot is older than 24 hours the command asks you to type `roll back <app>`. `--yes` does not
replace the phrase; a script passes it: `hull update <app> --rollback --confirm "roll back <app>"`.

The rollback re-applies the newest snapshot of a completed update, or of an update the manager stopped in the
middle of (a crash or restart while it ran, including while the update's own rollback was putting the old
version back). An interrupted update is never restored on its own: the stack on disk, the config and the
containers may be any mix of the old and new version while the app's record still names the old one. Needs
attention shows "Update of `<app>` was interrupted", and the rollback preview warns about it.

**Do not redeploy an app whose update was interrupted: roll it back first.** The new version may already have
changed the app's data, and a redeploy would start the old version on it. StackHull therefore refuses a redeploy,
an update, and a change that needs a redeploy (exposure, closing legacy ports, detaching a network, a new secret,
the move to the stack network) with "The last update of `<app>` was interrupted. Roll it back first." It also names
[the section to read](#when-a-rollback-is-not-possible) when the rollback is refused too. A start is refused only when
it would have to make a container anew. A scheduled update skips the app. When a redeploy was refused, for example one
for a new certificate, StackHull queues one by itself after the rollback.

If the rollback is refused because you changed a VPN, port or network setting, set it back first; the setting is
saved even though its redeploy is refused. When no setting helps, see
[When a rollback is not possible](#when-a-rollback-is-not-possible).

An interrupted update stays the restore point, and the item stays, only while all of these hold:

- the app's active deployment is still the one the update started from;
- no redeploy or rollback of the app has succeeded since the update stopped (or since a rollback of it
  started). A rollback that does not finish leaves it in place, so you can run it again. A backup restore
  does not end it: a restore puts back the config only, never the stack or the images. A redeploy never
  puts the old config back either; only the rollback does;
- when the manager stopped during the update itself (not during its rollback): the stack on disk is not
  back on its recorded render. A redeploy that reused the active deployment puts it back there, as does a
  stop before the new stack was written.

Once one of these no longer holds, `--rollback` uses the newest completed update's snapshot, as if the
interrupted update had never run, and its snapshot is removed by the usual cleanup. The item is hidden
while an update or a rollback of the app is queued or running.

What each end of an update or a rollback means:

| What happened last | Redeploy, update, changes that need a redeploy | Needs attention | What to do |
|---|---|---|---|
| The update ended well | Allowed | Nothing | Nothing; `--rollback` goes back |
| The update was cut off, or its own rollback was | Refused | "Update of `<app>` was interrupted" | Roll back |
| The update's own rollback ended well | Allowed | Nothing | Nothing; the old version runs |
| The update's own rollback failed before the old data was back | Refused | "Rollback of `<app>` did not finish" | Roll back |
| The update's own rollback failed after that | Allowed | Nothing from this list | Start or redeploy the app |
| A rollback by hand ended well | Allowed | Nothing | Nothing; the replaced folder is kept |
| A rollback by hand of an update that had ended well failed or was cut off | Refused | "Rollback of `<app>` did not finish" | Roll back again |
| A rollback by hand of an interrupted update was cut off | Refused | "Update of `<app>` was interrupted" | Roll back again |
| A rollback by hand of an interrupted update failed | As after the update's own rollback | "Rollback of `<app>` did not finish" while refused | Roll back again, or redeploy when that is allowed |

"Refused" never covers a stop, a start or restart of the containers there are, a backup, or the removal of the app
(which keeps its config and data and ends the state). Roll back before you remove an app you want to install again: a
new install may start the older version on data the newer one changed. When the rollback is refused too, the way out is
[by hand](#when-a-rollback-is-not-possible). StackHull keeps the snapshot as long as the row says "Refused".

Image cleanup keeps the digests of the current and the previous deployment, so a rollback never
needs a pull. It never runs a blind `docker image prune`.

### When a rollback is not possible

Some refusals cannot be undone by a setting: StackHull itself moved the app to another network since the snapshot,
a newer app pack no longer has a port, or the snapshot cannot be read. When the update had ended well there is
nothing to do: the app runs, and a redeploy and an update work. When Needs attention shows the app, a redeploy and an
update stay refused until you decide by hand which data to keep. Look first whether the item names a folder of an
earlier try: it may hold the only copy of the app's newer data.

1. Move the folder `snapshots/<app>/<job>` out of StackHull's state folder (the item names the job). Do not delete it:
   it is the only copy of the data from before the update. A redeploy and an update then work again.
2. Choose the data:
   - **Keep the data as it is now.** If the app's folder is missing or mixed, stop the app and put the folder the item
     named in its place. Then update the app by hand (`hull update <app>`), so that the new version runs on the data it
     may already have changed. A redeploy would start the old version on it: use it only when no update is offered.
   - **Go back to the data from before the update.** Stop the app, rename its folder, make an empty one with the same
     name and owner, and unpack `config.tar.gz` of the moved snapshot into it. Copy the paths the snapshot leaves out
     from the renamed folder. Then redeploy the app (`hull redeploy <app>`).
3. Delete the moved snapshot and the renamed folder only when the app has run well for a while.

## Generation upgrades

An update never moves an app to a newer **generation** (a manifest for a change an update cannot make, such as a
one-way storage migration); the block says "use `hull app upgrade <app>`". That upgrade is manual and one-way: a
pinned snapshot first, a 7-day rollback window (rollback stays possible until you finalize; `hull doctor` warns after
7 days), and `hull app upgrade <app> --finalize` to release the snapshot. See
[apps.md](apps.md#app-generations-and-the-one-way-upgrade).

## Self-update (the manager)

```
hull self-update --check              # the exact target, its bump, its release notes, the rollback
hull self-update                      # install exactly the target --check showed
hull self-update --version 1.2.3      # a specific release
hull self-update --notes              # what changed since the last update (marks it read)
hull self-update --rollback --confirm # return to the version the last update replaced
```

Or from the panel (Updates; asks for re-auth). An update installs exactly the version shown
(`current -> target`, pinned), never "whatever is newest when the job runs". For another release, open
**Choose a specific version** on the StackHull updates page. The steps:

1. Install the new release into a **new venv**, hash-checked against PyPI.
2. Run `hull selftest` in the new venv (imports, app definitions, database migrations on a copy,
   settings). A failure removes the new venv and changes nothing.
3. A finisher stops the service, backs up `hull.db`, switches to the new venv and starts the service.
4. It waits for the panel to report the new version. On failure it switches back, **restores the
   database backup**, restarts and removes the failed venv.

When the finisher is killed, systemd starts it again and it goes on where it stopped. After a server restart it is
gone; StackHull then closes the record by the version that runs, with the reason `interrupted`: `ok` when it is the new
one, `failed` when it is the old one. What to do in each case, and the way back by hand when the new version does not
start, is in [troubleshooting](troubleshooting.md#a-stackhull-update-was-cut-off).

Two venvs are kept. A target that is not newer than the running version is refused, and a
self-update is refused while a migration is running.

**Offline:** `hull self-update --wheel <file> --find-links <dir>`. A local wheel is accepted only from
the CLI on the host. It has no published hash to check, so use a wheel you trust.

### The stack-network migration

The release that introduces per-stack networks (v1.7.1, [networking.md](networking.md#the-stack-networks)) moves
every installed app onto its stack's bridge automatically, in one gated job. Nothing extra is needed: the job starts
by itself on the next start and resumes on its hourly retry. What it does, the operator window and how to re-run it
are in [The stack network migration](#the-stack-network-migration).

### Automatic self-update (off by default)

Settings, Updates, `updates.self_update_auto`. Turning it **on**, or changing `updates.window`, asks for
re-auth in the panel (turning it off does not). When it is on, a check every 15 minutes installs a newer
release by itself (actor `scheduler`) only when **all** of these hold:

- the release is a **patch or minor** bump. A **major** release is always installed by hand;
- it is a final `X.Y.Z` (no pre-release, no local build) and none of its files is yanked on PyPI;
- it has been on PyPI for at least **24 hours**;
- the **update window** is open with at least **10 minutes** left;
- no job is queued or running, no v1 migration is running or unfinalized, no app switch is running or
  interrupted, and no app generation upgrade is running or needs a restore;
- that release has not failed **after its swap**, been rolled back or been rolled back from before. A try
  that failed earlier (network, index lag, busy, the build or the selftest) is retried by the next check.

Right before the service is switched, the job checks again: an automatic run all the busy gates above and
the window, a manual run the other jobs. If one fails, the run ends `failed` (`busy` or `window_closed`)
and the running version is left as it is.

`hull self-update --check` and the panel say what holds it now (for example "the release is less than 24
hours old", or which result suppresses a release). The status shows what was read already and never asks
PyPI itself; a release the scheduled check has not read yet shows as "not checked". The check never queues
an app generation upgrade; those stay manual. Whether the setting is on or off, you get one
`self_update_available` notification per new release.

### Release notes

The release notes ship inside the package, one section per version. After an update the panel and
`hull self-update --notes` show the sections from the version you came from up to the one you run, once.
Before an update, `hull self-update --check` (or "Check for updates" in the panel) reads the target's notes
out of its published wheel. The wheel is downloaded from the PyPI file host with a size cap and one 30-second
deadline for the whole download (no proxy, and a redirect is refused), checked against its published sha256,
and read in memory; a wheel with more than 5000 entries is refused before its zip is opened, and control
characters are removed from the notes. Nothing from it is run. When that is not possible, the notes appear
after the update.

The target's bump class (patch, minor, major) is shown as a coloured badge — quiet, blue and amber — and a
release's notes can carry a **warning marker**: a line that starts with `Breaking:` or `Migration required:`
(a bullet and bold are allowed, so `**Breaking:** ...` counts). A marker makes the update red in the panel and
prints a warning in `hull self-update --check`, because the data or an interface changes in a way that a rollback
does not undo. A migration line is the strongest: back up before you update. The word "migration" inside an
ordinary sentence is not a marker — only a line that starts with it counts.

### Rolling back an update

`hull self-update --rollback` (add `--confirm` in a script), or the panel. It is manual only and goes **one
step back**: to the version the last successful update replaced, whose venv is kept.

- When the update **migrated the database**, the pre-update copy is restored, so every setting changed since
  the update is reverted and jobs and activity since the update are lost. The live database is backed up
  first. The preview gives the counts.
- A rollback is **refused** after an app install or removal, an app switch, an app generation upgrade or a
  v1 migration since the update. A database restore cannot undo those.
- A rollback that **restores the database** is refused when risky ("refuse if risky"): after any job since
  the update that is not a read-only check (the reason lists the job kinds; the allowed ones are the health
  sweep, the forward, VPN, login and credential checks, the image update check, the drift check, the mount
  reconcile and self-update itself, plus the housekeeping every restart runs: the certificate safety net,
  job pruning, the edge reconcile and the profilarr check), and when the admin password, TOTP, the recovery
  codes or the sessions changed since the update (`security_changed`; a logout counts): a restore would
  bring back the old ones. The login guard, the AdGuard DoT/DoQ reconcile, the DNS reconcile, the links sync
  and the VPN boot check are allowed only while their recorded runs changed nothing (no login-off edge
  change, no AdGuard DoT step, no DNS record or LAN rewrite applied, no link change, no tunnel fixed);
  otherwise the reason names the kind and why. A run whose result cannot be read counts as a change.
- A rollback is also **refused** while an installed app is stored on the `sso+strict` login mode
  (`strict_login`): the release a rollback returns to cannot render that mode, so the edge config,
  certificate renewals included, would stop. The reason names the apps; switch each one to `sso+bypass`
  or `app`, then roll back.
- The preview **warns** when titles may still have the tag `virtual-ready` and the older version does not know it: that version
  never takes the tag off. First stop the Maintainerr rules that use it, then
  [turn it off](storage.md#a-tag-for-titles-that-can-be-streamed).
- The rollback checks all of this again right before it stops the service. If something changed, it ends
  `failed` with the reason and nothing is touched.
- The old version must come up healthy. If it does not, the newer version and its live database come back.
  If putting them back fails, the service is started all the same and the error is recorded.
- An update that ended `ok` with the reason `interrupted` can be rolled back too. All refusals above apply to it, and
  one more: when its database copy is damaged. Then restore a [backup](#restore-the-manager) made before the update.
- A rollback that a server restart cut off before its switch ends `failed`, reason `interrupted`, and the newer version
  runs. Start the rollback again. If the old database was put back already, the changes made since the update are only
  in `selfupdate/<rollback time>/hull.db`; see [troubleshooting](troubleshooting.md#a-stackhull-update-was-cut-off).
- It is recorded as `system.self_rollback`.

The last three `hull.db` backups under `selfupdate/` are kept, plus the one a rollback needs and
the newest one that holds changes a cut-off rollback lost.

## The stack network migration

The release that introduces the per-stack networks (1.7.1) moves every installed app off the shared
`stackhull` network onto its own stack network (`hull-<stack>`, see [networking.md](networking.md#the-stack-networks)).
It does this once, as the `net.segment` job; after that no update changes an app's network by itself (every other
update only *reports* a redeploy it makes necessary, as a doctor warn and a link checklist step).

The automatic self-update does not hold this release back: on a 1.6.x host `updates.self_update_auto` may install the
minor bump unattended, exactly like any other minor release. The migration then starts by itself on the next start,
and the hourly retry resumes it while it is pending or partial. A fresh host has nothing to move and gets the stack
networks at setup.

- It moves apps **stack by stack and app by app**. Each app is health-gated after its move; one that fails the gate
  is put back from its snapshot (`rolled_back`), one that cannot be put back is `failed`, and the job goes on with
  the next app. A retry re-attempts both.
- It is **resumable**: every step is recorded, so an interrupted run continues where it stopped.
- It runs in **an operator window**: the job holds the network lock and every app lock for its whole run, so other app
  jobs (install, update, restart, redeploy) queue until it ends. Plan a quiet period; a cancel leaves the migration
  `partial` for the next retry.
- `hull doctor` reports it (`net.segmentation`): it warns while an installed app is still on the shared network, and
  warns, naming it, for an app that rolled back or has not moved yet; it **fails** only for an app whose move could
  not be put back. The fix is to re-run the job (`hull net segment [--retry]`), which also lists each app's state.
- Nothing is deleted: the shared network stays (it is the core network), and an app's old address is simply released.

What it does, in order:

1. **Preflight.** It refuses, touching nothing, when Docker Engine is older than 28, when IPv6 mode is `routed` without
   a delegated prefix, when there are not enough free IPv4 `/24`s, when a job is queued or running for an installed
   app, or while a self-update or v1 migration runs.
2. **Networks, then the edge.** It stores and creates the stack networks, then redeploys Traefik so every stack network
   is routable before any app leaves the shared one.
3. **`hull-observe`.** If the 1.6.1 `hull-observe` is still the IPv4-only network, its members are stopped, the network is
   recreated from its stored row (the one network StackHull ever recreates) and the members come back up. If the removal or
   the create fails, the old network is kept or restored and the members are put back on it; no app moves.
4. **App by app.** Each app's rendered stack is snapshotted, redeployed onto its stack network, health-gated and
   recorded `segmented`. An app that is stopped is created on its stack network now and starts there later. Stalwart's
   gate also makes a PROXY-protocol round trip through Traefik's IMAPS entrypoint.
5. **The shared tunnel** is re-rendered and its members are health-checked.

When every app is `segmented` the phase is `done`; otherwise it is `partial` and is retried about hourly (with jitter).
`hull net segment` runs it by hand and lists each app's state. The pre-migration snapshots are kept under
`snapshots/_netseg/` for the rollback.

**Rolling back across the migration.** If you `hull self-update --rollback` to a version that does not know stack
networks (1.6.1 or earlier), the rollback puts every app back on the shared network, in the 1.6.1 layout, *before* it
switches versions — the old version renders only that layout. A rollback to a version that has the model leaves the
stack networks in place. The network change is not part of what a normal update rollback undoes; it has its own step.

## Backups

### What is backed up

- the manager: `hull.db` (an online copy), the secrets, the rendered compose projects, the Traefik config and
  the certificates;
- each app's **config** (its directory under `config_root`, with the app's own exclusions; Plex
  leaves out its cache and metadata).

**Media and other data under `data_root` are not backed up.** Back them up with your own tools.

### Where, when and how long

| Setting | Default | Meaning |
|---|---|---|
| `backups.schedule` | `03:30` | Daily, host time; unset turns the schedule off |
| `paths.backup_target` | `backups/` in the state directory | A local directory, which may be a network mount |
| `backups.retention` | 7 daily, 4 weekly, 6 monthly | Grandfather-father-son retention |
| `backups.include_manager_db` | `true` | Include `hull.db` |
| `backups.encrypt` | `true` on a fresh install | Encrypt sets at rest |

Before a set is written, the target is checked: it must be an absolute path outside `config_root`,
and a file created in it must be owned by root with mode 0600 (a root-squashing NFS export fails
this). Declare a network-mounted target in Settings, Storage, so a backup never writes to the
local disk under an absent mount (see [storage.md](storage.md)).

```
hull backup run                        # every app and the manager, now
hull backup run --app sonarr           # one app
hull backup run --pin --label before-change
hull backup list
```

One backup runs at a time. The same request while it runs (same apps, pin and label) follows the running job; a
different one is refused with "Another backup is running". The nightly backup tries again every five minutes.

**Pinned** sets (`--pin`, and the backup the migration takes) are never pruned.

Retention runs after every run that leaves a set (`ok` or `partial`). It counts full sets (every app
and the manager) apart from single-app sets (`--app`, and the snapshots taken before an update), so
a burst of single-app sets never pushes out the full sets a manager restore needs. "7 daily" keeps
the 7 newest sets of each kind, not 7 calendar days.

### Verify, export and copy a set

```
hull backup verify <set>                                   # read every archive back (a job)
hull backup verify <set> --key-file /root/recovery.key     # an encrypted set
hull backup export <set> --out /media/usb/backups.tar      # one tar for an off-site copy
```

Verify is a restore drill. It checks each archive's size and SHA-256 from the set's `index.json`,
then reads every member of every archive back — proving the compression stream and every file are
complete — without extracting anything or touching Docker. A truncated or corrupt archive is named
before you need it; each archive's outcome is kept in Activity. The panel's Backups page runs the
same drill (Verify) and mints a one-time link for Export, so a browser can download the tar without
sending the administrator's session through a plain link.

Export writes `index.json` and the set's archives as a plain tar. The member archives are already
compressed (and encrypted when encryption is on). To restore from an export, unpack it into a
directory named after the set id — the set refuses to load under another name:

```
mkdir <set> && tar xf <set>.tar -C <set>
hull backup restore <set> --manager     # or --app, run on the new host as root
```

Unpack it under the configured backup target (`paths.backup_target`). After a manager restore the
database still holds the old host's paths for its sets; an `--app` restore that does not find a set
at its recorded path looks for it under the configured target and records the new path.

### Copying app databases

An app that keeps SQLite databases is copied online, without stopping it. The copy runs in an
isolated child process. When it cannot prove that the database files belong to the app, or the copy
times out, the app is stopped for the copy instead and started again afterwards. An app recorded as
stopped whose main container was already down (only a sidecar was still up) stays stopped; an app
whose main container was running is always started again, and so is an app whose main container
Docker could not report on. That set stays `ok`;
the index records the method `stop` for those files.

When an app is stopped for its copy, StackHull lists its files after the stop, so the set also holds
what the app writes while it closes. An app that keeps running can replace or remove files during
the copy. A replaced file is stored in its new form; a file that is gone is left out and named in
`index.json` (`vanished`). A file that turned into a link or something else is left out too
(`refused`). That is normal for a running app, and the set stays `ok`.

A set is marked `partial`, and a notification is sent, when:

- the stop itself fails (no copy is taken) or the app does not come back healthy after it;
- a database had to be left out;
- any other file is missing from the copy although the app was stopped.

When the newest set failed, or no set has completed for 48 hours (also when no new one was started), the panel
shows "Backups need attention" and one `backup_stale` notification is sent. The next one comes only after
a good set and a new problem. It counts as sent once one channel has delivered it: when every channel failed,
it is sent again a day later, at most 14 times. When no channel has the event, it is sent within about an hour
after you give the event to one. A notification channel that existed before this event was added has to be
given the event under Settings, Notifications.

This looks at sets of the whole host, not at a copy of one app, and only while a backup schedule is set. As long
as no set has ever completed, the 48 hours count from the oldest attempt that the Backups page still lists. A host
that has never started a set gets neither the item nor the notification, so run the first backup yourself
(`hull backup run`) and check that it completes.

A symlinked app config root is never followed: that app's archive fails with an `ArchiveError`.

### Encryption and the recovery key

With `backups.encrypt` on, every set is written as AES-256-GCM chunks with the secret `backups.key`.
The key is kept on the host and never written to a set or the target.

```
hull backup encryption status
hull backup encryption on              # or off
hull backup recovery-key               # print the key once, store it offline
hull backup recovery-key --ack         # record that you saved it
```

**Save the recovery key.** If the host is lost, an encrypted set cannot be read without it.
`hull doctor` warns (`backups.recovery_key_unsaved`) until you acknowledge it, and fails when
`backups.key` is missing while encryption is on. The key is created when you finish the first-admin
setup in the panel, so on a fresh install before that step the check only warns.

An install that existed before encryption was added keeps writing plain sets until you turn it on;
a plain set is never re-encrypted.

### Restore an app

From Settings, Backups, or:

```
hull backup restore <set> --app <app> --dry-run
hull backup restore <set> --app <app>
```

The restore is a job (asks for re-auth in the panel). It stops the app, puts the config back,
restarts the apps that mount it, runs the app's setup steps again and re-syncs its links.

If StackHull stops in the middle of a restore (a power cut, for example), the next start puts the previous config
folder back when the restore was still moving folders. The app is not started then: start it yourself, and restart
the apps that use its folder. If the restored data was already in place, or something wrote to the app's folder since
(or StackHull cannot rule that out), nothing is moved: **Needs attention** names the folder with the data from before
the restore (`.hull-pre-restore-<App>-<time>`, beside the app's folder, or inside it when that is a mount point).
It is also kept and named there when the disk reports a write error at the end of a restore: check the disk then.
Delete it when you no longer need it. While an app's own folder is missing and such a folder is there, StackHull does
not start, redeploy, update or restore the app; the message says how to put the folder back. A folder that ends in a
number instead of a time comes from a rollback of an update that was cut off: run `hull update <app> --rollback`.

### Mail

Stalwart keeps the mailboxes, calendars and contacts in its config, so a backup of the app holds them. A restore puts
**all** of them back to the state of the set: mail that arrived, and every change made, since that backup is lost.
There is no restore of a single mailbox.

Make a new backup first, so you can go back to today's state. Then do the dry run, and then the restore:

```
hull backup run --app stalwart --pin --label before-restore
hull backup list
hull backup restore <set> --app stalwart --dry-run
hull backup restore <set> --app stalwart
```

`<set>` is the older set you want back, not the one you just made.

### Restore the manager

The manager restore is **CLI only**, because the service cannot restore the process it runs in:

```
hull backup restore <set> --manager --dry-run
hull backup restore <set> --manager
hull backup restore <set> --manager --key-file /root/recovery.key   # an encrypted set on a new host
```

Run it as root on the host. It asks you to type the set id (`--yes` skips that), stops the
service, puts the state back, starts the service and waits for it to answer; if the restored
manager does not come up, the previous state is put back. It keeps a copy of the replaced state
(`.pre-restore-<time>`) and never touches the local token. A
set's directory name is its id: a copied set under another name is refused, with the name to rename
it to. After the restore, `hull doctor` shows the apps whose running state differs from the restored
definitions (`apps.drift`); redeploy them.

**On another machine, DNS is on hold after the restore.** Only one install may manage a DNS zone, so StackHull does
not move the live records to the new machine by itself. The restore says so when DNS management was in use. Stop the
old install first, or set its DNS mode to `off`: it does not learn of the release and would go on writing its own
addresses. Then run `hull dns release`, or choose **Release the hold** under Settings, DNS. Until then every DNS change waits for your review, and the names keep pointing where they point now.

A restore on the same machine normally needs no release. DNS goes on hold when the set names another machine (also
this one before its network card was replaced), when it would make DNS more active than it is now, for example from
`off` to `auto` or from `review` to `auto`, or when StackHull cannot tell which machine the set is from. Then run
`hull dns release`. One exception: when StackHull was installed again on this machine and DNS has not been
switched on since, its own set brings DNS back without a hold. So it does when the old database cannot be read. See
[One install per zone](operator/dns.md#one-install-per-zone).

If the restore itself is cut off, its parts can be mixed. The service then does not start; its log
(`journalctl -u stackhull`) names the folder with the previous parts. The apps are not affected. Run one of these as
root; both work without the service:

```
hull backup finish-restore --go-back   # put the state from before the restore back
hull backup finish-restore --go-on     # finish the restore with the parts of the set
```

`--go-on` first checks that all parts of the set are still there and that its database and secrets are whole. If they
are not, it changes nothing and names `--go-back`. The check needs free space for a copy of the database; when there
is not enough, it says so, and you can free some and run `--go-on` again. DNS is judged as after any other restore, so
it can be on hold then too; `--go-back` leaves it as it was.

A set holds no app packs. On a new host, the restore lists the installed apps that no bundled app,
custom app or pack on this host defines. Add the pack that provides each with `hull pack add`, then
redeploy the app or restore its config.
