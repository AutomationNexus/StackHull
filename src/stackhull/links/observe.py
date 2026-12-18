"""The files the Observe stack's links write: Prometheus scrape files, Grafana provisioning files, Alloy's pipeline.

Notes
-----
The apps read a directory of StackHull-managed files that sits in ``stacks/<id>/files`` (a read-only ``files`` mount), so a
link hook writes through the ``stack`` root and the file survives a re-render (``.hook-files``). The text is built
here (``yaml.safe_dump`` for YAML, a small validated builder for Alloy) rather than in a template:
``apps/<id>/files/*.j2`` is rendered once at install with no link variables, and a provider's name, host or path
never reaches a config scalar unchecked this way.

* Prometheus 3.x reads ``scrape_config_files`` (a list of globs, each file holding only ``scrape_configs``) at start
  and on a reload. StackHull enables no lifecycle endpoint, so a changed file restarts the container.
* A ``metrics`` provide with ``auth`` never puts its credential in a scrape file: the job names a credential
  file ``scrape/<provider>.cred`` by its path in the Prometheus container (``password_file``, ``credentials_file`` or
  ``http_headers`` ``files``) and the hook writes that file with the secret flag. A header Prometheus reserves would
  make the whole config fail to load, so the mapping refuses those before a file is written.
* A hub's Prometheus also scrapes each enabled federated site: one ``scrape/federation-<site id>.yml`` per site
  (label ``site``) naming its ``scrape/federation-<site id>.cred``, written by the federation sync, not a hook.
* Grafana provisions ``datasources/*.yml`` at start. A removed file does NOT delete the datasource it created, so an
  unlink writes a file with only ``deleteDatasources``; it is a no-op once the datasource is gone, so it can stay.
* Grafana provisions ``alerting/*.yml`` at start too: ``contactPoints`` (a webhook receiver; the credential sits in
  the file, so a hook writes it with the secret flag) and ``deleteContactPoints``, which works like
  ``deleteDatasources``. StackHull provisions no notification policy: a provisioned one takes the whole policy tree over.
* Alloy reads ``config.alloy`` at start (StackHull enables no reload endpoint), so a changed file restarts the container.
  Linked, the file holds the whole log pipeline; unlinked, it holds a comment only, and ``alloy_config(None)``
  is byte for byte the template ``apps/alloy/files/config.alloy.j2`` the install renders.
* An ``unlink_*`` hook is never followed by the reconciler's restart (only ``link_*`` is), so it restarts itself.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import yaml

from stackhull.apps.dockerapi import DOCKER_HOST
from stackhull.observe.prometheus_login import APP as PROMETHEUS_APP  # noqa: F401  (re-exported for app hooks)
from stackhull.observe.prometheus_login import SECRET as PROMETHEUS_SECRET  # noqa: F401
from stackhull.observe.prometheus_login import USER as PROMETHEUS_USER  # noqa: F401
from stackhull.core import naming
from stackhull.core.secrets import api_key_conforms

HEADER = "# Managed by Stackhull: rewritten when the link syncs, removed when it is unlinked.\n"
METRICS_PATH = "/metrics"  # the Prometheus default, for a provide without a ``path``
ORG_ID = 1  # Grafana's main organisation, the only one StackHull provisions into
CONTACT_TOPIC = naming.NTFY_GRAFANA  # the ntfy topic Grafana's alerts go to; the managed bot user may write our topics only
CONTACT_QUERY = "template=grafana"  # ntfy's built-in template for Grafana's webhook JSON
_CREDENTIAL = re.compile(r"[!-~]{1,512}")  # what a header value can hold: visible ASCII, no space, no CR or LF
_CONTACT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,58}[A-Za-z0-9])?")
_SITE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")  # the settings' own federation site slug

PROM_DIR = "/etc/prometheus"  # where the Prometheus container mounts ``stacks/prometheus/files`` (its app.yml)
SCRAPE_USER = naming.SCRAPE_USER  # basic_auth wants a user name: the apps that take a key as the password (Kuma) ignore it
APP_LABEL = f"{naming.TAG}_app"  # the static label every scrape job carries and the dashboards group by
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9-]*")  # what ``ProvideAuth.scheme`` allows
_HEADER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?")  # an HTTP field name, no ``:``, space or CR/LF
# The headers Prometheus owns: its config refuses ``http_headers`` that set one (prometheus/common ``reservedHeaders``;
# ``Authorization`` is the ``authorization`` and ``basic_auth`` blocks'). A refused config stops EVERY scrape, so a
# provide that names one is refused here, before it is written.
_RESERVED_HEADERS = frozenset({
    "authorization", "host", "content-encoding", "content-length", "content-type", "user-agent", "connection",
    "keep-alive", "proxy-authenticate", "proxy-authorization", "www-authenticate"})  # fmt: skip

ALLOY_FILE = "config.alloy"  # in ``stacks/alloy/files``, mounted at ``/etc/alloy``
LOKI_PUSH_PATH = "/loki/api/v1/push"  # Loki's push API, below the log-store provide's own path
_ALIAS = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")  # a DNS name on the StackHull network, never a quote or a space
_BASE_PATH = re.compile(r"/[A-Za-z0-9._~/-]*")  # a URL path with nothing a River string would need escaped
ALLOY_HEADER = "// Managed by Stackhull: rewritten when the link syncs, reset when it is unlinked.\n"
_ALLOY_UNLINKED = ALLOY_HEADER + "// No log-store is linked: nothing reads a container log until one is.\n"
# The pipeline. Alloy ignores DOCKER_HOST, so ``host`` is the private socket of the read-only proxy StackHull renders
# beside it. Two relabel steps with two jobs: ``targets`` picks the containers (only StackHull's own, never Loki, never a
# Docker API proxy, and nothing but the four fields the next step reads survives), ``labels`` picks what a log line
# carries (``labelkeep`` is the whole allowlist: no env, no other container label ever reaches Loki). The stream
# label only exists per line, so it is set where the lines are, in ``relabel_rules`` of the source.
# ``targets`` never picks Loki, and it must stay that way: with ``deletion_mode: disabled`` Loki logs a ``gennumber_loader``
# error per query that must not reach the Errors and warnings panel (``test_observe_files.py``).
# the discovery has no label filter and every rule accepts either label namespace, because a container adopted
# from the predecessor keeps its old labels (Docker labels are immutable) until its next redeploy, and a filtered
# discovery would silently stop reading half the host's logs during the transition.
_ALLOY_PIPELINE = """
discovery.docker "@COMPONENT@" {
  host = "@DOCKER_HOST@"
}

