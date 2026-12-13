"""Golden renders must not depend on the machine's own time zone."""

import pytest

from stackhull.core import settings as settings_module


@pytest.fixture(autouse=True)
def _pinned_timezone(monkeypatch):
    """Pin the default zone so a developer's own zone never changes a golden's ``TZ``."""
    monkeypatch.setattr(settings_module, "host_timezone", lambda *args: "Etc/UTC")
