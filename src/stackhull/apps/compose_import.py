"""Turn a docker-compose file into draft custom-app definitions (Phase 5: import an existing stack).

Only what a :class:`~stackhull.apps.custom.CustomAppDefinition` can express survives: one service becomes one
draft (image, tag, ports, bind mounts, environment, capabilities, host networking). A named volume, a build-only
service, a port range or a variable substitution the form cannot carry is dropped and said so in ``warnings`` —
the draft always shows exactly what would be created, never a guess.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

MAX_TEXT = 256 * 1024
MAX_SERVICES = 50
_SLUG_OK = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_NON_SLUG = re.compile(r"[^a-z0-9]+")
_VAR = re.compile(r"\$\{?[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}?")


class ComposeError(ValueError):
    """The text is not a compose file this build can read; the message is for the operator."""


def _slug(service: str) -> str | None:
    s = _NON_SLUG.sub("-", service.strip().lower()).strip("-")[:25].strip("-")
    return s if s and _SLUG_OK.match(s) else None


def _image_and_tag(ref: Any) -> tuple[str | None, str, str | None]:
    """``(image, tag, warning)``: a digest is dropped (the form has no field for it) and said so."""
    if not isinstance(ref, str) or not ref.strip():
        return None, "latest", None
    text, warn = ref.strip(), None
    if "@" in text:
        text, digest = text.split("@", 1)
        warn = f"the digest {digest[:19]}… is not carried: the draft pins the tag instead"
    last = text.rsplit("/", 1)[-1]
    if ":" in last:
        image, tag = text.rsplit(":", 1)
        return image, tag, warn
    return text, "latest", warn


def _env(service: dict[str, Any], warnings: list[str]) -> list[dict[str, Any]]:
    raw = service.get("environment") or {}
    pairs: list[tuple[str, Any]] = []
    if isinstance(raw, dict):
        pairs = [(str(k), v) for k, v in raw.items()]
    elif isinstance(raw, list):
        for item in raw:
            text = str(item)
            name, _, value = text.partition("=")
            pairs.append((name, value if "=" in text else None))
    out = []
    for name, value in pairs:
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or ""):
            warnings.append(f"environment entry {name!r} is not a valid name and was dropped")
            continue
        text = "" if value is None else str(value)
        if _VAR.search(text):
            warnings.append(f"{name}: the value uses a variable; it was left empty for you to fill")
            text = ""
        out.append({"name": name, "secret": False, "value": text})
    return out


def _mounts(service: dict[str, Any], warnings: list[str]) -> list[dict[str, Any]]:
    raw = service.get("volumes") or []
    out, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, str):
            parts = item.split(":")
            source = parts[0] if len(parts) > 1 else ""
            target = parts[1] if len(parts) > 1 else parts[0]
            mode = parts[2] if len(parts) > 2 else ""
            kind = "bind" if source.startswith("/") or source.startswith("./") else "volume"
            read_only = "ro" in mode.split(",")
        elif isinstance(item, dict):
            kind = "bind" if item.get("type") == "bind" else "volume"
            source = str(item.get("source") or "")
            target = str(item.get("target") or "")
            read_only = bool(item.get("read_only"))
        else:
            continue
        if not target:
            warnings.append(f"a volume entry {item!r} has no target and was dropped")
            continue
        if kind != "bind":
            warnings.append(f"{target}: a named volume cannot be carried; point a host path at it if you need it")
            continue
        target = target.rstrip("/") or "/"
        if target in seen:
            warnings.append(f"{target}: a second mount on the same target was dropped")
            continue
        seen.add(target)
        source = "" if source.startswith("./") else source  # a relative bind is not this host's path
        if not source:
            warnings.append(f"{target}: a relative or missing source was left empty for you to fill")
        out.append({"kind": "host", "source": source, "target": target, "read_only": read_only})
    return out


def _ports(service: dict[str, Any], warnings: list[str]) -> tuple[list[dict[str, Any]], int | None]:
    """``(ports, web_port)``: ranges and random host ports are dropped with a warning; web_port is the first tcp one."""
    raw = service.get("ports") or []
    out, seen, web = [], set(), None
    for item in raw if isinstance(raw, list) else []:
        host: Any = None
        proto = "tcp"
        if isinstance(item, dict):
            container, host, proto = item.get("target"), item.get("published"), item.get("protocol") or "tcp"
        else:
            text = str(item).split("/")[0]
            proto = str(item).split("/")[1] if "/" in str(item) else "tcp"
            parts = text.rsplit(":", 2)
            container = parts[-1]
            host = parts[-2] if len(parts) >= 2 else None
        try:
            container = int(container)
            host = None if host in (None, "", "0") else int(host)
        except (TypeError, ValueError):
            warnings.append(f"port {item!r} is a range or not a number and was dropped")
            continue
        if proto not in ("tcp", "udp"):
            warnings.append(f"port {item!r}: protocol {proto!r} is not carried and was dropped")
            continue
        if (container, proto) in seen:
            continue
        seen.add((container, proto))
        out.append({"container": container, "host": host, "proto": proto})
        if web is None and proto == "tcp":
            web = container
    return out, web


def drafts(text: str) -> dict[str, Any]:
    """Return ``{"services": [{"service", "draft", "warnings"}], "warnings": [...]}``; raise ``ComposeError``."""
    if len(text) > MAX_TEXT:
        raise ComposeError("the file is larger than 256 KiB")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise ComposeError("the file is not valid YAML") from None
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise ComposeError("this does not look like a compose file: no top-level services mapping")
    services = data["services"]
    if not services:
        raise ComposeError("the file defines no services")
    if len(services) > MAX_SERVICES:
        raise ComposeError(f"the file defines {len(services)} services; import at most {MAX_SERVICES} at a time")
    out, top = [], []
    if len(services) > 1:
        top.append(f"the file defines {len(services)} services: each is offered on its own, one at a time")
    for name, svc in services.items():
        svc = svc if isinstance(svc, dict) else {}
        warnings: list[str] = []
        slug = _slug(str(name))
        if slug is None:
            top.append(f"service {name!r} has no usable id and was skipped")
            continue
        image, tag, warn = _image_and_tag(svc.get("image"))
        if warn:
            warnings.append(warn)
        if image is None:
            top.append(f"service {name!r} builds from a Dockerfile and has no image; it was skipped")
            continue
        network_mode = svc.get("network_mode")
        host_net = network_mode == "host"
        if network_mode is not None and not host_net:
            warnings.append(f"network mode {network_mode!r} cannot be carried; the app gets its own networks")
        ports, web_port = _ports(svc, warnings)
        if host_net and ports:
            warnings.append("host networking publishes nothing: the ports were dropped")
            ports = []
        caps = svc.get("cap_add") or []
        draft = {
            "slug": slug, "image": image, "tag": tag,
            "runs_as": "lsio" if image.startswith("linuxserver/") else "image",
            "web_port": web_port, "health_path": None,
            "privileged": svc.get("privileged") is True,
            "network_mode": "host" if host_net else None,
            "cap_add": [str(c) for c in caps] if isinstance(caps, list) else [],
            "env": _env(svc, warnings), "mounts": _mounts(svc, warnings), "ports": ports,
            "exposure": "internal", "own_login": False, "auth": "sso", "login_check": None,
            "auto_update": False,
        }
        out.append({"service": str(name), "draft": draft, "warnings": warnings})
    if not out:
        raise ComposeError("no service in the file could become an app")
    return {"services": out, "warnings": top}
