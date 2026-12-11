"""Paperless's Tika sidecar stays on Tika 3, the line the Paperless client it ships speaks.

That client calls the ``/tika/form`` routes Tika 4 removed, so a Tika 4 sidecar would fail every Office, ODF and
archive document. The sidecar is pinned to the 3.3 release the upstream compose file uses, may take later Tika 3
builds, and is never offered a Tika 4 release.
"""

from __future__ import annotations

from stackhull.apps.registry import Registry
from stackhull.updates import versions


def tika():
    return Registry.load().get("paperless").all_containers["tika"]


def test_the_sidecar_is_pinned_to_the_tika_3_release_paperless_ships_with():
    spec = tika()
    assert spec.image == "docker.io/apache/tika" and spec.tag == "3.3.1.0"
    assert spec.update.scheme == "semver" and spec.update.ceiling == "3"


def test_a_later_tika_3_build_is_offered_and_tika_4_never_is():
    u = tika().update
    tags = ["3.3.1.0", "3.3.3.0", "3.3.3.1", "3.3.3.1-full", "4.0.0", "4.2.0", "latest", "3.3.0.0"]
    best = versions.newest(tags, "3.3.1.0", u.scheme, u.series)
    assert best is not None and best.tag == "3.3.3.1"  # the `-full` image is another variant and never reads as a release
    assert versions.newest(["4.0.0", "4.2.0", "4.3.1"], "3.3.1.0", u.scheme, u.series) is None
    ceiling = versions.parse_ceiling(u.ceiling, u.scheme)
    assert versions.within_ceiling(best, ceiling)
    assert not versions.within_ceiling(versions.parse("4.2.0", "semver", r"\d+\.\d+\.\d+"), ceiling)


def test_a_deployment_below_tika_4_is_blocked_from_it():
    u = tika().update
    (block,) = u.blocks
    bound = versions.parse_bound(block.from_below, u.scheme)
    assert bound is not None and bound.parts == (4, 0, 0)
    assert "/tika/form" in block.reason
