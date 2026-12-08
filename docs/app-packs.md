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
- a pack app id may never shadow a bundled app, a dev fixture app or another pack's app.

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
cs pack add ./mypack --replace  # replace an installed pack (re-trusts the new hash)
cs pack add ./mypack.whl --yes  # a wheel/zip archive; --yes skips the prompt (automation only)
cs pack list                    # packs on disk, loaded or refused, with problems
cs pack trust mypack            # re-confirm a pack whose contents changed
cs pack remove mypack           # refuse while an app from it is installed
```

Adding or removing a pack changes the files on disk; restart the service
(`systemctl restart stackhull`) to load the new registry. The panel's Settings → App packs page
lists what the service has loaded and can remove a pack whose apps are not installed.

Removing a pack does not remove installed apps: remove those first (`cs remove <app>`), so their
config and data are handled by the normal uninstall path. A pack app removed from the catalog
while installed would leave its stack unrenderable — Stackhull refuses that.

## What a pack app gets

Once loaded, a pack app is indistinguishable from a bundled one in the panel and the CLI. It
participates in updates (the same digest poll, ceilings and rollback), links, backups, doctor
checks and the store. It is listed with its pack on the App packs page; `cs pack list` names the
apps each pack provides.