discovery.relabel "targets" {
  targets = discovery.docker.@COMPONENT@.targets

  // only Stackhull's own containers: ours, or the predecessor's labels until a redeploy replaces them
  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_managed",
                     "__meta_docker_container_label_io_cognitivesystems_managed"]
    regex         = ".*true.*"
    action        = "keep"
  }

  // never Loki (its own lines would feed itself) and never a Docker API proxy
  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_app",
                     "__meta_docker_container_label_io_cognitivesystems_app"]
    regex         = "loki;.*|.*;loki"
    action        = "drop"
  }

  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_service",
                     "__meta_docker_container_label_io_cognitivesystems_service"]
    regex         = ".+-dockerapi;.*|.*;.+-dockerapi"
    action        = "drop"
  }

  rule {
    regex  = "__meta_docker_container_(?:id|name|label_(?:io_stackhull|io_cognitivesystems)_(?:app|service))"
    action = "labelkeep"
  }
}

discovery.relabel "labels" {
  targets = []

  rule {
    source_labels = ["__meta_docker_container_name"]
    regex         = "/(.*)"
    target_label  = "container"
  }

  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_app",
                     "__meta_docker_container_label_io_cognitivesystems_app"]
    regex         = "([^;]+);.*"
    target_label  = "app"
  }

  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_app",
                     "__meta_docker_container_label_io_cognitivesystems_app"]
    regex         = "[^;]*;([^;]+)"
    target_label  = "app"
  }

  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_service",
                     "__meta_docker_container_label_io_cognitivesystems_service"]
    regex         = "([^;]+);.*"
    target_label  = "service"
  }

  rule {
    source_labels = ["__meta_docker_container_label_io_stackhull_service",
                     "__meta_docker_container_label_io_cognitivesystems_service"]
    regex         = "[^;]*;([^;]+)"
    target_label  = "service"
  }

  rule {
    source_labels = ["__meta_docker_container_log_stream"]
    target_label  = "stream"
  }

  rule {
    regex  = "container|app|service|stream"
    action = "labelkeep"
  }
}

loki.source.docker "@COMPONENT@" {
  host          = "@DOCKER_HOST@"
  targets       = discovery.relabel.targets.output
  relabel_rules = discovery.relabel.labels.rules
  forward_to    = [loki.write.@COMPONENT@.receiver]
}

