"""Shared builders for the render unit tests."""

import hashlib
from pathlib import Path, PurePosixPath

from stackhull.apps.manifest import load_manifest
from stackhull.core.paths import StatePaths
from stackhull.core.settings import Settings
from stackhull.render.compose import AppAddress, RenderContext
from stackhull.render.files import load_templates

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "golden" / "fixtures"
SETTINGS = {
    "general": {"timezone": "Etc/UTC"},  # pinned: the host default would make goldens machine-dependent
    "paths": {"config_root": "/srv/cs/config", "data_root": "/srv/cs/data"},
    "network": {
        "v4_subnet": "172.30.0.0/24",
        "v4_gateway": "172.30.0.1",
        "v6_subnet": "2001:db8:30::/64",
        "v6_gateway": "2001:db8:30::1",
    },
    "edge": {"domain": "example.com"},
}


def settings(**over):
    return Settings.model_validate({**SETTINGS, **over})


def digest(key: str) -> str:
    return "sha256:" + hashlib.sha256(key.encode()).hexdigest()


def manifest_text() -> str:
    return (FIXTURES / "goldenfix" / "app.yml").read_text(encoding="utf-8")


def manifest():
    return load_manifest(FIXTURES / "goldenfix" / "app.yml")


def heimdall():
    return load_manifest(ROOT / "src/stackhull/apps/heimdall/app.yml")


def templates():
    return load_templates("goldenfix", root=FIXTURES)


def ctx(**over):
    base = {
        "settings": settings(),
        "state": StatePaths(PurePosixPath("/var/lib/stackhull")),
        "digests": {k: digest(k) for k in ("main", "worker", "redis")},
        "rev": 1,
        "app_names": {"goldenprov": "GoldenProv"},
        "app_addresses": {"goldenprov": AppAddress("172.30.0.20", "2001:db8:30::20")},
        "options": {"greeting": "hi"},
    }
    return RenderContext(**{**base, **over})
