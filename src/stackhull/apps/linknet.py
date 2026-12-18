"""Link networks: private bridges a closed set of bundled apps share beside the StackHull network.

Pure: no Docker, no disk. A manifest's main container may declare ``link_networks`` (names from ``NAMES``) and
``on_default_network: false``; the registry allows that only for ``registry.LINK_NETWORK_ALLOWED``. A sidecar
may declare ``link_networks`` too (a metrics exporter), only for ``registry.SIDECAR_LINK_NETWORK_ALLOWED``
and always beside the StackHull network. The manager creates each network as ``hull-<name>`` (``lifecycle/link_net``); the
render attaches the container to it with the same aliases it has on the StackHull network, so link hooks keep reaching a
provider by its app id.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stackhull.core import naming
from stackhull.docker.controller import label_value, managed_labels

# the closed vocabulary; a new name is a design change
NAMES: tuple[str, ...] = ("observe",)
# link networks a 1.x release made that no app declares any more: never created, never joined, only reported as
# left over by the doctor (``hull-pve`` carried Prometheus and the removed pve-exporter app)
RETIRED: tuple[str, ...] = ("pve",)
CORE = ""  # the core network in ``container_networks`` output (its real name is ``settings.network.name``)
MANAGED_LABEL = "io.stackhull.managed"
NETWORK_LABEL = "io.stackhull.network"
PREFIX = naming.PREFIX


def docker_name(name: str, prefix: str = PREFIX) -> str:
    """Return the Docker network name of link network ``name``: ``hull-<name>`` (the smoke passes its own prefix)."""
    return f"{prefix}{name}"


def labels(name: str) -> dict[str, str]:
    """Return the labels StackHull puts on link network ``name``; both mark it as one StackHull made for that name."""
    return {MANAGED_LABEL: "true", NETWORK_LABEL: f"link:{name}"}


def is_ours(net: Mapping[str, Any] | None, name: str) -> bool:
    """Say whether a network inspect carries both labels of link network ``name`` (either namespace)."""
    have = (net or {}).get("Labels") or {}
    return managed_labels(have) and label_value(have, NETWORK_LABEL) == f"link:{name}"


def members(registry: Any, name: str) -> list[Any]:
    """Return the manifests with a container (main or an allowlisted sidecar) on link network ``name``, by id."""
    return [m for m in registry.all() if name in declared(m)]


def declared(m: Any) -> tuple[str, ...]:
    """Return the link networks an app declares across its containers, sorted (a sidecar's too)."""
    return tuple(sorted({n for c in m.all_containers.values() for n in c.link_networks}))


def on_cs(m: Any, key: str, exposure: str) -> bool:
    """Say whether container ``key`` is on the StackHull network: by default, and always when not ``internal``.

    A ``domain`` or ``lan`` exposure keeps it there, so Traefik's ``http://<id>:<port>`` backend still resolves.
    """
    spec = m.all_containers[key]
    if getattr(spec, "netns", None):  # in main's namespace: on main's networks, never on one of its own
        return False
    return bool(spec.on_default_network) or exposure != "internal"


def container_networks(m: Any, key: str, exposure: str) -> set[str]:
    """Return the networks container ``key`` joins: ``CORE`` (the core network) when ``on_cs``, plus its link names.

    A ``network_mode`` container joins none (the manifest never lets it declare a link network).
    """
    spec = m.all_containers[key]
    if spec.network_mode or getattr(spec, "netns", None):  # a ``netns: main`` sidecar has main's, never its own
        return set()
    out = set(spec.link_networks)
    if on_cs(m, key, exposure):
        out.add(CORE)
    return out


def spec(name: str, subnet: str) -> dict[str, Any]:
    """Return the ``network_create`` keyword arguments of link network ``name`` on ``subnet`` (golden-frozen).

    A plain bridge: not ``internal`` (its members keep their egress), no IPv6 and no static addressing.
    """
    return {"driver": "bridge", "enable_ipv6": False, "internal": False, "ipam": [{"subnet": str(subnet)}],
            "labels": labels(name)}  # fmt: skip
