---
description: Execute an approved plan through the expert subagents (implement, QA, review, optional PR).
argument-hint: [optional focus notes]
---

Run the build pipeline for an approved plan: $ARGUMENTS

0. Classify the change into a risk track before dispatching anything:
   - **Track A — trivial/direct** (one file or docs-only, no behavioural/security/
     release/shared-contract impact): implement directly in the main session, run
     `qa-gatekeeper`, self-review, `/prepush`, PR. Skip steps 2 and 4 below.
   - **Track B — standard behaviour change** (one domain): dispatch `architect` only if
     boundaries are unclear, then run steps 1–6 in order.
   - **Track C — multi-domain/high-risk**: dispatch `architect` first to partition the
     work; run domain engineers in parallel only for genuinely disjoint, non-shared
     paths (serialize or have the main session own any shared/contract file); then
     steps 3–6, plus a mandatory `security-auditor` pass if any trigger below applies.
   - **Track D — release**: do not run this pipeline. Releases here are a human-confirmed
     stop point — use `/release`.
1. Confirm you are on a feature branch off `origin/dev` (never `dev` or `main` directly) —
   `git worktree add ../../_worktrees/StackHull-<purpose> -b <branch> origin/dev` is the standard
   isolation for anything beyond a one-file fix.
2. Dispatch the repo's domain engineer(s) for the implementation: `app-engineer` for
   app bundles, manifests, hooks, packs and lifecycle defaults; `frontend-engineer` for
   `frontend/`; the main session may implement small backend changes itself.
3. Dispatch `qa-gatekeeper` for the local QA gate.
4. Dispatch `reviewer` for independent review. If the change touches workflows,
   dependencies, permissions, `.claude/settings.json`, authentication/session/
   credential handling, deploy/release scripts, secret-adjacent paths, or
   Docker/build-context files, also dispatch `security-auditor` — do not skip this for
   a Track B change just because it's single-domain.
5. Stop and report on the first failed gate — do not continue past a failure. If
   `reviewer`/`security-auditor` request fixes, apply them, then **rerun the QA gate**
   before proceeding — a QA pass recorded before a post-review fix is invalidated by
   that fix and does not carry forward.
6. Push the feature branch and open a PR to `dev` (squash-only merge; seven required
   checks must go green).

For hard cross-module conflicts or disagreement between subagents, escalate by
switching the main session to opus (`/model opus` or `opusplan`) rather than a
dedicated solver agent.

<!-- repo-specific -->

- Never push to `dev` or `main` directly; CI-Bot/squash-merge into `dev` only through the PR, and `dev` reaches `main` only through the Promote dev to main workflow.
- PR text and test names describe behaviour — they never cite audit finding IDs.
- Commits and merges carry noreply identities only.
- Text people read says `StackHull`; lowercase technical names stay `stackhull`; the
  short tag is `hull`; the older short and long names are retired, never
  reintroduce them (see `tools/old_names.py`).
- Regenerate goldens only with the documented update switch and read the diff;
  regenerate the API schema/types (`python -m stackhull.api.openapi --write`,
  `npm run gen:api`) — never hand-edit `types.ts` or `schema.json`.
- Never run install or deploy commands on Windows (Linux + Docker only).