loki.write "@COMPONENT@" {
  endpoint {
    url = "@PUSH_URL@"
  }
}
"""


def alloy_push_url(alias: str, port: int | None, path: str | None) -> str:
    """Return the push URL of a ``log-store`` provider; the host, port and path are checked, not escaped."""
    if not isinstance(alias, str) or _ALIAS.fullmatch(alias) is None:
        raise ValueError(f"not a host name the push URL can hold: {alias!r}")
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise ValueError(f"not a port: {port!r}")
    base = (path or "/").rstrip("/")
    if base and _BASE_PATH.fullmatch(base) is None:
        raise ValueError(f"not a path the push URL can hold: {path!r}")
    return f"http://{alias}:{port}{base}{LOKI_PUSH_PATH}"


# A site that pushes to its hub: the observe sync appends ``observe.agent_config.section`` after this line, and the
# container log source forwards to the hub's ``loki.write`` too when that section has one. Without it the file is
# exactly what it was before pushing existed.
ALLOY_PUSH_MARKER = "\n// Pushed to the StackHull hub as well: rewritten by the observe sync. Edits are overwritten.\n"
_ALLOY_HUB_LOGS = 'loki.write "hub" {'
_ALLOY_LOCAL_URL = re.compile(r'\nloki\.write "[a-z0-9_]+" \{\n  endpoint \{\n    url = "(http://[A-Za-z0-9._~:/-]+)"\n')


def alloy_config(push_url: str | None, push: str | None = None) -> str:
    """Return ``config.alloy``: the log pipeline pushing to ``push_url``, or the comment-only unlinked form.

    ``push`` is the hub section of a site that pushes to its hub (never a credential: it names credential files);
    ``None`` gives the bytes this function gave before pushing existed.
    """
    if push_url is None:
        text = _ALLOY_UNLINKED
    elif not re.fullmatch(r"http://[A-Za-z0-9._~:/-]+", push_url):
        raise ValueError(f"not a push URL: {push_url!r}")
    else:
        text = (ALLOY_HEADER + _ALLOY_PIPELINE.replace("@COMPONENT@", naming.ALLOY_COMPONENT)
                .replace("@DOCKER_HOST@", DOCKER_HOST).replace("@PUSH_URL@", push_url))  # fmt: skip
    if push is None:
        return text
    if ALLOY_PUSH_MARKER in push:
        raise ValueError("the hub section cannot hold its own marker")
    if push_url is not None and _ALLOY_HUB_LOGS in push:  # the container logs go to the hub as well
        local = f"forward_to    = [loki.write.{naming.ALLOY_COMPONENT}.receiver]"
        both = f"forward_to    = [loki.write.{naming.ALLOY_COMPONENT}.receiver, loki.write.hub.receiver]"
        text = text.replace(local, both)
    return text + ALLOY_PUSH_MARKER + push


def alloy_parse(data: bytes | str | None) -> tuple[str | None, str | None] | None:
    """Return ``(push_url, push)`` of a ``config.alloy`` this module wrote, or ``None`` for any other text.

    The parse is checked by rendering it again: only bytes ``alloy_config`` gives back exactly are recognised.
    """
    if data is None:
        return None
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
    except UnicodeDecodeError:
        return None
    head, marker, push = text.partition(ALLOY_PUSH_MARKER)
    match = _ALLOY_LOCAL_URL.search(head)
    url = match.group(1) if match else None
    parsed = (url, push if marker else None)
    try:
        return parsed if alloy_config(*parsed) == text else None
    except ValueError:
        return None


def _dump(data: dict[str, Any]) -> str:
    return HEADER + yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=False)


def scrape_file(provider: str) -> str:
    """Return the stack-relative path of the scrape file of a ``metrics`` provider."""
    return f"scrape/{provider}.yml"


def cred_file(provider: str) -> str:
    """Return the stack-relative path of the credential file of a ``metrics`` provider that has ``auth``."""
    return f"scrape/{provider}.cred"


def credential(value: str) -> str:
    """Return ``value`` when a credential file can hold it (visible ASCII, no space); the error never carries it."""
    if not isinstance(value, str) or _CREDENTIAL.fullmatch(value) is None:
        raise ValueError("not a credential a header can hold")
    return value


def api_key_refused(value: str | None) -> bool:
    """Return whether a stored API key is a shape its metrics exporter refuses (20-32 letters or digits)."""
    return not api_key_conforms(value)


def scrape_auth(provider: str, header: str, scheme: str | None) -> dict[str, Any]:
    """Return the job keys that make Prometheus send the credential file as ``header``; the file path, never the value.

    ``Authorization`` with ``Basic`` is ``basic_auth`` (the credential is the password), with another scheme it is
    ``authorization`` of that type, and any other header is ``http_headers`` of one file. An ``Authorization`` without
    a scheme and a header Prometheus reserves cannot be sent, and raise ``ValueError``.
    """
    where = f"{PROM_DIR}/{cred_file(provider)}"
    if not isinstance(header, str) or _HEADER.fullmatch(header) is None:
        raise ValueError(f"not a header name: {header!r}")
    if header.lower() == "authorization":
        if scheme is None or _SCHEME.fullmatch(scheme) is None:
            raise ValueError("an Authorization header needs a scheme")
        if scheme.lower() == "basic":
            return {"basic_auth": {"username": SCRAPE_USER, "password_file": where}}
        return {"authorization": {"type": scheme, "credentials_file": where}}
    if header.lower() in _RESERVED_HEADERS:
        raise ValueError(f"Prometheus owns the {header} header")
    if scheme is not None:
        raise ValueError(f"a scheme is for the Authorization header, not {header}")
    return {"http_headers": {header: {"files": [where]}}}


def scrape(provider: str, target: str, path: str, *, auth: tuple[str, str | None] | None = None,
           interval: int | None = None) -> str:  # fmt: skip
    """Return a scrape file: one job named ``provider``, the ``APP_LABEL`` label and no credential.

    ``auth`` is the provide's ``(header, scheme)``: the job then names the credential file (``scrape_auth``).
    ``interval`` (seconds) is the provide's own ``scrape_interval``: without it the job keeps the global 30 s.
    """
    job: dict[str, Any] = {"job_name": provider, "metrics_path": path}
    if interval is not None:
        job["scrape_interval"] = f"{int(interval)}s"
    if auth is not None:
        job.update(scrape_auth(provider, *auth))
    job["static_configs"] = [{"targets": [target], "labels": {APP_LABEL: provider}}]
    return _dump({"scrape_configs": [job]})


def _federation_id(site_id: Any) -> str:
    """Return the site id when it is the settings' slug; a crafted one never shapes a path or YAML."""
    if not isinstance(site_id, str) or _SITE_ID.fullmatch(site_id) is None:
        raise ValueError(f"not a federation site id: {site_id!r}")
    return site_id


def federation_scrape_file(site_id: str) -> str:
    """Return the stack-relative path of a federated site's scrape file."""
    return f"scrape/federation-{_federation_id(site_id)}.yml"


def federation_cred_file(site_id: str) -> str:
    """Return the stack-relative path of a federated site's credential file."""
    return f"scrape/federation-{_federation_id(site_id)}.cred"


