import importlib
import tomllib
from importlib.metadata import version
from pathlib import Path

from fastapi.testclient import TestClient

from stackhull import __version__
from stackhull.api.app import create_app
from stackhull.cli import main

PACKAGES = [
    "cli", "core", "apps", "docker", "render", "net", "storage", "lifecycle",
    "links", "certs", "updates", "backups", "notify", "migrate", "api",
]
PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def client():
    """A client on the loopback listener, as the Host allowlist requires."""
    return TestClient(create_app(), base_url="http://127.0.0.1:8800", client=("127.0.0.1", 1))


def test_package_imports():
    for name in PACKAGES:
        assert importlib.import_module(f"stackhull.{name}").__doc__, name


def test_version_flag(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def test_unknown_subcommand_returns_2():
    assert main(["bogus"]) == 2


def test_health():
    r = client().get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": version("stackhull")}


def test_spa_fallback():
    r = client().get("/some/client/route")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")


def test_pyproject_contract():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert project["scripts"]["cs"] == "stackhull.cli:main"
    assert project["scripts"]["stackhull"] == "stackhull.cli:main"
    assert project["requires-python"] == ">=3.12"
