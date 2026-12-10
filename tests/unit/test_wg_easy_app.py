"""wg-easy's admin password and the v14 import step: a first-start seed and the setup wizard it needs."""

from __future__ import annotations

from pathlib import Path

from stackhull.apps.registry import Registry

DOCS = Path(__file__).parents[2] / "docs"
M = Registry.load().get("wg-easy")


def test_the_admin_password_is_seeded_on_the_first_start_and_is_not_rotatable():
    by = {s.name: s for s in M.secrets}
    assert set(by) == {"password"}
    password = by["password"]
    assert (password.kind, password.harvest, password.env) == ("password", "preseed", "INIT_PASSWORD")
    # INIT_PASSWORD is read only while the app sets itself up, so a new stored value would not log in
    assert password.rotatable is False


def test_the_migration_step_turns_the_initial_setup_off_to_reach_the_wizard():
    by = {c.id: c.title for c in M.checklist}
    title = by["wg-host-dns"]
    assert "wg0.json" in title
    assert "INIT_ENABLED=false" in title  # the wizard opens only while setup is not done
    assert "INIT_ENABLED back to true" in title
    assert len(title) <= 300  # the manifest caps a checklist title at 300 characters


def test_the_operator_docs_route_the_rotation_into_the_app():
    text = (DOCS / "apps.md").read_text(encoding="utf-8")
    assert "cli db:admin:reset" in text
    assert "cli db:admin:reset --password" in text
    assert "Account → Password" in text  # the panel's own change-password control