def federation_scrape(site_id: str, url: str, path: str, interval: int | None) -> str:
    """Return a hub's scrape file for one site: job ``federation-<site id>``, label ``site``, credential file.

    ``url`` is the site's own http(s) base URL (a host, an optional port, nothing else): the job scrapes
    ``host:port`` with the URL's scheme, so an https target is never scraped over plain HTTP. The file names
    the credential by its path in the Prometheus container and never holds the value. ``interval`` (seconds)
    is the settings' ``scrape_interval_s``; ``None`` keeps the global 30 s. The site id is the same slug
    settings validates, so it cannot shape a path or a YAML scalar.
    """
    site_id = _federation_id(site_id)
    if not isinstance(url, str) or not url or any(ch.isspace() for ch in url):
        raise ValueError("not a federation target")
    try:
        parts = urlsplit(url)
        port = parts.port  # accessing it validates the port (ValueError on a bad or out-of-range one)
    except ValueError:
        raise ValueError("not a federation target") from None
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.path not in ("", "/") or parts.query or parts.fragment
            or "?" in url or "#" in url):
        raise ValueError("not a federation target")
    host = parts.hostname
    port = port or (443 if parts.scheme == "https" else 80)
    target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    if not isinstance(path, str) or _BASE_PATH.fullmatch(path) is None:
        raise ValueError(f"not a metrics path: {path!r}")
    job: dict[str, Any] = {"job_name": f"federation-{site_id}", "metrics_path": path}
    if parts.scheme == "https":
        job["scheme"] = "https"
    if interval is not None:
        if not isinstance(interval, int) or isinstance(interval, bool) or interval <= 0:
            raise ValueError(f"not a scrape interval: {interval!r}")
        job["scrape_interval"] = f"{interval}s"
    job["authorization"] = {"type": "Bearer",
                            "credentials_file": f"{PROM_DIR}/{federation_cred_file(site_id)}"}  # fmt: skip
    job["static_configs"] = [{"targets": [target], "labels": {"site": site_id}}]
    return _dump({"scrape_configs": [job]})


OBSERVE_PREFIX = "observe_"  # the job name and file stem of a target: an app id never holds an underscore
TARGET_LABEL = f"{naming.TAG}_target"  # every observe target's series carry its id ...
TARGET_KIND_LABEL = f"{naming.TAG}_target_kind"  # ... its kind (``node`` or ``pve``) ...
ALERT_LABEL = f"{naming.TAG}_alert"  # ... and ``off`` here when the operator turned its alerts off
PVE_EXPORTER = "pve-exporter:9221"  # the pve-exporter app on hull-pve: it, not Prometheus, holds the token
PVE_PATH = "/pve"
_OBSERVE_ADDRESS = re.compile(r"(?:\[[0-9a-f:.]+\]|[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?):\d{1,5}")
_OBSERVE_LABEL = re.compile(r"[A-Za-z0-9._-]{1,63}")
_OBSERVE_USER = re.compile(r"[A-Za-z0-9._@-]{1,64}")
_OBSERVE_KEYS = frozenset({
    "job_name", "metrics_path", "scheme", "scrape_interval", "params", "tls_config", "basic_auth", "authorization",
    "static_configs", "relabel_configs"})  # fmt: skip


def _observe_id(target_id: Any) -> str:
    """Return the target id when it is the settings' slug; a crafted one never shapes a path or YAML."""
    if not isinstance(target_id, str) or _SITE_ID.fullmatch(target_id) is None:
        raise ValueError(f"not an observe target id: {target_id!r}")
    return target_id


def observe_scrape_file(target_id: str) -> str:
    """Return the stack-relative path of an observe target's scrape file: ``scrape/observe_<id>.yml``."""
    return f"scrape/{OBSERVE_PREFIX}{_observe_id(target_id)}.yml"


def observe_cred_file(target_id: str) -> str:
    """Return the stack-relative path of an observe target's credential file (``*.cred`` is never loaded as config)."""
    return f"scrape/{OBSERVE_PREFIX}{_observe_id(target_id)}.cred"


def _observe_labels(target: Any) -> dict[str, str]:
    """Return a target's static labels: ``host`` (the id unless set), ``role``, ``site``, its id, kind and alert opt-out."""
    labels = {"host": target.host or target.id}
    if target.role:
        labels["role"] = target.role
    if target.site:
        labels["site"] = target.site
    labels[TARGET_LABEL] = target.id
    labels[TARGET_KIND_LABEL] = target.kind
    if not target.alerts:
        labels[ALERT_LABEL] = "off"
    for value in labels.values():
        if _OBSERVE_LABEL.fullmatch(value) is None:
            raise ValueError("not a label value a scrape file can hold")
    return labels


def _observe_interval(interval: Any) -> str:
    if not isinstance(interval, int) or isinstance(interval, bool) or not 15 <= interval <= 3600:
        raise ValueError(f"not a scrape interval: {interval!r}")
    return f"{interval}s"


