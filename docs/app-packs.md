# App packs

A **pack** adds app definitions to StackHull without changing the package: apps that are not in
the bundled catalog, or a private set you distribute by hand. Pack apps are first-class once
loaded — they install, update, render, link, back up and appear in the store exactly like bundled
apps.

Packs live in the state directory (`/var/lib/stackhull/packs/<id>` by default) and load at
service start. They are not downloaded by StackHull; you place them there with `hull pack add`.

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
min_manager: 1.0.0     # optional: refuse to load on an older StackHull
apps: [myapp]
```

Each `apps/<id>/app.yml` is the same manifest a bundled app uses, with the same validation,
privilege allowlist, login policy, host-collision rules and dependency graph. Two limits:

- a pack app may not use `group: custom` (that group is reserved for `hull custom`);
- app generations (`app.g<N>.yml`) are not supported in packs yet;
- a new pack app id may not start with `custom-` (that prefix belongs to operator custom apps); an id a
  pack already provides keeps working when the pack is replaced;
- a pack app id may never shadow a bundled app, a dev fixture app or another pack's app.

An app that reads the client's address from a forwarded header needs to know which proxy to trust: give its setting
`"{{ network.trusted_cidrs }}"` in `env:`, the comma-separated networks Traefik reaches the app from.

A `webhook-sink` provide declares the `webhook:` block its endpoint accepts (`fields`, optionally
`require`); a pack whose sink omits it still loads, with a warning in the log, so an app that is
already installed and linked keeps working.

Because pack apps are not in the bundled privilege allowlists, they cannot add capabilities, set
sysctls, use `/dev/fuse`, turn Docker's AppArmor profile off, bind the Docker socket, open the Docker API,
join link networks, use `config_root` or have a `virtual` mount, as `provider` or as `consumer` (see [storage.md](storage.md#virtual-media)). A
pack that needs one of those belongs in the bundled catalog.

## Trust

`hull pack add` validates the tree (no symlinks, no device files, no `__pycache__`), computes a
sha256 over every file and directory name and every file's bytes, shows it to you, and asks you to
confirm. The hash is recorded in `<state>/packs/.trusted.json` (mode 0600).

At every start, each installed pack is hashed again. A pack whose hash does not match — because
someone edited it after it was trusted, or because it was copied in by hand — **does not load**,
and `hull pack list` / doctor `apps.packs` say so. Re-confirm it with `hull pack trust <id>`, which
shows the new hash before recording it.

Hooks are loaded only for trusted packs; a fixture app (`[dev] fixture_apps_dir`) still refuses
hooks entirely.

## Commands

```
hull pack add ./mypack            # validate, show the hash, ask, copy and trust
hull pack add ./mypack --replace  # upgrade an installed pack in place (re-trusts the new hash)
hull pack add ./mypack --replace --restart  # ... and restart the service so it loads the new pack now
hull pack add ./mypack.whl --yes  # a wheel/zip archive; --yes skips the prompt (automation only)
hull pack list                    # packs on disk, loaded or refused, with problems
hull pack trust mypack            # re-confirm a pack whose contents changed
hull pack remove mypack           # refuse while an app from it is installed
```

`hull pack add` asks you to type the pack id; when it is not run from a terminal it refuses unless you pass `--yes`.

Adding or removing a pack changes the files on disk; restart the service
(`systemctl restart stackhull`) to load the new registry. The panel's Settings → App packs page
lists what the service has loaded and can remove a pack whose apps are not installed.
Removing a pack (`hull pack remove` or the panel) waits for a running job on one of the pack's apps and is
refused, with nothing changed, if that job does not finish in time.

Removing a pack does not remove installed apps: remove those first (`hull remove <app>`), so their
config and data are handled by the normal uninstall path. A pack app removed from the catalog
while installed would leave its stack unrenderable — StackHull refuses that.

## Upgrading a pack

`hull pack add <path> --replace` upgrades a pack in place, also while its apps are installed. It is
refused only when the new version no longer provides an app that is installed (`hull remove <app>`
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

If the host stops in the middle, the next `hull pack add <path> --replace` restores the set-aside
tree first. Until then, `hull pack list` and doctor `apps.packs` name any leftover `.stage-*` or
`.replaced-*` directory; neither is ever loaded. A stop between the rename and the trust write
leaves the new tree untrusted, so it does not load at the next start; run the same replace again.
`hull pack remove <id>` also deletes that pack's own leftovers, so a later add cannot restore an old
tree.

Afterwards the command prints `<id> <old version> -> <new version>` and, for each installed app of
the pack, whether the new definition leaves a redeploy pending:

```
mypack 0.2.4 -> 0.2.5
myapp: redeploy pending: definition - `hull redeploy myapp` after the restart
```

A change confined to the health probe or the update policy is not pending. A new image tag is not
pending for a container with an `update:` block, which keeps its running tag; for a container
without one the tag is part of the definition, so the change is pending. When the new definition
does not render, the command says it cannot tell (naming the error) rather than "no redeploy
pending"; `hull redeploy <app>` after the restart shows the render error. Doctor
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
checks and the store. It is listed with its pack on the App packs page; `hull pack list` names the
apps each pack provides.

## A step before the containers start

`configure` runs after the health check, and only when that passes. What has to be true before anybody can
reach the app goes into `before_start(ctx)` in `hooks.py`. StackHull calls it right before it pulls or starts
containers: at an install, at a redeploy that changes something, when a stopped app is started, at a restart, and
before it starts the main container again that it had stopped for a missing mount. An update or a rotation of a
secret does not run it. The bundled Tautulli uses it to stop trusting a proxy header before a port of its own
opens.

The app may be running, stopped or without a container, so the hook works on the files of the app and not on
its API. It runs often and must change nothing when nothing is to be done. When it fails, the job ends before
any container of the app is started.

A StackHull older than 2.6.1 does not know `before_start` and refuses to load a `hooks.py` that defines it, so
none of that app's hooks run. A pack that ships it sets `min_manager: 2.6.1` in `pack.yml`.

An update runs `before_update(ctx)` instead, after it has written the new stack files and while the old containers
are still there. When it fails, the update stops and nothing is recreated. A pack that ships it sets
`min_manager: 2.7.1`.

## Data mounts that options change

A `kind: data` mount takes two flags that an app option acts on:

- `read_only_option: true` lets the operator mount that folder read-only with the option `data_read_only`.
- `optional: true` (it needs `read_only: true`) leaves the mount out until the operator turns on the option
  `data_access`. The view is always read-only.

A pack that uses `optional` or `data_access` sets `min_manager: 2.7.1` in `pack.yml`: an older StackHull refuses the
field, and this gives the clearer message.

## Keys asked for at the install

A secret with `one_shot: true` is an input of the install: the dialog and `hull install` ask for it.

```yaml
secrets:
  - { name: lookup_input, kind: api_key, harvest: none, env: LOOKUP_INPUT, one_shot: true, optional: true, unless_secret: lookup_key, label: Lookup API key }
  - { name: lookup_key, kind: api_key, harvest: none }
