"""Install plan, start/stop order and removal blockers."""

from __future__ import annotations

import logging

from _jobs_helpers import write_app

from stackhull.apps.registry import Registry
from stackhull.lifecycle.order import install_plan, removal_blockers, start_order, stop_order


def registry(tmp_path, **apps):
    for app_id, kw in apps.items():
        write_app(tmp_path, app_id, **kw)
    return Registry.load(tmp_path)


def test_install_plan_lists_missing_requires_first(tmp_path):
    reg = registry(tmp_path, **{"dep-a": {"requires": ["dep-b"]}, "dep-b": {}})
    assert install_plan(reg, "dep-a", set()) == ["dep-b", "dep-a"]
    assert install_plan(reg, "dep-a", {"dep-b"}) == ["dep-a"]
    assert install_plan(reg, "dep-b", set()) == ["dep-b"]
    assert install_plan(reg, "dep-a", {"dep-a", "dep-b"}) == ["dep-a"]  # reinstall of the app


def test_requires_order_the_start(tmp_path):
    reg = registry(tmp_path, **{"dep-a": {"requires": ["dep-b"]}, "dep-b": {}, "zed": {}})
    ids = {"dep-a", "dep-b", "zed"}
    assert start_order(reg, ids, ids) == ["dep-b", "zed", "dep-a"]
    assert stop_order(reg, ids, ids) == ["dep-a", "zed", "dep-b"]


def test_soft_link_edges_order_providers_first(tmp_path):
    reg = registry(
        tmp_path,
        aaa={"consumes": ["torrent-client"]},
        zzz={"provides": ["torrent-client"]},
    )
    both = {"aaa", "zzz"}
    assert start_order(reg, both, both) == ["zzz", "aaa"]
    assert start_order(reg, both, {"aaa"}) == ["aaa", "zzz"]  # an uninstalled provider is no edge
    assert start_order(reg, {"aaa"}, both) == ["aaa"]  # a provider outside the set is no edge


def test_soft_edge_that_would_cycle_is_dropped(tmp_path, caplog):
    # b requires a (hard); a consumes what b provides (soft, would close the cycle)
    reg = registry(
        tmp_path,
        a={"consumes": ["torrent-client"]},
        b={"requires": ["a"], "provides": ["torrent-client"]},
    )
    with caplog.at_level(logging.WARNING):
        assert start_order(reg, {"a", "b"}, {"a", "b"}) == ["a", "b"]
    assert "dropping soft edge a -> b" in caplog.text


def test_removal_blockers_are_installed_dependents_only(tmp_path):
    reg = registry(
        tmp_path,
        base={},
        one={"requires": ["base"]},
        two={"requires": ["base"]},
        other={},
    )
    assert removal_blockers(reg, "base", {"base", "one"}) == ["one"]
    assert removal_blockers(reg, "base", {"base"}) == []
    assert removal_blockers(reg, "other", {"base", "one", "two"}) == []