def observe_scrape(target: Any, interval: int) -> str:
    """Return the scrape file of one observe target (an ``ObserveTarget``): one job ``observe_<id>``, no credential.

    ``node``: Prometheus scrapes the address itself, with the target's scheme, path and TLS check; ``basic`` and
    ``bearer`` auth name ``scrape/observe_<id>.cred`` by its path in the container (the password or the token).
    ``pve``: Prometheus asks the pve-exporter app for ``/pve?module=<id>&target=<address>``; the exporter's
    ``pve.yml`` module ``<id>`` holds the API token, so no Prometheus file ever does. ``interval`` (seconds) is the
    group's ``scrape_interval_s``; the target's own ``interval_s`` wins. Every value is re-checked here, so a stored
    row that skipped the settings validation still cannot shape the YAML.
    """
    target_id = _observe_id(target.id)
    address = target.address
    if not isinstance(address, str) or _OBSERVE_ADDRESS.fullmatch(address) is None:
        raise ValueError("not an observe target address")
    job: dict[str, Any] = {"job_name": f"{OBSERVE_PREFIX}{target_id}"}
    every = _observe_interval(target.interval_s if target.interval_s is not None else interval)
    static = [{"targets": [address], "labels": _observe_labels(target)}]
    if target.kind == "node":
        path = target.metrics_path
        if not isinstance(path, str) or _BASE_PATH.fullmatch(path) is None:
            raise ValueError(f"not a metrics path: {path!r}")
        job["metrics_path"] = path
        if target.scheme == "https":
            job["scheme"] = "https"
            if not target.tls_verify:
                job["tls_config"] = {"insecure_skip_verify": True}
        elif target.scheme != "http":
            raise ValueError("not a scrape scheme")
        job["scrape_interval"] = every
        where = f"{PROM_DIR}/{observe_cred_file(target_id)}"
        if target.auth == "basic":
            if not isinstance(target.auth_user, str) or _OBSERVE_USER.fullmatch(target.auth_user) is None:
                raise ValueError("not a basic-auth user")
            job["basic_auth"] = {"username": target.auth_user, "password_file": where}
        elif target.auth == "bearer":
            job["authorization"] = {"type": "Bearer", "credentials_file": where}
        elif target.auth != "none":
            raise ValueError("not a scrape auth")
        job["static_configs"] = static
    elif target.kind == "pve":
        job["metrics_path"] = PVE_PATH
        job["scrape_interval"] = every
        job["params"] = {"module": [target_id], "cluster": ["1"], "node": ["1"]}
        job["static_configs"] = static
        # the PVE host goes to the exporter as ``target`` and stays the ``instance``; the exporter is scraped
        job["relabel_configs"] = [
            {"source_labels": ["__address__"], "target_label": "__param_target"},
            {"source_labels": ["__param_target"], "target_label": "instance"},
            {"target_label": "__address__", "replacement": PVE_EXPORTER},
        ]
    else:
        raise ValueError("not an observe target kind")
    return _dump({"scrape_configs": [job]})


def observe_scrape_ok(text: str, target_id: str) -> bool:
    """Say whether ``text`` reads back as the one-job scrape file ``observe_scrape`` builds for ``target_id``.

    The Python-side check the sync uses when ``promtool`` cannot judge (Prometheus is stopped, or the check
    could not run): it re-reads the YAML and allows only the keys and shapes this module writes.
    """
    try:
        data = yaml.safe_load(text)
        jobs = data["scrape_configs"]
        if set(data) != {"scrape_configs"} or not isinstance(jobs, list) or len(jobs) != 1:
            return False
        job = jobs[0]
        if not isinstance(job, dict) or not set(job) <= _OBSERVE_KEYS:
            return False
        if job.get("job_name") != f"{OBSERVE_PREFIX}{_observe_id(target_id)}":
            return False
        if _BASE_PATH.fullmatch(str(job.get("metrics_path", ""))) is None:
            return False
        if re.fullmatch(r"\d{2,4}s", str(job.get("scrape_interval", ""))) is None:
            return False
        static = job["static_configs"]
        if not isinstance(static, list) or len(static) != 1 or set(static[0]) != {"targets", "labels"}:
            return False
        targets, labels = static[0]["targets"], static[0]["labels"]
        if not (isinstance(targets, list) and len(targets) == 1 and isinstance(targets[0], str)
                and _OBSERVE_ADDRESS.fullmatch(targets[0])):
            return False
        return isinstance(labels, dict) and all(
            isinstance(k, str) and isinstance(v, str) and _OBSERVE_LABEL.fullmatch(v) for k, v in labels.items())
    except (yaml.YAMLError, KeyError, TypeError, IndexError, AttributeError, ValueError):
        return False


_PVE_USER = re.compile(r"[A-Za-z0-9._-]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}")  # settings' own ``pve_user``
_PVE_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9._-]{1,63}")  # settings' own ``pve_key_name``


def pve_modules(targets: Any, tokens: dict[str, str]) -> str:
    """Return the pve-exporter's ``pve.yml``: one module per pve target in ``tokens`` (target id -> token value).

    The exporter (3.12.0, ``config_from_yaml``) reads the file once at start and takes its TOP-LEVEL keys as
    module names (there is no ``modules:`` wrapper); a request's ``module`` parameter picks one. It refuses an
    empty mapping ("No modules specified") and does not start, so a caller with no pve target must not write
    this file for a running exporter. The file holds the API token values: it is written with the secret flag
    (0640) and rewritten whole. A target without a token in ``tokens`` gets no module, so its scrape fails
    rather than using another target's token.
    """
    modules: dict[str, Any] = {}
    for target in targets:
        if target.kind != "pve" or target.id not in tokens:
            continue
        if _PVE_USER.fullmatch(str(target.pve_user)) is None or _PVE_TOKEN.fullmatch(str(target.pve_key_name)) is None:
            raise ValueError(f"not a PVE API token identity for {_observe_id(target.id)}")
        modules[_observe_id(target.id)] = {
            "user": target.pve_user, "token_name": target.pve_key_name,
            "token_value": credential(tokens[target.id]), "verify_ssl": bool(target.verify_ssl)}  # fmt: skip
    return _dump(modules)


def pve_modules_ok(text: str, target_ids: Any) -> bool:
    """Say whether ``text`` reads back as the ``pve.yml`` ``pve_modules`` builds for exactly ``target_ids``.

    The exporter exits at its start on a file it cannot use, and the sync restarts it after a change, so a file is
    written only when it passes: a non-empty mapping with one module per id, each holding the four keys the builder
    writes and nothing else.
    """
    try:
        data = yaml.safe_load(text)
        if not isinstance(data, dict) or not data or set(data) != set(target_ids):
            return False
        for module in data.values():
            if not isinstance(module, dict) or set(module) != {"user", "token_name", "token_value", "verify_ssl"}:
                return False
            if not (isinstance(module["user"], str) and _PVE_USER.fullmatch(module["user"])
                    and isinstance(module["token_name"], str) and _PVE_TOKEN.fullmatch(module["token_name"])
                    and isinstance(module["token_value"], str) and _CREDENTIAL.fullmatch(module["token_value"])
                    and isinstance(module["verify_ssl"], bool)):
                return False
        return True
    except (yaml.YAMLError, TypeError, ValueError):
        return False


