---
description: Prepare a StackHull release (version, notes, security sweep) — tagging is a human-confirmed stop point.
argument-hint: [optional notes]
---

Prepare the release: $ARGUMENTS

This is a Track D action — it is never entered implicitly from `/execute`.

Confirm local QA passed or run `/qa`. Ensure the promote workflow has merged `dev`
into `main` and that `main` on GitHub has green CI on the commit to be released. Dispatch `security-auditor` for a release-sensitive sweep over
everything being released (full checklist, not just the last PR). Do not proceed past
an unresolved finding.

Prepare, but do not execute, the release:
1. The version lives in `pyproject.toml` — the bump lands through the Promote dev to
   main workflow (`.github/workflows/promote-dev-to-main.yml`, `workflow_dispatch`
   with `bump-type` patch/minor/major): it bumps the version and merges `dev` into
   `main` via a promotion PR, never as a direct push.
2. A release is a `vX.Y.Z` tag on `main`, with `pyproject.toml`'s version set to the
   same value; `release.yml` publishes to PyPI on the tag, `release-testpypi.yml`
   verifies beforehand. Run the promote workflow (or confirm it has run for this
   version) before tagging.
3. **Creating or pushing the tag is a human-confirmed stop point** — state the exact
   version and commit, and wait for explicit confirmation naming the release.

<!-- repo-specific -->

- Never push to `main` directly and never re-tag a released version.
- After a publish, the PyPI CDN and local caches can serve a stale version list for
  several minutes — "no matching version" right after a release is usually that, not a
  failed publish; verify on the PyPI JSON API before reacting.
- Release notes must not cite audit finding IDs.
