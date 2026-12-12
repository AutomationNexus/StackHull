"""Every registered job kind honours the runner's calling contract, and every kind is accounted for.

The runner calls ``spec.locks(params, runtime)`` and then ``spec.fn(ctx, params)``. A kind whose function or lock
callable cannot take those arguments would only fail when a user triggers it, so the contract is checked for the
whole registry. ``DRIVEN`` kinds are also run through the real runner below; ``NOT_YET_DRIVEN`` is the explicit list
of kinds that need a richer fake runtime first. A new kind must be added to one of the two lists.
"""

from __future__ import annotations

import inspect

import pytest

import stackhull.api.lifespan  # noqa: F401  (importing the package registers every kind)
from stackhull.core import jobs

REGISTERED = dict(jobs._KINDS)  # copied at import, before any test swaps the registry

DRIVEN = {"update.digest"}
NOT_YET_DRIVEN = {
    "adguard.dot_reconcile", "app.close_ports", "app.generation_upgrade", "app.install", "app.pcd_check",
    "app.redeploy", "app.remove", "app.restart", "app.start", "app.stop", "app.switch", "app.switch.finalize",
    "app.switch.rollback", "app.takeover_undo", "auth.login_check", "auth.login_guard", "auth.login_policy",
    "auth.setup_check", "backup.restore", "backup.run", "backup.verify", "cert.issue", "cert.safety_net",
    "credentials.verify", "dns.reconcile", "edge.apply", "edge.reconcile", "edge.recover_move", "edge.set_app",
    "health.sweep", "jobs.prune", "links.sync", "migrate.apply", "migrate.dryrun", "migrate.finalize",
    "migrate.rollback", "mounts.reconcile", "net.forward_check", "net.grant_expire", "net.segment",
    "net.stack_reconcile", "network.extra_create", "network.extra_delete", "network.extra_update", "secret.reharvest",
    "secret.rotate", "stalwart.exchange", "storage.layout", "storage.ownership", "system.cleanup", "system.drift_check",
    "system.self_update", "system.setup", "update.apply", "update.check", "update.rollback", "vpn.boot_check",
    "vpn.ipv6_watch", "vpn.redeploy", "vpn.verify",
}


def _binds(fn, *args) -> bool:
    try:
        inspect.signature(fn).bind(*args)
    except TypeError:
        return False
    return True


def test_the_registry_is_not_empty():
    assert len(REGISTERED) > 40


@pytest.mark.parametrize("kind", sorted(REGISTERED))
def test_a_kind_takes_the_arguments_the_runner_passes(kind):
    spec = REGISTERED[kind]
    assert _binds(spec.fn, object(), {}), f"{kind}: fn must accept (ctx, params)"
    assert _binds(spec.locks, {}, object()), f"{kind}: locks must accept (params, runtime)"


def test_every_kind_the_table_names_is_registered_and_the_lists_do_not_overlap():
    named = DRIVEN | NOT_YET_DRIVEN
    assert not DRIVEN & NOT_YET_DRIVEN
    assert not sorted(named - set(REGISTERED)), "a listed kind is no longer registered"
    assert named == set(REGISTERED), "unclassified registered kinds: " + ", ".join(sorted(set(REGISTERED) - named))


def test_update_digest_runs_to_a_terminal_status_through_the_runner(runner):
    rec = runner.run_inline("update.digest", {}, actor="scheduler")
    assert rec.status == "succeeded"