def datasource_file(provider: str) -> str:
    """Return the stack-relative path of the datasource file of a ``metrics-store`` or ``log-store`` provider."""
    return f"datasources/{naming.TAG}-{provider}.yml"


def retired_path(rel: str) -> str:
    """Return the name ``rel`` had before the tag rename, or ``rel`` itself when it does not carry the tag.

    ``datasources/hull-prometheus.yml`` -> ``datasources/cs-prometheus.yml``. A host that ran a pre-rename
    release still has the old file; the link's next sync replaces or removes it.
    """
    head, _, name = rel.rpartition("/")
    if not name.startswith(f"{naming.TAG}-"):
        return rel
    old = f"{naming.OLD_TAG}{name[len(naming.TAG):]}"
    return f"{head}/{old}" if head else old


def retire_old(ctx: Any, rel: str) -> bool:
    """Remove the pre-rename file of the output at ``rel``; return whether one was there (a migrating host)."""
    old = retired_path(rel)
    return old != rel and ctx.files.remove("stack", old)


def datasource(provider: str, name: str, kind: str, url: str, *, default: bool, retire: bool = False,
               basic_auth: tuple[str, str] | None = None) -> str:
    """Return a provisioned datasource: uid ``<tag>-<provider>``, proxied by Grafana, not editable in the UI.

    ``retire`` adds ``deleteDatasources`` for the display name, run before Grafana creates the entries of the
    same file: the pre-rename datasource (same name, old uid) goes and the new one is created in one pass, so a
    migrating host ends with one datasource, not two. The caller passes it only on the sync that removes the
    pre-rename file, so it runs once.

    ``basic_auth`` (user, password) makes Grafana log in to the store (Prometheus' web.yml login): the password
    goes in ``secureJsonData``, which Grafana encrypts in its database, and the caller writes the file with the
    secret flag.
    """
    entry: dict[str, Any] = {"name": name, "type": kind, "uid": naming.grafana_uid(provider), "access": "proxy",
                             "url": url, "isDefault": default, "editable": False}  # fmt: skip
    if basic_auth is not None:
        user, password = basic_auth
        credential(password)  # a value a header can carry; the error never names it
        entry |= {"basicAuth": True, "basicAuthUser": user, "secureJsonData": {"basicAuthPassword": password}}
    data: dict[str, Any] = {"apiVersion": 1, "datasources": [entry]}
    if retire:
        data = {"apiVersion": 1, "deleteDatasources": [{"name": name, "orgId": ORG_ID}], "datasources": [entry]}
    return _dump(data)


def datasource_delete(name: str) -> str:
    """Return the file that deletes the datasource ``name``: only ``deleteDatasources``, so it stays harmless."""
    return _dump({"apiVersion": 1, "deleteDatasources": [{"name": name, "orgId": ORG_ID}]})


def contact_point_file(provider: str) -> str:
    """Return the stack-relative path of the contact-point file of an ``alert-sink`` provider."""
    return f"alerting/{naming.TAG}-{provider}.yml"


def contact_point_url(alias: str, port: int | None, path: str | None) -> str:
    """Return the webhook URL of an ``alert-sink`` provider: its topic and the ntfy template of Grafana's payload."""
    if not isinstance(alias, str) or _ALIAS.fullmatch(alias) is None:
        raise ValueError(f"not a host name the webhook URL can hold: {alias!r}")
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise ValueError(f"not a port: {port!r}")
    base = (path or "/").rstrip("/")
    if base and _BASE_PATH.fullmatch(base) is None:
        raise ValueError(f"not a path the webhook URL can hold: {path!r}")
    return f"http://{alias}:{port}{base}/{CONTACT_TOPIC}?{CONTACT_QUERY}"


