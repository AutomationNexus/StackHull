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
ruff check .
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
  `.claude/hooks/`, `.claude/settings.json`, `CODEOWNERS` or `pyproject.toml` (grouped Dependabot updates may change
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

A release is cut from `dev` in three steps. The package must ship release notes for
its own version (`src/stackhull/updates/release_notes.md`), so the new version is
prepared on `dev` first:

1. **Lock** — when `src/stackhull/updates/requirements.lock` is older than a month (the weekly
   **App pack versions** run shows its age), rebuild it in a pull request of its own onto `dev`:

   ```
   uv pip compile pyproject.toml --upgrade --generate-hashes --universal --python-version 3.12 -o src/stackhull/updates/requirements.lock
   ```

   This is the command in the head of the file plus `--upgrade`: without it uv keeps every version that is
   already in the file. Hosts install exactly these versions, so read the diff and let CI install them first.
2. **Prepare** — a `chore(release): prepare X.Y.Z` pull request onto `dev` sets
   `version` in `pyproject.toml`, adds the `## X.Y.Z` section (newest first) to
   `src/stackhull/updates/release_notes.md` and the `## [X.Y.Z] - YYYY-MM-DD`
   heading to `CHANGELOG.md`.
3. **Promote** — a maintainer runs the **Promote dev to main** workflow with
   `bump-type: none` (the default), which opens a promotion pull request and merges
   `dev` into `main` once CI is green, without changing the prepared version. `patch`, `minor`
   and `major` bump `pyproject.toml` from the latest `vX.Y.Z` tag on the promotion
   branch, which cannot add a notes section — CI fails unless that section already
   exists, so releases use the prepare step.

Before the tag, an image that StackHull builds itself (`images/`) must be published and its package on ghcr.io
must be public: a new package starts out private. `release.yml` pulls its manifest without signing in and stops
before PyPI when that fails.

The matching `vX.Y.Z` tag is pushed on `main` by a maintainer, and `release.yml`
publishes to PyPI.

### When a release fails or must be taken back

`release.yml` runs four jobs in a row: `verify`, `build`, `publish` (PyPI) and `github-release`. PyPI comes
first and the GitHub release last, so a run can stop with the version on PyPI and no release on GitHub.
Up to 2.4.2 every release run passed at the first try: **the steps marked "not tried" come from the workflow
files and the code, and nobody has used them on a real release yet.** They are a maintainer's to run.

Never move, delete or reuse a `vX.Y.Z` tag, and never upload changed files for a version that is on PyPI: PyPI
refuses a different file under a name that was used once, even after a deletion.

| What happened | What to do |
|---|---|
| The promotion run failed or was cancelled | See whether it left a pull request to `main` first. If not, fix the cause on `dev` and run **Promote dev to main** again; it starts from fresh branches. Nothing is published before the tag. |
| `verify` or `build` failed | Nothing is published. After a passing fault (network, runner): `gh run rerun <run-id> --failed` (not tried). After a real fault: fix it on `dev` and release the next version; the failed tag stays unused (not tried). |
| `publish` failed | Look at the version's files on PyPI, then `gh run rerun <run-id> --failed` (not tried). It uploads the files that `build` already made. |
| `github-release` failed | The version is on PyPI and works. `gh run rerun <run-id> --failed` creates the missing release from the same files (not tried). |

Do not use "Re-run all jobs" once `publish` has started: it builds again, and PyPI refuses the new files if they
differ in a single byte. The build is meant to be reproducible, but that is not proven for this case.

To take back a version that is already published:

1. **Yank it on PyPI** (the project's page, Manage, Releases; not tried). Yanked means that new installs and
   StackHull's own update check pass over it. It is not deleted, and an install that names exactly this version
   still gets it. The automatic self-update skips a release with a yanked file, and never installs one that is
   less than 24 hours old, so a fast yank reaches most hosts in time. The answer from PyPI is kept for up to an hour.
2. **Say so on the GitHub release**: edit its text and name the version to use (not tried). The generated text
   lists pull request titles, not the section of `CHANGELOG.md`.
3. **Hosts that already updated** go back with `hull self-update --rollback --confirm` (not tried for a withdrawn
   release). It goes one step back and is refused in some cases; `docs/updates-and-backups.md` lists them under
   "Rolling back an update".
4. **Release a new, higher version** with the fix, through the two steps above. Hosts on the yanked version get
   it like any other update.

## App definitions

Bundled apps live in `src/stackhull/apps/<id>/app.yml`. A manifest declares
containers, settings, secrets, capabilities, routes, and optional hooks. Private or
third-party apps are installed as **app packs** instead of being added to the bundle;
see `docs/` for the pack format once a pack changes a shared contract.

## Community

Be respectful and constructive. Harassment and discrimination are not tolerated;
see `CODE_OF_CONDUCT.md`.
