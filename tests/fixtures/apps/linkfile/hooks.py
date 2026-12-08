"""A fixture consumer that links by writing a file (so a restart is due when it changes)."""

from __future__ import annotations

import json

from stackhull.lifecycle.hooks import ManagedRef


def link_arr_tv(ctx, provider):
    key = provider.secret("api_key").reveal()
    ctx.remember(key)
    body = json.dumps({"url": provider.url, "key": key}, sort_keys=True)
    ctx.files.write("stack", "arr.json", body, secret=True)
    return [ManagedRef("file", "arr.json", f"{provider.name} (CS)")]
