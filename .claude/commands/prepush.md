---
description: Verify PR readiness with local QA and branch policy.
---

Confirm the current branch is a feature branch off `origin/dev` (never `dev` or `main`, never
a detached HEAD). Run the full `/qa` sequence via `qa-gatekeeper`. Report whether
pushing/opening a PR is allowed, with blockers. Direct pushes to `dev` and `main` are forbidden.
Do not edit files, push, or open PRs.

<!-- repo-specific -->

Also confirm before a push/PR: `git status` clean apart from intended changes; nothing
private or generated staged (`.env*`, `state.json`, `render-out/`, `_audit/`,
`web/static/assets/`, `frontend/dist/`); no retired app-name string named in the
clone's local notes in the tracked tree; commit identity is noreply.
