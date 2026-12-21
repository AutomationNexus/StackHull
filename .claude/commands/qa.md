---
description: Run local QA checks and report pass/fail blockers.
argument-hint: [optional scope]
---

Dispatch the `qa-gatekeeper` subagent to run this repository's local QA gate (the
commands in CLAUDE.md's "QA gates" section). Return pass/fail and actionable blockers
only. No file edits. Scope/arguments: $ARGUMENTS

<!-- repo-specific -->

QA gate commands:

- `python -m ruff check src tests`
- `PYTHONPATH=./src python -m pytest tests/unit tests/contract tests/golden -q --no-cov`
- `git diff --check`

When `frontend/` changed, also in `frontend/`: `npm run lint`, `npm run typecheck`,
`npm test`, `npm run build`.