def contact_point(provider: str, name: str, url: str, *, scheme: str | None = None,
                  credentials: str | None = None, retire: bool = False) -> str:  # fmt: skip
    """Return a provisioned contact point: uid ``<tag>-<provider>``, one webhook receiver POSTing to ``url``.

    ``scheme`` and ``credentials`` (both or neither) are Grafana's ``Authorization`` header: ``<scheme> <credentials>``.
    The file holds the credential, so write it with the secret flag. ``retire`` first deletes the contact point of
    the pre-rename uid (by uid, so nothing else is touched) on the one sync that removes the old file.
    """
    if _CONTACT_NAME.fullmatch(name) is None:
        raise ValueError(f"not a contact point name: {name!r}")
    if not re.fullmatch(r"http://[A-Za-z0-9._~:/?=&-]+", url):
        raise ValueError(f"not a webhook URL: {url!r}")
    settings: dict[str, Any] = {"url": url, "httpMethod": "POST"}
    if (scheme is None) != (credentials is None):
        raise ValueError("a scheme and a credential go together")
    if credentials is not None:
        if _CREDENTIAL.fullmatch(credentials) is None:
            raise ValueError("not a credential a header can hold")
        if not isinstance(scheme, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", scheme) is None:
            raise ValueError(f"not an authorization scheme: {scheme!r}")
        settings.update(authorization_scheme=scheme, authorization_credentials=credentials)
    receiver = {"uid": naming.grafana_uid(provider), "type": "webhook", "settings": settings, "disableResolveMessage": False}
    data: dict[str, Any] = {"apiVersion": 1, "contactPoints": [{"orgId": ORG_ID, "name": name, "receivers": [receiver]}]}
    if retire:
        old = f"{naming.OLD_TAG}-{provider}"
        data = {"apiVersion": 1, "deleteContactPoints": [{"orgId": ORG_ID, "uid": old}],
                "contactPoints": data["contactPoints"]}  # fmt: skip
    return _dump(data)


def contact_point_delete(provider: str) -> str:
    """Return the file that deletes the contact point of ``provider``: only ``deleteContactPoints``, so it stays harmless."""
    return _dump({"apiVersion": 1, "deleteContactPoints": [{"orgId": ORG_ID, "uid": naming.grafana_uid(provider)}]})


def restart_if_running(ctx: Any) -> bool:
    """Restart the app's container when it runs; a stopped one reads the new files at its next start."""
    restarted = False
    for name in ctx.docker.containers():
        if ((ctx.docker.inspect(name) or {}).get("State") or {}).get("Running"):
            ctx.docker.restart(name)
            restarted = True
    return restarted


# ------------------------------------------------------------------ the observe alert rules (Grafana)

RULES_FILE = "alerting/observe-rules.yml"  # in Grafana's files root, mounted at /etc/grafana/provisioning
RULES_HEADER = "# Managed by StackHull: rewritten by the observe sync. Edits are overwritten.\n"
RULE_GROUP = "observe"
RULE_FOLDER = "StackHull alerts"
RULE_INTERVAL = "1m"  # how often Grafana evaluates the group
RULE_DATASOURCE = naming.grafana_uid("prometheus")  # the provisioned metrics-store datasource (``hull-prometheus``)
RULE_EXPR_DATASOURCE = "__expr__"  # Grafana's own server-side expressions (reduce, threshold)
RULE_UID_PREFIX = f"{naming.TAG}-obs-"
RULE_RANGE_S = 600  # the query's relative time range: the last ten minutes, evaluated as an instant query
TARGET_DOWN_MIN_S = 180  # a target is down after three minutes at the least, three scrape intervals at the most
_FS_TYPES = "ext2|ext3|ext4|xfs|btrfs|zfs|f2fs"
_ON = f'{TARGET_LABEL}!="",{ALERT_LABEL}!="off"'  # every rule reads observe targets only, never one with alerts off
_FS = f'fstype=~"{_FS_TYPES}",{_ON}'
_STORAGE = f'id=~"storage/.+",{_ON}'
# (slug, title, PromQL, ``for``, severity, summary); ``None`` for ``for`` is the target-down duration the sync computes.
# A comparison without ``bool`` keeps only the series past the threshold (no series: no data, which is OK); with
# ``bool`` every series is 0 or 1 and the threshold (> 0) fires on 1.
_RULES: tuple[tuple[str, str, str, str | None, str, str], ...] = (
    ("target-down", "Observe target down", f"up{{{_ON}}} == bool 0", None, "warning",
     "Prometheus cannot scrape an observe target."),
    ("fs-full", "Filesystem over 85 percent",
     f"100 * (1 - node_filesystem_avail_bytes{{{_FS}}} / (node_filesystem_size_bytes{{{_FS}}} > 0)) > 85", "10m",
     "warning", "A filesystem of an observed host is more than 85 percent full."),
    ("pve-storage-full", "Proxmox storage over 85 percent",
     f"100 * pve_disk_usage_bytes{{{_STORAGE}}} / (pve_disk_size_bytes{{{_STORAGE}}} > 0) > 85", "10m", "warning",
     "A Proxmox storage is more than 85 percent full."),
    ("memory-pressure", "Memory pressure",
     f"100 * (1 - node_memory_MemAvailable_bytes{{{_ON}}} / node_memory_MemTotal_bytes{{{_ON}}}) > 90", "15m",
     "warning", "An observed host has had less than 10 percent of its memory available for 15 minutes."),
    ("systemd-failed", "Failed systemd unit", f'node_systemd_unit_state{{state="failed",{_ON}}} == 1', "5m",
     "warning", "A systemd unit of an observed host is in the failed state."),
    ("guest-stopped", "Guest stopped that starts at boot",
     f'(pve_up{{id=~"(qemu|lxc)/.+",{_ON}}} == bool 0) * on(id, instance) (pve_onboot_status{{{_ON}}} == bool 1)',
     "5m", "warning", "A Proxmox VM or container that starts at boot is not running."),
    ("pve-node-down", "Proxmox node down", f'pve_up{{id=~"node/.+",{_ON}}} == bool 0', "3m", "critical",
     "A Proxmox node is not online in its cluster."),
)
_DEAD_MAN = ("not-scraped", "Observe targets not scraped", "critical",
             "Fewer observe targets are scraped than StackHull configured: a scrape file is missing or Prometheus is down.")
RULE_UIDS = tuple(f"{RULE_UID_PREFIX}{slug}" for slug in (*(r[0] for r in _RULES), _DEAD_MAN[0]))


def _duration(seconds: int) -> str:
    return f"{seconds // 60}m" if seconds % 60 == 0 else f"{seconds}s"


def target_down_for(intervals: Any) -> str:
    """Return the target-down rule's ``for``: three of the longest scrape interval (seconds), three minutes at the least."""
    longest = 0
    for interval in intervals:
        if not isinstance(interval, int) or isinstance(interval, bool) or not 15 <= interval <= 3600:
            raise ValueError(f"not a scrape interval: {interval!r}")
        longest = max(longest, interval)
    return _duration(max(TARGET_DOWN_MIN_S, 3 * longest))


def _rule(slug: str, title: str, expr: str, wait: str, severity: str, summary: str, *, no_data: str = "OK",
          exec_err: str = "KeepLast") -> dict[str, Any]:  # fmt: skip
    """One Grafana alert rule: A queries Prometheus, B reduces each series to its last value, C fires above 0.

    ``exec_err`` is what a failed evaluation (Prometheus unreachable, a query error) does. A data rule keeps its
    last state (``KeepLast``), so a Prometheus restart neither fires every rule nor resolves a real alert; only
    the dead-man rule, which exists to say that scraping stopped, fires on it (``Alerting``).
    """
    expr_ds = {"type": RULE_EXPR_DATASOURCE, "uid": RULE_EXPR_DATASOURCE}
    data = [
        {"refId": "A", "relativeTimeRange": {"from": RULE_RANGE_S, "to": 0}, "datasourceUid": RULE_DATASOURCE,
         "model": {"refId": "A", "expr": expr, "instant": True, "range": False, "intervalMs": 1000,
                   "maxDataPoints": 43200}},
        {"refId": "B", "relativeTimeRange": {"from": 0, "to": 0}, "datasourceUid": RULE_EXPR_DATASOURCE,
         "model": {"refId": "B", "type": "reduce", "expression": "A", "reducer": "last", "datasource": expr_ds}},
        {"refId": "C", "relativeTimeRange": {"from": 0, "to": 0}, "datasourceUid": RULE_EXPR_DATASOURCE,
         "model": {"refId": "C", "type": "threshold", "expression": "B", "datasource": expr_ds,
                   "conditions": [{"evaluator": {"type": "gt", "params": [0]}}]}},
    ]  # fmt: skip
    return {"uid": f"{RULE_UID_PREFIX}{slug}", "title": title, "condition": "C", "data": data,
            "noDataState": no_data, "execErrState": exec_err, "for": wait,
            "annotations": {"summary": summary}, "labels": {"severity": severity, "component": "observe"},
            "isPaused": False}  # fmt: skip


def observe_rules(down_for: str, expected: int) -> str:
    """Return ``alerting/observe-rules.yml``: the observe rule group in the ``StackHull alerts`` folder.

    ``down_for`` is ``target_down_for(...)``; ``expected`` is how many observe targets with alerts on are scraped.
    The dead-man rule fires when fewer ``up`` series than that exist, or none at all (no data is Alerting there):
    with ``expected`` 0 it is left out and deleted by uid, so an older copy with a higher count cannot fire. No
    rule names a receiver: Grafana's default notification policy routes them (the operator points it at ntfy).
    """
    if re.fullmatch(r"\d{1,5}[ms]", down_for) is None:
        raise ValueError(f"not a duration: {down_for!r}")
    if not isinstance(expected, int) or isinstance(expected, bool) or not 0 <= expected <= 1000:
        raise ValueError(f"not a target count: {expected!r}")
    rules = [_rule(slug, title, expr, wait or down_for, severity, summary)
             for slug, title, expr, wait, severity, summary in _RULES]  # fmt: skip
    data: dict[str, Any] = {"apiVersion": 1}
    slug, title, severity, summary = _DEAD_MAN
    if expected:
        rules.insert(1, _rule(slug, title, f'count(up{{{_ON}}}) < bool {expected}', down_for, severity, summary,
                              no_data="Alerting", exec_err="Alerting"))  # fmt: skip
    else:
        data["deleteRules"] = [{"orgId": ORG_ID, "uid": f"{RULE_UID_PREFIX}{slug}"}]
    data["groups"] = [{"orgId": ORG_ID, "name": RULE_GROUP, "folder": RULE_FOLDER, "interval": RULE_INTERVAL,
                       "rules": rules}]  # fmt: skip
    return RULES_HEADER + yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=False)


