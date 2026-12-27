# CLAUDE.md: StackHull

StackHull installs and manages self-hosted apps on a Linux host with Docker. This file is the
working agreement for agents and contributors in this repository. It lives on `dev` only: the
promote strips it (and `.claude/`) from `main`, see `.github/dev-only-paths`.

This repository is public. Never write a private app, host, address, domain or credential into
code, tests, docs, commits or pull requests; use `example.com`, RFC 1918 and `2001:db8::/32`.
Report a security problem as `SECURITY.md` says, never in a public issue or pull request.

## Domain and conventions

| Path | What it is |
|---|---|
| `src/stackhull/` | the package; console scripts `hull` and `stackhull` |
| `src/stackhull/apps/<id>/` | bundled apps: `app.yml`, optional `hooks.py`, `files/` |
| `src/stackhull/lifecycle/`, `links/`, `updates/` | install and deploy pipeline, app links, updates and self-update |
| `frontend/` | the React panel, built into the wheel |
| `install.sh` | the host bootstrap |
| `tests/` | `unit`, `contract` and `golden` (every OS), `integration` and `realdocker` (Linux with Docker) |
| `docs/` | operator documentation; `docs/app-packs.md` is the pack contract |

- Text people read says `StackHull`; technical names are `stackhull`; the short tag is `hull`.
  Retired names never come back (`tools/old_names.py` counts them, a unit test holds the line).
- Container, project and network names come from `core/naming.py`, never from a literal.
- App hooks follow `DEVELOPMENT.md`, "Writing app hooks": idempotent, all I/O through `ctx`.
- Never hand-edit `frontend/src/api/types.ts` or `schema.json`. After an API model change run
  `python -m stackhull.api.openapi --write` and `npm run gen:api`.
- Regenerate goldens only with their update switch, and read the diff.
- Never run install or deploy commands on Windows; rendering and the unit tests work there.

## Branches and releases

1. Branch from `dev`: `feat/`, `fix/`, `docs/`, `test/`, `ci/`, `build/`, `refactor/` or `chore/`
   plus a short name. Commit subjects use the same words: `fix(links): ...`.
2. Open the pull request against `dev`. Never push to `dev` or `main`. `CONTRIBUTING.md` says
   which pull requests the CI-Bot merges and which a maintainer merges.
3. A release is prepared on `dev` (version, release notes, changelog), then the "Promote dev to
   main" workflow runs with `bump-type: none`, then a maintainer pushes the `vX.Y.Z` tag on
   `main`, which starts `release.yml`. The steps are in `CONTRIBUTING.md`, "Releases".

`main` takes pull requests only from `dev` or the promote's `sync/publish-main-*` branch, and none
that holds a dev-only path; the `main guard` job in `main-guard.yml` checks both. Commits carry a
GitHub noreply address.

## QA gates

Run before every push; all must pass:

```bash
python -m ruff check .
PYTHONPATH=./src python -m pytest tests/unit tests/contract tests/golden -q --no-cov
git diff --check
```

When `frontend/` changed, in `frontend/`:

```bash
npm ci && npm run lint && npm run typecheck && npm test && npm run build
```

- Add `-n auto` (or `-n 4`) to run the Python tests in parallel, as CI does.
- `npm run e2e` runs the Playwright suite with the accessibility checks.
- The Docker tests need Linux and a daemon: `docs/development/testing.md`.

**Coverage floor.** Backend: 92 %, `fail_under` in `pyproject.toml`, enforced by the CI test job.
Frontend: lines 94, statements 92, functions 89, branches 87, `thresholds` in
`frontend/vite.config.ts`, enforced by `npm run test:coverage`. A floor is raised when the total
grows and never lowered to make a change pass.

## Risk tracks

| Track | Change | Path |
|---|---|---|
| A | one file or docs only; no effect on behaviour, security, release or a shared contract | implement, `/qa`, `/prepush`, pull request |
| B | normal behaviour change in one area | engineer, `/qa`, `reviewer`, pull request |
| C | several areas, or anything in the list below | `architect` first, then as B, plus `security-auditor` |
| D | promote or release | `/release` only, with a maintainer's word |

Always track C: login, sessions and secrets; database migrations; hooks and the pack contract;
the Docker API proxy; the web terminal; `install.sh` and the self-update; workflows, dependencies
`.claude/settings.json` and `.claude/hooks/`.

## Review focus

- Bugs and regressions in the lifecycle: a failed step must leave the app and its data usable.
- Secrets never reach a log, an activity row, an error text, a golden or a test fixture.
- Render and golden changes are intended, and the diff was read.
- Compatibility: existing state, settings, installed packs and older hosts keep working.
- New behaviour has a test that fails without it; no test is skipped or weakened to pass.
- Docs, `CHANGELOG.md` and the pack contract move with the behaviour they describe.

## Agents and commands

| Agent | Use it for |
|---|---|
| `architect` | plans across modules, contracts and release risk (read-only) |
| `app-engineer` | app manifests, hooks, templates, packs and their goldens |
| `frontend-engineer` | everything in `frontend/` |
| `qa-gatekeeper` | running the QA gates and reporting blockers |
| `reviewer` | independent review before a pull request (read-only) |
| `security-auditor` | secrets, permissions, workflows, dependencies, release trust (read-only) |

| Command | What it does |
|---|---|
| `/app` | hands an app or pack change to `app-engineer` |
| `/execute` | runs an approved plan through implementation, QA and review |
| `/qa` | runs the QA gates |
| `/prepush` | checks that the branch may be pushed |
| `/release` | the prepare, promote and tag steps |

## Waiting for other projects

`.claude/hooks/upstream-waits.json` lists requests StackHull has open in other projects. A hook
checks them when a session ends and shows any news at the next start. Tell the maintainer about
the news. When a request is solved, plan the StackHull change its entry describes, and delete the
entry in the same pull request. When only a comment or an unrelated release came, say so and
update `comments` and
`release` in the entry.

## Stop points

A maintainer confirms each of these at the time; an agent only prepares them: a promote, a tag, a
release or a PyPI publish; any write on a production host; any DNS or tunnel change at a provider;
repository settings, rulesets and secrets; removing another session's branch or worktree.
