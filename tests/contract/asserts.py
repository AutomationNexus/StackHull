"""Contract assertions shared by the link tests."""

from __future__ import annotations


def assert_literal_secret(value) -> None:
    """A credential sent to another app is the literal value: never empty, never a reference."""
    assert isinstance(value, str) and value.strip(), "credential is empty"
    assert not value.startswith("env:"), f"credential is an env reference: {value[:12]}"
    assert "${" not in value and "$(" not in value, "credential is a shell/compose reference"
