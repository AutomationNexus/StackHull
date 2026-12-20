---
description: Implement or fix an app bundle, manifest, hook, or pack via the app engineer.
argument-hint: <app or manifest description>
---

Dispatch the `app-engineer` subagent: $ARGUMENTS

Work on `src/stackhull/apps/<app>/` (app.yml, hooks.py, files/ templates), packs, and
the lifecycle exposure/login defaults when in scope. Read the relevant files and the
pinned upstream docs at the app's pinned version before editing. Make minimal, focused
changes. Regenerate affected goldens with the documented update switch and read the
diff. Run `ruff check` and `pytest` when Python changed. Hand off to `/qa` before
opening a PR. Never run deploy commands unless the user approves on Linux + Docker,
and never against the production host without explicit confirmation.
