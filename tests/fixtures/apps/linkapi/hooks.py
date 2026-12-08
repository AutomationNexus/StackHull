"""A fixture consumer that links through the provider's API (here: reads the stored key)."""

from __future__ import annotations

from stackhull.lifecycle.hooks import ManagedRef


def link_arr_tv(ctx, provider):
    key = provider.secret("api_key").reveal()
    ctx.remember(key)
    return [ManagedRef("indexer", "1", f"{provider.name} (CS)")]


def unlink_arr_tv(ctx, provider):
    return None
