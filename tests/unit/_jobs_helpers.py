"""Helpers for the job runner tests (fixtures live in conftest.py)."""

from __future__ import annotations


def no_locks(params, runtime):
    """A ``locks`` callable for kinds that take none."""
    return []


def app_locks(params, runtime):
    """A ``locks`` callable that locks ``params["app"]``."""
    return [f"app:{params['app']}"]


APP = """
id: {id}
name: {id}
group: manage
manifest_version: 1
containers:
  main:
    image: example/{id}
    runs_as: {runs_as}
    web_port: 80
exposure: {{ default: lan, allowed: [lan] }}
health: {{ docker: {{ container: main }} }}
requires: {requires}
provides: {provides}
consumes: {consumes}
"""


def write_app(root, app_id, *, runs_as="image", requires=(), provides=(), consumes=()):
    """Write a minimal manifest for ``app_id`` under ``root``."""
    d = root / app_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "app.yml").write_text(
        APP.format(
            id=app_id, runs_as=runs_as, requires=list(requires), provides=list(provides),
            consumes=[{"capability": c, "need": "optional"} for c in consumes],
        ),
        encoding="utf-8",
    )
