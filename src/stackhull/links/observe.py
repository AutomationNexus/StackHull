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
* Grafana provisions ``datasources/*.yml`` at start. A removed file does NOT delete the datasource it created, so an
  unlink writes a file with only ``deleteDatasources``; it is a no-op once the datasource is gone, so it can stay.
* Grafana provisions ``alerting/*.yml`` at start too: ``contactPoints`` (a webhook receiver; the credential sits in
  the file, so a hook writes it with the secret flag) and ``deleteContactPoints``, which works like
  ``deleteDatasources``. The observe sync provisions the whole notification policy tree (``notify_policy``) from
  the notification settings: it routes on each rule's ``severity`` to contact points of its own.
* Alloy reads ``config.alloy`` at start (StackHull enables no reload endpoint), so a changed file restarts the container.
  Linked, the file holds the whole log pipeline; unlinked, it holds a comment only, and ``alloy_config(None)``
  is byte for byte the template ``apps/alloy/files/config.alloy.j2`` the install renders.
* An ``unlink_*`` hook is never followed by the reconciler's restart (only ``link_*`` is), so it restarts itself.
"""

from __future__ import annotations

import re
from email.utils import parseaddr
from typing import Any

import yaml

from stackhull.apps.dockerapi import DOCKER_HOST
from stackhull.observe.prometheus_login import APP as PROMETHEUS_APP  # noqa: F401  (re-exported for app hooks)
from stackhull.observe.prometheus_login import SECRET as PROMETHEUS_SECRET  # noqa: F401
from stackhull.observe.prometheus_login import USER as PROMETHEUS_USER  # noqa: F401
from stackhull.observe.loki_login import APP as LOKI_APP  # noqa: F401  (re-exported for app hooks)
from stackhull.observe.loki_login import CRED_FILE as LOKI_CRED_FILE  # noqa: F401
from stackhull.observe.loki_login import SECRET as LOKI_SECRET  # noqa: F401
from stackhull.observe.loki_login import USER as LOKI_USER  # noqa: F401
from stackhull.core import naming
from stackhull.core.secrets import api_key_conforms

HEADER = "# Managed by Stackhull: rewritten when the link syncs, removed when it is unlinked.\n"
METRICS_PATH = "/metrics"  # the Prometheus default, for a provide without a ``path``
ORG_ID = 1  # Grafana's main organisation, the only one StackHull provisions into
CONTACT_TOPIC = naming.NTFY_GRAFANA  # the ntfy topic Grafana's alerts go to; the managed bot user may write our topics only
CONTACT_QUERY = "template=grafana"  # ntfy's built-in template for Grafana's webhook JSON
_CREDENTIAL = re.compile(r"[!-~]{1,512}")  # what a header value can hold: visible ASCII, no space, no CR or LF
_CONTACT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,58}[A-Za-z0-9])?")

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


# The bundled Loki's gateway login: the password is a credential file (``LOKI_CRED_FILE``, the secret file mode) the
# pipeline reads with ``local.file``, never a value in this config.
ALLOY_LOGIN_LABEL = "loki_login"
_ALLOY_LOGIN_FILE = (f'local.file "{ALLOY_LOGIN_LABEL}" {{\n  filename  = "/etc/alloy/{LOKI_CRED_FILE}"\n'
                     "  is_secret = true\n}\n\n")  # fmt: skip
_ALLOY_URL_LINE = '    url = "@PUSH_URL@"\n'
_ALLOY_LOGIN_AUTH = (f'\n    basic_auth {{\n      username = "{LOKI_USER}"\n'
                     f"      password = local.file.{ALLOY_LOGIN_LABEL}.content\n    }}\n")  # fmt: skip


def alloy_config(push_url: str | None, push: str | None = None, *, login: bool = False) -> str:
    """Return ``config.alloy``: the log pipeline pushing to ``push_url``, or the comment-only unlinked form.

    ``push`` is the hub section of a site that pushes to its hub (never a credential: it names credential files);
    ``None`` gives the bytes this function gave before pushing existed. ``login`` sends the bundled Loki's gateway
    login, read from ``LOKI_CRED_FILE``; ``False`` gives the bytes this function gave before the login existed.
    """
    if push_url is None:
        text = _ALLOY_UNLINKED
    elif not re.fullmatch(r"http://[A-Za-z0-9._~:/-]+", push_url):
        raise ValueError(f"not a push URL: {push_url!r}")
    else:
        pipeline = _ALLOY_PIPELINE
        if login:
            pipeline = pipeline.replace('loki.write "@COMPONENT@" {', _ALLOY_LOGIN_FILE + 'loki.write "@COMPONENT@" {')
            pipeline = pipeline.replace(_ALLOY_URL_LINE, _ALLOY_URL_LINE + _ALLOY_LOGIN_AUTH)
        text = (ALLOY_HEADER + pipeline.replace("@COMPONENT@", naming.ALLOY_COMPONENT)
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
    parsed = _alloy_parse(text)
    return None if parsed is None else parsed[:2]


def alloy_login(data: bytes | str | None) -> bool:
    """Whether a ``config.alloy`` this module wrote sends the Loki gateway login (``False`` for any other text)."""
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError:
            return False
    parsed = _alloy_parse(data) if data is not None else None
    return parsed is not None and parsed[2]


def _alloy_parse(text: str) -> tuple[str | None, str | None, bool] | None:
    head, marker, push = text.partition(ALLOY_PUSH_MARKER)
    match = _ALLOY_LOCAL_URL.search(head)
    url = match.group(1) if match else None
    login = url is not None and f'local.file "{ALLOY_LOGIN_LABEL}" {{' in head
    parsed = (url, push if marker else None)
    try:
        return (*parsed, login) if alloy_config(*parsed, login=login) == text else None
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


TARGET_LABEL = f"{naming.TAG}_target"  # every agent scrape's and probe's series carry its id ...
TARGET_KIND_LABEL = f"{naming.TAG}_target_kind"  # ... its kind (``node``, ``pve``, ``probe`` ...) ...
ALERT_LABEL = f"{naming.TAG}_alert"  # ... and ``off`` here when the operator turned its alerts off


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
TARGET_DOWN_MIN_S = 300  # a target is down after five minutes at the least, three scrape intervals at the most
SEVERITIES = ("critical", "warning")  # every rule carries one; the notification policy routes on it
AGENT_SILENT_DEFAULT_S = 180  # ``observe.agent_silent_s``'s default
# added to ``agent_silent_s``: a push lands in the receipt series up to ~30 s late (the receiver flushes them) and
# the hub scrapes its own daemon every 60 s, so a timestamp the hub sees can be ~90 s old while the agent is fine
AGENT_SILENT_SLACK_S = 90
BACKUP_GRACE_S = 7200  # a backup is overdue two hours after its job's longest gap between runs
_FS_TYPES = "ext2|ext3|ext4|xfs|btrfs|zfs|f2fs"
_ON = f'{TARGET_LABEL}!="",{ALERT_LABEL}!="off"'  # every rule reads observe targets only, never one with alerts off
_FS = f'fstype=~"{_FS_TYPES}",{_ON}'
_STORAGE = f'id=~"storage/.+",{_ON}'
_ZFS_BAD = "degraded|faulted|offline|removed|unavail|suspended"  # node_exporter's zpool states other than online
_NO_ADDR = "without (instance, job)"  # one series per target: two that differ only by address alert once
_PUSHED = naming.metric("observe_agent_last_push_timestamp_seconds")  # the hub's receipt time (0: never)
_EXPECTED = naming.metric("observe_agent_expected")
_BACKUP = {k: naming.metric(f"backup_{k}") for k in (  # the node agent's backup script (agent_files)
    "last_success_timestamp_seconds", "expected_interval_seconds", "last_result", "job_covered")}
_GUEST = "by (site, agent, vmid)"  # the backup script's series: one per guest of a node
_CERT_DAYS = f"(min {_NO_ADDR} (probe_ssl_earliest_cert_expiry{{{_ON}}}) - time()) / 86400"
# (slug, title, PromQL, ``for``, severity, summary); ``None`` for ``for`` is the target-down duration the sync computes.
# A comparison without ``bool`` keeps only the series past the threshold (no series: no data, which is OK); with
# ``bool`` every series is 0 or 1 and the threshold (> 0) fires on 1. No PromQL here holds a ``$``: Grafana may
# read one in a provisioning file as an environment variable.
_RULES: tuple[tuple[str, str, str, str | None, str, str], ...] = (
    ("target-down", "Scrape target down", f"min {_NO_ADDR} (up{{{_ON}}}) == bool 0", None, "critical",
     "An observe agent cannot scrape one of its targets."),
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
     f'(pve_up{{id=~"(qemu|lxc)/.+",{_ON}}} == bool 0) * on (site, agent, id) (pve_onboot_status{{{_ON}}} == bool 1)',
     "5m", "warning", "A Proxmox VM or container that starts at boot is not running."),
    ("pve-node-down", "Proxmox node down", f'pve_up{{id=~"node/.+",{_ON}}} == bool 0', "3m", "critical",
     "A Proxmox node is not online in its cluster."),
    ("probe-failed", "Probe failed", f"min {_NO_ADDR} (probe_success{{{_ON}}}) == bool 0", "3m", "critical",
     "A blackbox probe of an observe agent has failed for three minutes."),
    ("cert-expiring", "Certificate expires within 21 days", f"{_CERT_DAYS} < 21 >= 7", "10m", "warning",
     "A probed TLS certificate expires within 21 days."),
    ("cert-expiry-critical", "Certificate expires within 7 days", f"{_CERT_DAYS} < bool 7", "10m", "critical",
     "A probed TLS certificate expires within 7 days, or has expired."),
    ("backup-overdue", "Backup overdue",
     f"(time() - max {_GUEST} ({_BACKUP['last_success_timestamp_seconds']}{{{_ON}}})) > on (site, agent, vmid) "
     f"(max {_GUEST} ({_BACKUP['expected_interval_seconds']}{{{_ON}}}) + {BACKUP_GRACE_S})", "10m", "warning",
     "A guest's newest backup is older than its backup job's schedule allows, plus two hours."),
    ("backup-failed", "Backup failed", f"min {_GUEST} ({_BACKUP['last_result']}{{{_ON}}}) == bool 0", "1m",
     "critical", "The newest backup run of a guest failed."),
    ("backup-uncovered", "Guest with no backup job", f"max {_GUEST} ({_BACKUP['job_covered']}{{{_ON}}}) == bool 0",
     "60m", "warning", "No enabled backup job covers a Proxmox guest."),
    ("zfs-degraded", "ZFS pool degraded",
     f'max {_NO_ADDR} (node_zfs_zpool_state{{state=~"{_ZFS_BAD}",{_ON}}}) == bool 1', "5m", "critical",
     "A ZFS pool of an observed host is not online."),
    ("smart-failing", "SMART health check failing",
     f"min {_NO_ADDR} (smartctl_device_smart_status{{{_ON}}}) == bool 0", "5m", "critical",
     "A disk reports a failing SMART overall-health self-assessment."),
)
_AGENT_SILENT = ("agent-silent", "Observe agent silent", "critical",
                 "An expected observe agent has not pushed for longer than allowed, or has never pushed.")
_DEAD_MAN = ("not-scraped", "Observe targets not scraped", "critical",
             "Fewer observe targets are scraped than StackHull configured: a scrape file is missing or Prometheus is down.")
RULE_UIDS = tuple(f"{RULE_UID_PREFIX}{slug}" for slug in (*(r[0] for r in _RULES), _AGENT_SILENT[0], _DEAD_MAN[0]))


def _hub_series(name: str, hub: str | None) -> str:
    """Return ``name`` read from the hub's own daemon only: its direct scrape, or its own agent's push of it.

    The direct scrape (``SCRAPE_JOB``) has no ``agent`` label; the hub's own site agent pushes them stamped
    ``agent``/``site`` = its site id, from its daemon scrape (``AGENT_DAEMON_JOB``, no ``hull_target``). No other
    source counts, whatever series reach the store.
    """
    direct = f'{name}{{job="{naming.SCRAPE_JOB}",agent=""}}'
    pushed = f'{name}{{job="{naming.AGENT_DAEMON_JOB}",agent="{hub}",site="{hub}",hull_target=""}}'
    return f"{direct} or {pushed}" if hub else direct


def agent_silent_expr(silent_s: int, hub: str | None = None) -> str:
    """Return the agent-silent PromQL: an expected agent whose last push (0: never) is older than ``silent_s``.

    The threshold is ``silent_s + AGENT_SILENT_SLACK_S``, so a 60 s setting never flaps on the flush and scrape lag.

    The hub's receipt series carry ``observe_agent`` and ``observe_site`` (``agent``/``site`` are the hub's own
    stamp), so they are grouped by those and joined on ``hull_observe_agent_expected == 1``; ``label_join`` then
    copies them to ``agent`` and ``site``, the labels the notification policy groups by (no ``$`` needed). Both
    series are read from the hub's own daemon only (``hub`` is this hub's site id, None when it has none).
    """
    if not isinstance(silent_s, int) or isinstance(silent_s, bool) or not 60 <= silent_s <= 86400:
        raise ValueError(f"not an agent-silent threshold: {silent_s!r}")
    if hub is not None and (not isinstance(hub, str) or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?", hub) is None):
        raise ValueError("not a site id")
    by = "by (observe_agent, observe_site)"
    silent = (f"(time() - max {by} ({_hub_series(_PUSHED, hub)})) > {silent_s + AGENT_SILENT_SLACK_S} "
              f"and on (observe_agent, observe_site) (max {by} ({_hub_series(_EXPECTED, hub)}) == 1)")  # fmt: skip
    return f'label_join(label_join({silent}, "agent", "", "observe_agent"), "site", "", "observe_site")'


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


def observe_rules(down_for: str, expected: int, *, agent_silent_s: int = AGENT_SILENT_DEFAULT_S,
                  hub: str | None = None) -> str:
    """Return ``alerting/observe-rules.yml``: the observe rule group in the ``StackHull alerts`` folder.

    ``down_for`` is ``target_down_for(...)``; ``expected`` is how many observe targets with alerts on are scraped.
    The dead-man rule fires when fewer ``up`` series than that exist, or none at all (no data is Alerting there):
    with ``expected`` 0 it is left out and deleted by uid, so an older copy with a higher count cannot fire. No
    rule names a receiver: the provisioned notification policy (``notify_policy``) routes on ``severity``.
    ``agent_silent_s`` is ``observe.agent_silent_s``; ``hub`` is this hub's site id (``agent_silent_expr``).
    """
    if re.fullmatch(r"\d{1,5}[ms]", down_for) is None:
        raise ValueError(f"not a duration: {down_for!r}")
    if not isinstance(expected, int) or isinstance(expected, bool) or not 0 <= expected <= 1000:
        raise ValueError(f"not a target count: {expected!r}")
    rules = [_rule(slug, title, expr, wait or down_for, severity, summary)
             for slug, title, expr, wait, severity, summary in _RULES]  # fmt: skip
    slug, title, severity, summary = _AGENT_SILENT
    rules.append(_rule(slug, title, agent_silent_expr(agent_silent_s, hub), "1m", severity, summary))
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
                if rule["labels"].get("severity") not in SEVERITIES or "$" in str(rule["data"]):
                    return False
        return True
    except (yaml.YAMLError, TypeError, KeyError, AttributeError):
        return False


# ------------------------------------------------------------------ notifications (Grafana): contact points and policy

NOTIFY_FILE = "alerting/notify-policy.yml"  # our contact points and the whole notification policy tree
GRAFANA_INI = "grafana.ini"  # the files root; ``GF_PATHS_CONFIG`` (app.yml) names it, the app ships a default
SMTP_PASSWORD_FILE = "secrets/smtp-password"  # read by Grafana through ``$__file{}``, never written into the ini
PROVISIONING_DIR = "/etc/grafana/provisioning"  # where the Grafana container mounts its files root
NOTIFY_HEADER = "# Managed by StackHull: rewritten by the observe sync from the notification settings. Edits are overwritten.\n"
NTFY_CONTACT, EMAIL_CONTACT = "StackHull ntfy", "StackHull email"
NTFY_UID, EMAIL_UID = naming.grafana_uid("notify-ntfy"), naming.grafana_uid("notify-email")
GROUP_BY = ["alertname", "site", "agent"]  # one notification per rule and agent, whatever instance a series names
# (group_wait, group_interval, repeat_interval)
CRITICAL_TIMING = ("10s", "1m", "4h")  # at once, repeated every four hours while it fires
WARNING_TIMING = ("5m", "30m", "12h")  # grouped, repeated twice a day
DEFAULT_TIMING = ("30s", "5m", "12h")  # an operator's own rule without a severity
_INI_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
_INI_USER = re.compile(r"[A-Za-z0-9._@+=-]{1,128}")
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
_FROM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()&'-]{0,63}")  # a display name the ini holds as it is
FROM_NAME_DEFAULT = "StackHull"
_NTFY_SERVER = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(?::\d{1,5})?(?:/[A-Za-z0-9._~/-]*)?")
_STARTTLS = {"starttls": "MandatoryStartTLS", "tls": "NoStartTLS", "none": "NoStartTLS"}


class Ntfy:
    """The ntfy receiver: a webhook to ``<server>/<topic>?template=grafana``, with the channel's token if it has one.

    The topic is a secret on a public server and the token one everywhere, so the policy file is written with the
    secret flag. A token is only ever sent over https.
    """

    def __init__(self, server: str, topic: str, token: str | None = None) -> None:
        server = (server or "https://ntfy.sh").rstrip("/")
        if _NTFY_SERVER.fullmatch(server) is None:
            raise ValueError("not an ntfy server URL the webhook can hold")
        if not isinstance(topic, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic) is None:
            raise ValueError("not an ntfy topic")
        # no ``$``: Grafana may read one in a provisioning file as an environment variable
        if token is not None and (_CREDENTIAL.fullmatch(token) is None or "$" in token
                                  or not server.startswith("https://")):  # fmt: skip
            raise ValueError("an ntfy token needs https and a header-safe value")
        self.url, self.token, self.scheme = f"{server}/{topic}?{CONTACT_QUERY}", token, "Bearer"
        self.channel_id: str | None = None  # the notification channel it came from (None: the linked sink)

    @classmethod
    def from_sink(cls, raw: bytes | str | None) -> Ntfy | None:
        """Return the ntfy target of a linked ``alert-sink`` contact-point file, or ``None`` when it holds none.

        The link writes the bundled ntfy's in-network webhook (topic ``hull-grafana``, the app's token). The policy
        copies it into its own contact point, so the tree never names the link's: an unlink can delete that one.
        """
        try:
            data = yaml.safe_load(raw) if raw else None
            (point,) = data["contactPoints"]
            (receiver,) = point["receivers"]
            settings = receiver["settings"]
            url = settings["url"]
        except (yaml.YAMLError, KeyError, TypeError, ValueError):
            return None
        if receiver.get("type") != "webhook" or not isinstance(url, str) or "$" in url:
            return None
        if not re.fullmatch(r"http://[A-Za-z0-9._~:/?=&-]+", url):
            return None
        scheme, credential = settings.get("authorization_scheme"), settings.get("authorization_credentials")
        if (scheme is None) != (credential is None):
            return None
        if credential is not None and (not isinstance(credential, str) or _CREDENTIAL.fullmatch(credential) is None
                                       or "$" in credential or not isinstance(scheme, str)
                                       or re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", scheme) is None):  # fmt: skip
            return None
        sink = cls.__new__(cls)
        sink.url, sink.token, sink.scheme, sink.channel_id = url, credential, scheme or "Bearer", None
        return sink

    def receiver(self) -> dict[str, Any]:
        """Return the contact point's webhook receiver."""
        settings: dict[str, Any] = {"url": self.url, "httpMethod": "POST"}
        if self.token is not None:
            settings.update(authorization_scheme=self.scheme, authorization_credentials=self.token)
        return {"uid": NTFY_UID, "type": "webhook", "settings": settings, "disableResolveMessage": False}


class Smtp:
    """Grafana's SMTP server (``[smtp]`` of ``grafana.ini``) and the email receiver's addresses.

    The password never reaches the ini: the ini reads it with ``$__file{}`` from ``SMTP_PASSWORD_FILE``, which the
    sync writes with the secret flag. Implicit TLS works on port 465 only (Grafana's mailer picks it by the port), so
    ``tls`` on another port is refused and the sync reports the channel as skipped. A display-name sender
    (``Name <a@example.com>``) gives ``from_name``; a name the ini cannot hold as it is falls back to StackHull.
    """

    def __init__(self, host: str, port: int | None, security: str, username: str | None, sender: str,
                 to: Any, password: str | None = None) -> None:  # fmt: skip
        if security not in _STARTTLS:
            raise ValueError("not an SMTP security mode")
        port = port or (465 if security == "tls" else 587)
        if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
            raise ValueError("not an SMTP port")
        if security == "tls" and port != 465:
            raise ValueError("Grafana sends implicit TLS on port 465 only: use port 465 or STARTTLS")
        if not isinstance(host, str) or _INI_HOST.fullmatch(host) is None:
            raise ValueError("not an SMTP host the ini can hold")
        if username and (security == "none" or _INI_USER.fullmatch(username) is None):
            raise ValueError("not an SMTP user the ini can hold")
        name, address = parseaddr(sender) if isinstance(sender, str) else ("", "")
        if _ADDRESS.fullmatch(address) is None:
            raise ValueError("not a sender address")
        name = name.strip()
        self.sender_name = name if _FROM_NAME.fullmatch(name) else FROM_NAME_DEFAULT
        items = to if isinstance(to, (list, tuple)) else str(to or "").split(",")
        self.to = [parseaddr(str(a).strip())[1] for a in items if str(a).strip()]
        if not self.to or len(self.to) > 20 or any(_ADDRESS.fullmatch(a) is None for a in self.to):
            raise ValueError("not a recipient list")
        if username and not password:
            raise ValueError("an SMTP user needs a password")
        self.host, self.port, self.security, self.sender = host, port, security, address
        self.username = username or None
        self.password = password if self.username else None

    def receiver(self) -> dict[str, Any]:
        """Return the contact point's email receiver: one mail to every address."""
        return {"uid": EMAIL_UID, "type": "email", "disableResolveMessage": False,
                "settings": {"addresses": ";".join(self.to), "singleEmail": True}}  # fmt: skip


def grafana_ini(smtp: Smtp | None) -> str:
    """Return ``grafana.ini``: only ``[smtp]``, off without a server; the password is a ``$__file{}`` reference."""
    lines = [NOTIFY_HEADER.rstrip("\n").replace("# ", "; ", 1), "[smtp]"]
    if smtp is None:
        lines.append("enabled = false")
    else:
        lines += ["enabled = true", f"host = {smtp.host}:{smtp.port}"]
        if smtp.username:
            lines += [f"user = {smtp.username}", f"password = $__file{{{PROVISIONING_DIR}/{SMTP_PASSWORD_FILE}}}"]
        lines += [f"from_address = {smtp.sender}", f"from_name = {smtp.sender_name}",
                  f"startTLS_policy = {_STARTTLS[smtp.security]}"]  # fmt: skip
    return "\n".join(lines) + "\n"


def _route(receiver: str, timing: tuple[str, str, str], severity: str, *, more: bool = False) -> dict[str, Any]:
    wait, interval, repeat = timing
    route: dict[str, Any] = {"receiver": receiver, "object_matchers": [["severity", "=", severity]],
                             "group_by": GROUP_BY, "group_wait": wait, "group_interval": interval,
                             "repeat_interval": repeat}  # fmt: skip
    if more:
        route["continue"] = True
    return route


def notify_policy(ntfy: Ntfy | None, smtp: Smtp | None) -> str:
    """Return ``alerting/notify-policy.yml``: our contact points and the whole policy tree, or its reset.

    critical goes to ntfy and email at once and repeats every 4 h; warning goes to email (ntfy without email),
    grouped, every 12 h. The default receiver is email, else ntfy. With neither, the tree is reset to Grafana's own
    and our contact points deleted. A contact point of ours that is not wanted is deleted by uid: Grafana applies the
    policy before it deletes, so the old tree never names a deleted contact point.
    """
    data: dict[str, Any] = {"apiVersion": 1}
    points, unused = [], []
    for name, uid, target in ((NTFY_CONTACT, NTFY_UID, ntfy), (EMAIL_CONTACT, EMAIL_UID, smtp)):
        if target is None:
            unused.append({"orgId": ORG_ID, "uid": uid})
        else:
            points.append({"orgId": ORG_ID, "name": name, "receivers": [target.receiver()]})
    if points:
        default = EMAIL_CONTACT if smtp is not None else NTFY_CONTACT
        routes = []
        if ntfy is not None:
            routes.append(_route(NTFY_CONTACT, CRITICAL_TIMING, "critical", more=smtp is not None))
        if smtp is not None:
            routes.append(_route(EMAIL_CONTACT, CRITICAL_TIMING, "critical"))
        routes.append(_route(default, WARNING_TIMING, "warning"))
        wait, interval, repeat = DEFAULT_TIMING
        data["contactPoints"] = points
        data["policies"] = [{"orgId": ORG_ID, "receiver": default, "group_by": GROUP_BY, "group_wait": wait,
                             "group_interval": interval, "repeat_interval": repeat, "routes": routes}]  # fmt: skip
    else:
        data["resetPolicies"] = [ORG_ID]
    if unused:
        data["deleteContactPoints"] = unused
    return NOTIFY_HEADER + yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=False)
