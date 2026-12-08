"""A fixture app that handles its own certificate renewal."""

from __future__ import annotations

CALLS: list[tuple[str, str]] = []


def on_cert_renew(ctx, cert):
    CALLS.append((ctx.mode, cert.container_paths["pfx"]))
    return cert.serial