```

- It needs `harvest: none` and an `env`. The value is deleted once the app is healthy and its `harvest` hook has run
  (stage `readback`), and the variable is empty from then on. To keep the key, that hook stores it in a second secret.
- `unless_secret` names that second secret: once it exists, the install does not ask again.
- `optional: true` lets the install, and a switch to the app, go on without a value. Without it they are refused. It is
  for one-shot secrets only.

A StackHull older than 2.10.1 does not know `optional` on a secret and refuses the app's manifest. A pack that uses it
sets `min_manager: 2.10.1` in `pack.yml`, which gives the clearer message.

## Extra settings that are secret

An app can read a key from an environment variable that only some users need, such as an API key of another service.
List such names in `app.yml`, so that StackHull stores their values as secrets only:

```yaml
settings_extra_env:
  secrets:
    - env: TRAKT_CLIENT_SECRET
      label: Trakt client secret
      help: From your application's page on Trakt. Leave it empty to run without Trakt.
    - env: TMDB_API_KEY
      label: TMDB API key
```

`env` and `label` are required (a label of only spaces is refused), `help` is optional. A name is written in capital
letters, digits and underscores, stands in the list once, and may not be one StackHull owns (such as `TZ`) or one the manifest already sets. The list
holds at most 50 names, and needs the extra variables to be on (no `enabled: false`).

- The app's Settings tab shows one field per name under Advanced, with the label, the help and "set" or "not set". The
  value can be replaced or removed, never read back. On the command line, `hull app settings <app> --env
  TMDB_API_KEY=-` reads it from stdin and stores it as a secret, with or without `--secret`.
- The API refuses a plain value for such a name and answers only whether it is set.
- A declared secret is optional: the app gets the variable once a value is stored. The dialog that installs an app
  does not ask for it.

**A name that was a plain variable before.** A value saved before the pack declared the name keeps working. The doctor
check `apps.plain_secrets` names the app and the variable until the value is in the secret store. Enter a new value in
its field, or save another change under Options, VPN or Advanced in the app's Settings tab (or with `hull app settings
<app> --set` or `--env`): that moves the value it has and removes it from the stored settings. A change of the app's
network, address or login does not move it. A value with a single quote, or with a backslash at the end, cannot be a
secret: it stays as it is until you enter a new one. Redeploy the app afterwards, since its rendered compose file holds
the old text until then. Backups and update snapshots made earlier are not rewritten, so a new key from the service is
the safer way. A value already stored with `--secret` needs nothing.

**Version.** A StackHull older than 2.6.0 does not know `secrets` and refuses the app's manifest. A pack that uses the
list sets `min_manager: 2.6.0` in `pack.yml`, which gives the clearer message.

## Credentials a pack seeds itself

StackHull keeps every secret an app declares in its own store and checks it against the app. A pack can use
three hooks in its `hooks.py` for that; each is optional, and StackHull never calls one a pack does not define.

- **`verify_credentials(ctx)`** checks the stored values with one login each and returns
  `{name: Verdict}`. It runs after every install, redeploy, start, restart and rotation of the app, once a day
  (05:20) and when the operator asks (`hull credentials verify <app>`, the panel's Check). After
  `hull credentials set <app> <name> --current` the command waits for this check and prints the app's verdict:
  `stored and verified`, `stored, but the app rejects it` (exit 1; the value stays stored) or `not confirmed`.
  When the check could not run, the command says `not checked; run hull credentials verify <app>`; when it failed,
  `the check did not finish`. Either way the command exits 0 and the value stays stored.
  When an automatic check finds a value the app now refuses, StackHull sends one `credential_rejected`
  notification and sends no further login for that value until it is changed or checked by hand.
- **`login_check(ctx)`** answers whether the app's own login is on (`login_check: hook` in `app.yml`).
- **`rotate(ctx, name)`** runs when StackHull rotates the app's secret `name` (`hull credentials rotate`, or
  `hull credentials set --reset`). `ctx.secrets.get(name)` returns the **new** value; the hook writes it
  wherever the app keeps its own copy, for example a password hash the pack's `pre_install` seeded into the
  app's database. It must be idempotent. It must return `True` once it has handled a name: any other return
  (including `None`) means "not handled", the job fails and the old value is put back. Raise for a name you
  do not handle from a dedicated check; a bare `return` is read the same way.

A rotation runs in this order: stop the app, `harvest` hook (`ctx.stage == "rotate"`), render, start, health
gate, `rotate` hook (a second health gate if the hook restarted a container itself), then the new value is
stored and links re-sync, and the credentials check runs. The new value is stored as the app's confirmed value
only after every step has passed, the `rotate` hook returning `True` included; a failed rotation may still keep it,
marked unconfirmed (see below). If the hook fails, times out (120 s by default, `TIMEOUTS = {"rotate": ...}` changes it), returns
anything but `True`, or any step or gate fails, the job fails and the old value is put back the same way: the app
is stopped again (a `harvest` hook writes into the app's own config, which a running app may save over), the old
value is harvested, rendered and started, and the health gate runs. The `rotate` hook runs once more, with the old
value, only when it had returned `True`, since only then had it written the new value into the app's own copy; a
hook that declined the name (a bare return, any other answer, or a raise) is not run again.

StackHull then keeps the value the app most likely holds. The new value can reach these places: the app's
configuration (where a `harvest` hook writes it); the stack's environment file and its rendered files (the render,
but only for a secret the stack carries: an `env:` mapping puts it in the environment file, a `secret()` call in a
template puts it in a file, and either one does the same for a `derived` secret made from it, such as a hash); the
app's containers (the start that recreates them, only for a value in the environment file, which a container keeps
from its creation); and the app's own copy (a `rotate` hook that returned `True`). A step that failed counts as
having placed nothing. For a `harvest: none` secret only the app's own copy counts, since the app reads neither its
configuration nor its environment for that value after its first start (see below).

- If the new value reached none of them, it is discarded and the stored value is left exactly as it was.
- If the restore put the old value back everywhere the new one reached, the stored old value stays as it is.
- Otherwise (a step of the restore failed, or the secret had no stored value to go back to), the new value is
  kept as the stored value, marked unconfirmed, and the job says where it may still be. Recover it with
  `hull credentials reveal <app> <name>` and record it with `hull credentials set <app> <name> --current`, or reset
  the password inside the app and record that value the same way. If even that store fails, the job says so and
  only the reset inside the app is left.

A fresh check is queued whenever a place may still hold the new value, and after a `rotate` hook that failed (it
raised or timed out), since it may have written the value before failing. The job log has a line of its own that
says where the value is now and whether the app is up (whether its last start passed the health gate). When the
restore finished, the job fails with the rotation's own error; when it did not, or there was no earlier value, the
job's error starts with that same text and gives the causes after it. An app left down or unhealthy, or one the
restore could not stop (its state is then unknown), needs the operator.

A `rotate` hook alone does not make a `harvest: none` secret rotatable: that secret must also set
`rotatable: true` **explicitly** in `app.yml`. StackHull does not place a `harvest: none` value into the app's
own copy, and even when the secret maps an environment variable nothing shows the app reads a changed value
after its first start; only the hook can carry the new value there, and only the pack knows which names its
hook handles. Without the explicit `true` the secret stays
not-rotatable even with a hook, so a hook that handles one name cannot silently make every other name rotatable.
A `readback` secret is made by the app and is still changed inside the app, then re-harvested.

A hooked `harvest: none` secret with no stored value is refused before the app stops: there is no earlier value
to put back if the hook fails. Record the app's value first with `hull credentials set <app> <name> --current`.

**Version.** A StackHull older than 1.1.0 does not know `rotate` and refuses to load a `hooks.py` that defines
it, so none of that app's hooks run. A pack that ships a `rotate` hook sets `min_manager: 1.1.0` in `pack.yml`.
