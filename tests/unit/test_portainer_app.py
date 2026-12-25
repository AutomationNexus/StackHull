"""Portainer: what its backup needs."""

from __future__ import annotations

from stackhull.apps.registry import Registry


def test_a_backup_stops_portainer_because_its_database_is_one_live_file():
    assert Registry.load().get("portainer").snapshot.stop is True
