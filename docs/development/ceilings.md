# Tested ceilings (maintainer procedure)

Every `update:` block in a bundled `app.yml` carries exactly one of `ceiling` and `ceiling_exempt` (a catalog lint,
`tests/unit/test_catalog_pins.py`, enforces it).

- `ceiling: "13.3"` is a 1-4 part dotted number. A tag is validated when its first parts are at or below it
  (`13.3.9` is, `13.4.0` is not). A tag above it is offered as "not yet validated" and never applied automatically.
- `ceiling_exempt: "<reason>"` (1-160 characters) is for rolling browser builds and helper images. The exempt list is
  exactly `chrome/main`, `firefox/main` and `traefik/main`; adding to it needs a reason a reviewer accepts.
- The pin must sit inside its own ceiling, a follower container (a database or redis sidecar) shares its main
  container's ceiling where the lint says so.

## Releases with a different count of numbers

A tag with fewer numbers than the running one is taken for a moving tag (`6.13` next to `6.13.9`) and is never offered.
For an app that has three numbers and now and then a fourth, that would end the updates at the first four-part release.
Such an app sets `min_parts` in its `update:` block (1 to 4, today SnappyMail and Mycelium with `min_parts: 3`): a tag with at least
that many numbers is a full release, one with fewer a moving tag. The pin needs that many numbers itself. Leave the key
out everywhere else.

## Raising a ceiling

1. Validate the new line: read the upstream notes of every version in between, and prove the new one in one of two
   ways:
   - on the gate host: render, deploy, run the app's own checks;
   - on a clean runner, for an app that needs no public domain, no VPN and no GPU: start the `Docker tests` workflow by hand
     with the app and the new tag (see below).
2. Raise `ceiling:` (and the pin, if it should move) in `app.yml`, one line per container, in a PR to `dev`.
3. Ship a patch release. Operators get it by updating StackHull; the next update check clears their
   "not yet validated" offer and the schedule takes it.

A ceiling that proves wrong is fixed the same way; the emergency off-switch for one app is a temporary
`ceiling_exempt` reason. Operators are never stuck: `--allow-untested` applies any tag short of a block.

### On a clean runner

```
gh workflow run docker-tests.yml --ref <branch> -f app=vaultwarden -f new=<tag>
gh workflow run docker-tests.yml --ref <branch> -f app=paperless -f new=<tag>,gotenberg=<tag>
```

Only `tests/integration/test_backup_restore_real.py` runs then. It installs the new version, makes a backup and
restores it. It also installs the old version (`old`, by default the pin), updates it to the new one, checks health,
stored logins and data, and rolls back. Last it installs the new version on the domain `example.com` and opens it
through StackHull's own Traefik; for code-server it also signs in there, with a wrong and with the right password.
For BetterDesk made-up devices also call each other, with the switch for shared addresses off and on.
`app.yml` does not have to change first. `old` and `new` need `app`. Read `3 passed` in the job's log (`2 passed` for
an app that cannot be on the domain with a login of its own, `4 passed` for BetterDesk).

Its limits: the data is small and fresh, and only the apps in `tests/integration/_app_data.py` have data written
through the app itself; for the others the test writes plain files. An image that gives its whole folder to its own
user at every start (`TAKES_OVER` in the test, today SnappyMail) hides which owners and folder modes a restore gave
its files. Behind the proxy it only sees that the app answers, and code-server's login; the certificate is Traefik's
own. It runs no browser and tries no client app, public domain, VPN, GPU or arm64, so a change that the notes name
there still needs the gate host.

### Tried and not raised

Test these again only when there is a newer release or the pack has changed.

- **SABnzbd stays on 5.1:** with 5.2.0 (`5.2.0-ls289`) StackHull's login check reported the stored web password
  as refused, on a new install and after the update.
- **Vaultwarden stays on 1.37:** the official arm64 image of 1.38.0 does not start on a kernel with 16 KiB pages, the
  default of a Raspberry Pi 5. The fix is merged upstream (dani-garcia/vaultwarden#8118) but in no release yet, so take
  the first release after 1.38.0. The runner is amd64: 1.38.0 passes there and shows nothing of this.

## Wizarr (calendar versions)

Wizarr releases by month (`2026.12`), so its ceiling needs a raise about monthly. This is accepted as the cost of
the policy: put it on the monthly maintenance list rather than exempting it.
