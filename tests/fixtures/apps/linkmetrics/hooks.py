"""A fixture ``metrics`` consumer (a scraper): it records the scrape URL the provider declares."""

from __future__ import annotations

from stackhull.lifecycle.hooks import ManagedRef


def link_metrics(ctx, provider):
    target = f"{provider.url}{provider.provides.path}"
    return [ManagedRef("scrape", provider.id, target)]


def unlink_metrics(ctx, provider):
    return None