def observe_rules_delete() -> str:
    """Return the file that deletes every observe rule by uid: only ``deleteRules``, so it stays harmless."""
    data = {"apiVersion": 1, "deleteRules": [{"orgId": ORG_ID, "uid": uid} for uid in RULE_UIDS]}
    return RULES_HEADER + yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=False)


def observe_rules_ok(text: str) -> bool:
    """Say whether ``text`` reads back as a file ``observe_rules`` or ``observe_rules_delete`` builds.

    Grafana reads every ``alerting/*.yml`` at start, so a file it cannot read is never written: the keys, the
    known uids, the folder, the data sources and a ``for`` on every rule are checked.
    """
    try:
        data = yaml.safe_load(text)
        if not isinstance(data, dict) or data.get("apiVersion") != 1 or not set(data) <= {
                "apiVersion", "groups", "deleteRules"}:  # fmt: skip
            return False
        for entry in data.get("deleteRules", []):
            if entry != {"orgId": ORG_ID, "uid": entry.get("uid")} or entry["uid"] not in RULE_UIDS:
                return False
        groups = data.get("groups", [])
        if len(groups) > 1 or (not groups and not data.get("deleteRules")):
            return False
        for group in groups:
            if (group.get("orgId"), group.get("name"), group.get("folder")) != (ORG_ID, RULE_GROUP, RULE_FOLDER):
                return False
            rules = group["rules"]
            if not rules or len({r["uid"] for r in rules}) != len(rules):
                return False
            for rule in rules:
                if rule["uid"] not in RULE_UIDS or re.fullmatch(r"\d{1,5}[ms]", str(rule.get("for"))) is None:
                    return False
                if [d["datasourceUid"] for d in rule["data"]] != [RULE_DATASOURCE, RULE_EXPR_DATASOURCE,
                                                                  RULE_EXPR_DATASOURCE]:  # fmt: skip
                    return False
                if rule["condition"] != "C" or "notification_settings" in rule:
                    return False
        return True
    except (yaml.YAMLError, TypeError, KeyError, AttributeError):
        return False
