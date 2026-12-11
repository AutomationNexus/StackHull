# App packs

A **pack** adds app definitions to Stackhull without changing the package: apps that are not in
the bundled catalog, or a private set you distribute by hand. Pack apps are first-class once
loaded — they install, update, render, link, back up and appear in the store exactly like bundled
apps.

Packs live in the state directory (`/var/lib/stackhull/packs/<id>` by default) and load at
service start. They are not downloaded by Stackhull; you place them there with `cs pack add`.

## Why packs exist

The bundled catalog ships inside the wheel. Packs are for definitions that are not public: a
private app whose image is behind a registry login, or an app you maintain yourself. The public
package never references them, and their definitions are never fetched from the internet.

**A pack's `hooks.py` is arbitrary Python that runs as root.** That is why a pack loads only
after you have seen and accepted its exact content hash — see "Trust" below.

## Format

```
mypack/
  pack.yml
  apps/
    myapp/
      app.yml
      hooks.py        # optional
      files/          # optional templates, like a bundled app
      icon.svg        # optional
```

`pack.yml`:

```yaml
id: mypack             # also the directory name
name: My apps
version: 0.2.2
description: Private apps for this host.
min_manager: 1.0.0     # optional: refuse to load on an older Stackhull
apps: [myapp]
```

Each `apps/<id>/app.yml` is the same manifest a bundled app uses, with the same validation,
privilege allowlist, login policy, host-collision rules and dependency graph. Two limits:

- a pack app may not use `group: custom` (that group is reserved for `cs custom`);
- app generations (`app.g<N>.yml`) are not supported in packs yet;
- a new pack app id may not start with `custom-` (that prefix belongs to operator custom apps); an id a
  pack already provides keeps working when the pack is replaced;
- a pack app id may never shadow a bundled app, a dev fixture app or another pack's app.

A `webhook-sink` provide declares the `webhook:` block its endpoint accepts (`fields`, optionally
`require`); a pack whose sink omits it still loads, with a warning in the log, so an app that is
already installed and linked keeps working.

Because pack apps are not in the bundled privilege allowlists, they cannot add capabilities, set
sysctls, bind the Docker socket, open the Docker API, join link networks or use `config_root`. A
pack that needs one of those belongs in the bundled catalog.

## Trust

`cs pack add` validates the tree (no symlinks, no device files, no `__pycache__`), computes a
sha256 over every file and directory name and every file's bytes, shows it to you, and asks you to
confirm. The hash is recorded in `<state>/packs/.trusted.json` (mode 0600).

At every start, each installed pack is hashed again. A pack whose hash does not match — because
someone edited it after it was trusted, or because it was copied in by hand — **does not load**,
and `cs pack list` / doctor `apps.packs` say so. Re-confirm it with `cs pack trust <id>`, which
shows the new hash before recording it.

Hooks are loaded only for trusted packs; a fixture app (`[dev] fixture_apps_dir`) still refuses
hooks entirely.

## Commands

```
cs pack add ./mypack            # validate, show the hash, ask, copy and trust
cs pack add ./mypack --replace  # upgrade an installed pack in place (re-trusts the new hash)
cs pack add ./mypack --replace --restart  # ... and restart the service so it loads the new pack now
cs pack add ./mypack.whl --yes  # a wheel/zip archive; --yes skips the prompt (automation only)
cs pack list                    # packs on disk, loaded or refused, with problems
cs pack trust mypack            # re-confirm a pack whose contents changed
cs pack remove mypack           # refuse while an app from it is installed
```

`cs pack add` asks you to type the pack id; when it is not run from a terminal it refuses unless you pass `--yes`.

Adding or removing a pack changes the files on disk; restart the service
(`systemctl restart stackhull`) to load the new registry. The panel's Settings → App packs page
lists what the service has loaded and can remove a pack whose apps are not installed.
Removing a pack (`cs pack remove` or the panel) waits for a running job on one of the pack's apps and is
refused, with nothing changed, if that job does not finish in time.

Removing a pack does not remove installed apps: remove those first (`cs remove <app>`), so their
config and data are handled by the normal uninstall path. A pack app removed from the catalog
while installed would leave its stack unrenderable — Stackhull refuses that.

## Upgrading a pack

`cs pack add <path> --replace` upgrades a pack in place, also while its apps are installed. It is
refused only when the new version no longer provides an app that is installed (`cs remove <app>`
first); an installed app that stays, and any app the new version adds, are fine.

The upgrade is all-or-nothing:

1. the new tree is copied to `<state>/packs/.stage-<id>-<random>`, set to the state dir's modes and
   checked exactly as the service will load it — ownership, `pack.yml`, `min_manager`, its hash
   (which must equal the hash you confirmed: a source that changed after the hash was shown is
   refused), the app manifests, no app id another pack provides — and the whole pack set is checked
   against the app registry;
2. holding the `packs` lock and the lock of every app in the pack (so a running install, update or
   redeploy of one of them finishes first), the old tree is renamed to
   `.replaced-<id>-<random>`, the new one renamed into place and its hash trusted. A failure
   before the new hash is recorded renames everything back, and the old hash stays trusted; a
   failure after it is recorded keeps the new, trusted tree (renaming back would leave the old
   tree under the new hash, which would not load);
3. the set-aside old tree is deleted.

If the host stops in the middle, the next `cs pack add <path> --replace` restores the set-aside
tree first. Until then, `cs pack list` and doctor `apps.packs` name any leftover `.stage-*` or
`.replaced-*` directory; neither is ever loaded. A stop between the rename and the trust write
leaves the new tree untrusted, so it does not load at the next start; run the same replace again.
`cs pack remove <id>` also deletes that pack's own leftovers, so a later add cannot restore an old
tree.

Afterwards the command prints `<id> <old version> -> <new version>` and, for each installed app of
the pack, whether the new definition leaves a redeploy pending:

```
mypack 0.2.4 -> 0.2.5
myapp: redeploy pending: definition - `cs redeploy myapp` after the restart
```

A change confined to the health probe or the update policy is not pending. A new image tag is not
pending for a container with an `update:` block, which keeps its running tag; for a container
without one the tag is part of the definition, so the change is pending. When the new definition
does not render, the command says it cannot tell (naming the error) rather than "no redeploy
pending"; `cs redeploy <app>` after the restart shows the render error. Doctor
`apps.pending_redeploy` does not list an app whose definition does not render.

Tags never move backwards: a redeploy keeps the running tag of a container with an `update:` block,
and an update never downgrades. Where the new pack pins a tag of the same image below the running
one, the command says the running tag is kept; a higher pin is offered as a normal update.

The running service still holds the old definitions until it restarts, while a job (a redeploy, an
update, the doctor's dry render) reads the templates and hooks from the new tree on disk. Pass
`--restart` to restart it at once. Without it, the command warns: until stackhull restarts, do not
run app jobs for this pack's apps; run `systemctl restart stackhull` (or re-run with `--restart`)
now. The new health probe, update policy and hooks take effect after the restart, and a pending
redeploy should run after it.

## What a pack app gets

Once loaded, a pack app is indistinguishable from a bundled one in the panel and the CLI. It
participates in updates (the same digest poll, ceilings and rollback), links, backups, doctor
checks and the store. It is listed with its pack on the App packs page; `cs pack list` names the
apps each pack provides.
