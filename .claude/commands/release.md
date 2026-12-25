---
description: Prepare a StackHull release (version, notes, security sweep) — tagging is a human-confirmed stop point.
argument-hint: [optional notes]
---

Run the release workflow: $ARGUMENTS

This is a Track D action (`CLAUDE.md`'s "Risk tracks") — it is never entered implicitly
from `/execute`.

Confirm local QA passed or run `/qa`. Ensure the latest `dev` on GitHub has green CI.
Dispatch `security-auditor` for a release-sensitive security sweep over everything
`dev` has that `main` doesn't (full checklist, not just the files in the last PR) —
this is mandatory for every promotion of a full repo, not conditional on a trigger
list. Do not proceed past an unresolved finding.
Promote `dev` to `main` only via the **Promote dev to main** GitHub Actions workflow
(choose `bump-type` per the change: `patch`/`minor`/`major` — versioned repos only) —
never push `dev`/`main` directly, and only after explicit human confirmation of the
dispatch (`human-confirmation-required` per the org root's `CLAUDE.md` "Unified
authority and confirmation"). Tag only when the user explicitly requests it.

<!-- repo-specific -->

This replaces the "choose `bump-type` per the change" line above. The package ships the
release notes of its own version, and a bump during the promotion cannot write them, so
the version is prepared on `dev` first (`CONTRIBUTING.md`, "Releases"):

1. **Prepare**: a `chore(release): prepare X.Y.Z` pull request onto `dev` sets `version`
   in `pyproject.toml`, adds the `## X.Y.Z` section (newest first) to
   `src/stackhull/updates/release_notes.md` and the `## [X.Y.Z] - YYYY-MM-DD` heading to
   `CHANGELOG.md`. It is merged and `dev` is green before the next step.
2. **Promote**: run **Promote dev to main** with `bump-type: none` (the default), after
   the human confirmation above. Never `patch`, `minor` or `major` for a release.
3. **Tag**: once `main` holds the promotion and its CI is green, a maintainer pushes the
   matching `vX.Y.Z` tag on `main` by hand. The promotion never cuts the tag;
   `release.yml` starts from it and publishes to PyPI.

- Never push to `main` directly and never re-tag a released version.
- After a publish, the PyPI CDN and local caches can serve a stale version list for
  several minutes — "no matching version" right after a release is usually that, not a
  failed publish; verify on the PyPI JSON API before reacting.
- Release notes must not cite audit finding IDs.
