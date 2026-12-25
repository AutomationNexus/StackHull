# Contributing

Thanks for helping. StackHull is MIT-licensed and contributions are welcome.

## Development

Requirements: Python 3.12+, Node 24+, Docker Engine with Compose v2 (Linux for
install/deploy paths; rendering works on any OS).

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cd frontend && npm ci && cd ..
```

Run the checks before opening a pull request:

```sh
ruff check src tests
python -m pytest tests/unit tests/contract tests/golden -q --no-cov
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

End-to-end tests need Playwright's Chromium: `cd frontend && npx playwright install --with-deps chromium && npm run e2e`.

## Pull requests

- Branch from `dev`; open your pull request against `dev`. Never push to `dev` or `main`
  directly: `dev` reaches `main` only through the Promote dev to main workflow.
- Keep a pull request focused and describe the user-visible change.
- Add or update tests for behavior changes.
- Do not commit build output, rendered stacks, credentials, or operator state.
- CI must be green. A ready (non-draft) pull request from a branch of this
  repository is squash-merged automatically by the CI-Bot once every check passes,
  and is brought up to date with `dev` automatically when `dev` moves. The merge is
  decided when a check workflow finishes, so a draft marked ready after its checks
  already passed is merged by a maintainer (or on its next push).
- A pull request is never merged automatically when it changes anything under
  `.github/`, the auth, session, TOTP or secret-handling modules, database migrations,
  the self-update code (`src/stackhull/updates/`), app manifests or hooks, packs,
  `CODEOWNERS` or `pyproject.toml` (grouped Dependabot updates may change
  `pyproject.toml`), or when it contains a commit without a GitHub noreply
  author/committer address. A maintainer reviews and merges it.
- Open other security-sensitive changes as a **draft** and mark them ready only after
  a maintainer review; a draft is never merged automatically. Pull requests from forks
  are always merged by a maintainer.
- Because the CI-Bot may merge `dev` into your branch, pull before you push and
  never force-push its merge commit away.
- Dependabot: grouped pip and npm minor/patch updates merge automatically; GitHub
  Actions updates and any major version are merged by a maintainer after review.

## Releases

A release is cut from `dev` in two steps. The package must ship release notes for
its own version (`src/stackhull/updates/release_notes.md`), so the new version is
prepared on `dev` first:

1. **Prepare** — a `chore(release): prepare X.Y.Z` pull request onto `dev` sets
   `version` in `pyproject.toml`, adds the `## X.Y.Z` section (newest first) to
   `src/stackhull/updates/release_notes.md` and the `## [X.Y.Z] - YYYY-MM-DD`
   heading to `CHANGELOG.md`.
2. **Promote** — a maintainer runs the **Promote dev to main** workflow with
   `bump-type: none` (the default), which opens a promotion pull request and merges
   `dev` into `main` once CI is green, without changing the prepared version. `patch`, `minor`
   and `major` bump `pyproject.toml` from the latest `vX.Y.Z` tag on the promotion
   branch, which cannot add a notes section — CI fails unless that section already
   exists, so releases use the prepare step.

The matching `vX.Y.Z` tag is pushed on `main` by a maintainer, and `release.yml`
publishes to PyPI.

## App definitions

Bundled apps live in `src/stackhull/apps/<id>/app.yml`. A manifest declares
containers, settings, secrets, capabilities, routes, and optional hooks. Private or
third-party apps are installed as **app packs** instead of being added to the bundle;
see `docs/` for the pack format once a pack changes a shared contract.

## Community

Be respectful and constructive. Harassment and discrimination are not tolerated;
see `CODE_OF_CONDUCT.md`.
