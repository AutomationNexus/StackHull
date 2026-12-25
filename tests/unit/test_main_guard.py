"""The ``main guard`` workflow: what a pull request to ``main`` may hold and where it may come from."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
REPO = "example/stackhull"
MANIFEST = ".github/dev-only-paths"
BASH = shutil.which("bash")


def _workflow() -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / "main-guard.yml").read_text(encoding="utf-8"))


def _step() -> dict:
    steps = [step for step in _workflow()["jobs"]["main-guard"]["steps"] if "run" in step]
    assert len(steps) == 1
    return steps[0]


def _guard(tmp_path: Path, *paths: str, ref: str = "dev", repo: str = REPO, manifest: str | None = None):
    """Run the job's script in a repository that tracks ``paths``; an empty ``manifest`` leaves it out."""
    if manifest is None:
        manifest = (ROOT / MANIFEST).read_text(encoding="utf-8")
    files = dict.fromkeys(paths, "x\n")
    if manifest:
        files[MANIFEST] = manifest
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A", "-f"], cwd=tmp_path, check=True, capture_output=True)
    # exported in the script, not through env=: a WSL bash on Windows does not inherit the environment
    values = {"GITHUB_REPOSITORY": REPO, "HEAD_REPO": repo, "HEAD_REF": ref}
    exports = "".join(f"export {name}={shlex.quote(value)}\n" for name, value in values.items())
    script = (exports + _step()["run"]).encode()
    return subprocess.run([BASH, "-e", "-s"], input=script, cwd=tmp_path, capture_output=True, check=False)


needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this host")


def test_the_guard_runs_for_every_pull_request_to_main_and_for_one_that_is_moved_there() -> None:
    """``edited`` is the only event of a pull request whose base changes; a skipped job would count as passed."""
    workflow = _workflow()
    types = ["opened", "synchronize", "reopened", "edited"]
    assert workflow[True] == {"pull_request": {"branches": ["main"], "types": types}}  # YAML reads `on` as True
    assert "if" not in workflow["jobs"]["main-guard"]


def test_the_branch_name_reaches_the_script_through_the_environment() -> None:
    """An expression inside ``run`` would paste a branch name into the shell line."""
    step = _step()
    assert "${{" not in step["run"]
    assert step["env"] == {
        "HEAD_REPO": "${{ github.event.pull_request.head.repo.full_name }}",
        "HEAD_REF": "${{ github.head_ref }}",
    }


@needs_bash
@pytest.mark.parametrize("ref", ["dev", "sync/publish-main-promote-123-1"])
def test_a_clean_tree_from_dev_or_the_promote_branch_passes(tmp_path: Path, ref: str) -> None:
    res = _guard(tmp_path, "README.md", "docs/CLAUDE.md.txt", ref=ref)
    assert res.returncode == 0, res.stdout + res.stderr


@needs_bash
@pytest.mark.parametrize(
    "ref", ["fix/typo", "develop", "x/dev", "sync/other", "$(touch hit)", "`touch hit`", '";touch hit;"', "*"]
)
def test_another_source_branch_fails(tmp_path: Path, ref: str) -> None:
    res = _guard(tmp_path, "README.md", ref=ref)
    assert res.returncode == 1
    assert b"source branch" in res.stdout
    assert not (tmp_path / "hit").exists()


@needs_bash
def test_a_fork_cannot_pass_with_a_branch_called_dev(tmp_path: Path) -> None:
    assert _guard(tmp_path, "README.md", repo="someone/stackhull").returncode == 1


@needs_bash
@pytest.mark.parametrize("path", ["CLAUDE.md", "docs/CLAUDE.md", ".claude/agents/reviewer.md", "AGENTS.md"])
def test_a_dev_only_path_fails_and_is_named(tmp_path: Path, path: str) -> None:
    res = _guard(tmp_path, "README.md", path, ref="sync/publish-main-promote-123-1")
    assert res.returncode == 1
    assert path.encode() in res.stdout
    assert b"README.md" not in res.stdout


@needs_bash
@pytest.mark.parametrize("manifest", ["", "# only a comment\n\n", "(\n"])
def test_a_missing_empty_or_broken_manifest_fails(tmp_path: Path, manifest: str) -> None:
    assert _guard(tmp_path, "README.md", manifest=manifest).returncode == 1
