"""Render one push agent's Grafana Alloy configuration, and the files ``hull observe agent bundle`` writes.

Notes
-----
A ``node`` agent is the Alloy deb on a host outside StackHull (a Proxmox node): it replaces the host's
node_exporter with ``prometheus.exporter.unix`` (zfs and textfile collectors), scrapes the agent's ``scrape``
entries, runs its blackbox ``probes``, reads the systemd journal, and pushes everything to the hub's ingest paths.
A ``site`` agent is another StackHull site's bundled Alloy: it scrapes its own daemon's ``/api/metrics`` with the
daemon's scrape bearer, runs its probes, and pushes metrics plus a second ``loki.write`` (``HUB_LOGS_RECEIVER``) to
the hub; wiring that into the bundled Alloy app is the app's job, this module only renders text.

Every credential is a reference, never a value: the push token is ``sys.env("HULL_INGEST_TOKEN")`` (or, with
``secrets="file"``, a ``local.file`` read of a credentials file). A scrape's bearer token, basic-auth password or
SNMP community is another environment variable named after the scrape id. Nothing here ever reads a secret.

Every value that reaches the text is re-checked or escaped here, even though settings validated it: component
labels and environment names come from slugs re-matched against ``_SLUG``; label values, addresses, paths and URLs
go through ``river_string`` (backslash and double quote escaped, control characters refused). The agent's display
name is never written into the config.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from stackhull.api.hosts import INGEST_LOGS_PATH, INGEST_METRICS_PATH
from stackhull.core import naming
from stackhull.core.settings import AGENT_SCRAPE_PATHS

TOKEN_ENV = "HULL_INGEST_TOKEN"  # the only name the push token is ever referred to by
DAEMON_TOKEN_ENV = "HULL_METRICS_TOKEN"  # a site agent: the daemon's ``/api/metrics`` scrape bearer
DAEMON_ADDRESS_ENV = "HULL_DAEMON_ADDRESS"  # a site agent: ``host:port`` of its daemon, when not given
DAEMON_PATH = "/api/metrics"
CRED_DIR = "/etc/alloy"  # ``secrets="file"``: where the bundled Alloy mounts its credential files
PUSH_CRED = "observe-push.cred"
DAEMON_CRED = "metrics-scrape.cred"
TEXTFILE_DIR = "/var/lib/stackhull-agent/textfile"  # a node agent: the vzdump script writes here, Alloy reads it
ENV_FILE = "/etc/alloy/hull.env"  # a node agent: the 0600 root environment file the systemd drop-in names
DEFAULT_INTERVAL_S = 60
HUB_LOGS_RECEIVER = "loki.write.hub.receiver"  # a site agent: what its log pipeline also forwards to
HEADER = "// Managed by StackHull: rendered by `hull observe agent config`. Edits are overwritten.\n"

_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
_LABEL = re.compile(r"[A-Za-z0-9._-]{1,63}")
_ADDRESS = re.compile(r"(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)(?::\d{1,5})?")
_PATH = re.compile(r"/[A-Za-z0-9._~/-]*")
_KIND_LABEL = {"node_exporter": "node", "pve-exporter": "pve"}  # the 1.x ``hull_target_kind`` values
_PROBE_MODULE = {"http": "http_2xx", "tcp": "tcp_connect", "icmp": "icmp"}
# one exporter per probe, so its series carry exactly that probe's labels; YAML flow style needs no quoting
_BLACKBOX_MODULES = ("{ modules: { http_2xx: { prober: http, timeout: 10s }, "
                     "tcp_connect: { prober: tcp, timeout: 10s }, icmp: { prober: icmp, timeout: 10s } } }")  # fmt: skip
_SNMP_MODULE = "if_mib"
FILES_DIR = Path(__file__).with_name("agent_files")

Secrets = Literal["env", "file"]


class NoIngestUrl(ValueError):
    """The hub has no URL an agent could push to: no ``ingest_url``, no ingest host and no edge domain."""


@dataclass(frozen=True, slots=True)
class AgentFile:
    """One file of an agent bundle: a relative name, its mode and its text (never a secret)."""

    name: str
    mode: int
    content: str


def river_string(value: Any) -> str:
    """Return ``value`` as a double-quoted Alloy string; a control character (or a non-string) is refused."""
    if not isinstance(value, str) or any(ord(ch) < 0x20 or 0x7F <= ord(ch) < 0xA0 for ch in value):
        raise ValueError("not a value an Alloy string can hold")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _slug(value: Any) -> str:
    if not isinstance(value, str) or _SLUG.fullmatch(value) is None:
        raise ValueError("not an id an Alloy component can be named after")
    return value


def _component(prefix: str, value: Any) -> str:
    """Return an Alloy component label: ``prefix_`` plus the slug with ``-`` as ``_`` (slugs hold no ``_``)."""
    return f"{prefix}_{_slug(value).replace('-', '_')}"


def env_name(scrape_id: Any, what: str) -> str:
    """Return the environment variable a scrape's credential is read from (``HULL_SCRAPE_<ID>_<WHAT>``)."""
    return f"HULL_SCRAPE_{_slug(scrape_id).replace('-', '_').upper()}_{what}"


def _label(value: Any) -> str:
    if not isinstance(value, str) or _LABEL.fullmatch(value) is None:
        raise ValueError("not a label value a config can hold")
    return value


def _address(value: Any) -> str:
    if not isinstance(value, str) or _ADDRESS.fullmatch(value) is None:
        raise ValueError("not an address a config can hold")
    return value


def _interval(value: Any) -> str:
    seconds = DEFAULT_INTERVAL_S if value is None else value
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 15 <= seconds <= 3600:
        raise ValueError("not a scrape interval")
    return f'"{seconds}s"'


def _host(address: str) -> str:
    """Return the host part of a validated ``host[:port]`` (``[v6]`` keeps its brackets off)."""
    if address.startswith("["):
        return address[1:address.index("]")]
    return address.rsplit(":", 1)[0] if ":" in address else address


def ingest_base(settings: Any, agent: Any, *, bridge: str | None = None) -> str:
    """Return the hub base URL ``agent`` pushes to: its ``ingest_url``, else the first ingest host, else the panel.

    ``bridge`` is the hub's own daemon (``host:port`` on the StackHull bridge): the hub's own Alloy pushes to itself
    there, over plain http on the host's bridge, never out through its public name and back.
    """
    if bridge is not None:
        return bridge_base(bridge)
    if getattr(agent, "ingest_url", None):
        base = str(agent.ingest_url)
    elif settings.observe.ingest_hosts:
        base = f"https://{settings.observe.ingest_hosts[0]}"
    elif settings.edge.domain:
        base = f"https://{settings.edge.panel_host}.{settings.edge.domain}"
    else:
        raise NoIngestUrl("this hub has no URL an agent can push to: set the agent's ingest_url, "
                          "observe.ingest_hosts or the edge domain")  # fmt: skip
    return _base(base)


def bridge_base(address: str) -> str:
    """Return the http base URL of the hub's own daemon on the bridge (``host:port``, checked)."""
    return f"http://{_address(address)}"


def _base(base: str, *, bridge: bool = False) -> str:
    if bridge and base.startswith("http://") and base == bridge_base(base.removeprefix("http://")):  # its exact form
        return base
    parts = urlsplit(base.rstrip("/"))
    if parts.scheme != "https" or not parts.hostname or parts.path or parts.query or parts.fragment \
            or parts.username is not None or parts.password is not None:
        raise ValueError("an ingest URL must be an https:// base URL")
    return f"https://{_address(parts.netloc)}"


class _Refs:
    """Secret references: ``sys.env(...)``, or ``local.file`` components (``secrets="file"``) emitted once each."""

    def __init__(self, mode: Secrets) -> None:
        if mode not in ("env", "file"):
            raise ValueError("secrets must be env or file")
        self.mode = mode
        self.files: list[str] = []

    def ref(self, env: str, cred: str) -> str:
        if self.mode == "env":
            return f"sys.env({river_string(env)})"
        label = cred.removesuffix(".cred").replace("-", "_").replace(".", "_")
        block = (f'local.file "{label}" {{\n  filename  = {river_string(f"{CRED_DIR}/{cred}")}\n'
                 f"  is_secret = true\n}}\n")  # fmt: skip
        if block not in self.files:
            self.files.append(block)
        return f"local.file.{label}.content"


def _targets(address: str, labels: dict[str, str]) -> str:
    pairs = [f'"__address__" = {river_string(address)}'] + [f"{river_string(k)} = {river_string(v)}"
                                                             for k, v in labels.items()]  # fmt: skip
    return "[{\n    " + ",\n    ".join(pairs) + ",\n  }]"


def _scrape_labels(scrape: Any) -> dict[str, str]:
    labels = {"host": _label(scrape.host or scrape.id)}
    if scrape.role:
        labels["role"] = _label(scrape.role)
    labels["hull_target"] = _slug(scrape.id)
    labels["hull_target_kind"] = _KIND_LABEL.get(scrape.kind, scrape.kind)
    if not scrape.alerts:
        labels["hull_alert"] = "off"
    return labels


def _relabel_block(name: str, source: str, labels: dict[str, str]) -> str:
    rules = "".join(f"\n  rule {{\n    target_label = {river_string(k)}\n    replacement  = {river_string(v)}\n  }}\n"
                    for k, v in labels.items())  # fmt: skip
    return f'discovery.relabel "{name}" {{\n  targets = {source}\n{rules}}}\n'


def _scrape(scrape: Any) -> str:
    """Return the components of one ``AgentScrape`` (an exporter for ``snmp``, a direct scrape otherwise)."""
    name = _component("scrape", scrape.id)
    address = _address(scrape.address)
    labels = _scrape_labels(scrape)
    every = _interval(scrape.interval_s)
    if scrape.kind == "snmp":
        auth = _component("hull", scrape.id)
        # a YAML single-quoted scalar's one special character is the quote itself, written twice: whatever the
        # environment holds stays inside the community value and can never add a key of its own
        community = f"string.replace(sys.env({river_string(env_name(scrape.id, 'COMMUNITY'))}), \"'\", \"''\")"
        module = _label(scrape.module or _SNMP_MODULE)
        # the community comes from the environment into a merged auth; the stock modules stay available
        yaml = f'"auths:\\n  {auth}:\\n    version: 2\\n    community: \'%s\'\\n"'
        return (f'prometheus.exporter.snmp "{name}" {{\n  config_merge_strategy = "merge"\n'
                f"  config                = string.format({yaml}, {community})\n\n"
                f"  target {river_string(scrape.id)} {{\n    address = {river_string(address)}\n"
                f"    module  = {river_string(module)}\n    auth    = {river_string(auth)}\n  }}\n}}\n\n"
                + _relabel_block(name, f"prometheus.exporter.snmp.{name}.targets", labels)
                + f'\nprometheus.scrape "{name}" {{\n  targets         = discovery.relabel.{name}.output\n'
                f"  scrape_interval = {every}\n  forward_to      = [prometheus.remote_write.hub.receiver]\n}}\n")  # fmt: skip
    path = scrape.metrics_path or AGENT_SCRAPE_PATHS.get(scrape.kind, "/metrics")
    if not isinstance(path, str) or _PATH.fullmatch(path) is None:
        raise ValueError("not a metrics path a config can hold")
    lines = [f"  targets         = {_targets(address, labels)}",
             f"  metrics_path    = {river_string(path)}",
             f"  scrape_interval = {every}"]  # fmt: skip
    if scrape.scheme == "https":
        lines.append('  scheme          = "https"')
    elif scrape.scheme != "http":
        raise ValueError("not a scrape scheme")
    if scrape.kind == "pve-exporter":
        # the exporter's own module ``default`` holds the PVE token; the scrape only names the host to ask
        lines.append(f'  params          = {{"module" = ["default"], "cluster" = ["1"], "node" = ["1"], '
                     f'"target" = [{river_string(_host(address))}]}}')  # fmt: skip
    lines.append("  forward_to      = [prometheus.remote_write.hub.receiver]")
    if scrape.scheme == "https" and not scrape.tls_verify:
        lines.append("\n  tls_config {\n    insecure_skip_verify = true\n  }")
    if scrape.auth == "bearer":
        lines.append(f'\n  authorization {{\n    type        = "Bearer"\n'
                     f"    credentials = sys.env({river_string(env_name(scrape.id, 'TOKEN'))})\n  }}")  # fmt: skip
    elif scrape.auth == "basic":
        lines.append(f"\n  basic_auth {{\n    username = {river_string(_label_user(scrape.auth_user))}\n"
                     f"    password = sys.env({river_string(env_name(scrape.id, 'PASSWORD'))})\n  }}")  # fmt: skip
    elif scrape.auth != "none":
        raise ValueError("not a scrape auth")
    return f'prometheus.scrape "{name}" {{\n' + "\n".join(lines) + "\n}\n"


def _label_user(value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", value) is None:
        raise ValueError("not a basic-auth user a config can hold")
    return value


def _probe(probe: Any) -> str:
    name = _component("probe", probe.id)
    module = _PROBE_MODULE.get(probe.module)
    if module is None:
        raise ValueError("not a probe module")
    labels = {"hull_target": _slug(probe.id), "hull_target_kind": "probe"}
    if not probe.alerts:
        labels["hull_alert"] = "off"
    return (f'prometheus.exporter.blackbox "{name}" {{\n  config = {river_string(_BLACKBOX_MODULES)}\n\n'
            f"  target {{\n    name    = {river_string(_slug(probe.id))}\n"
            f"    address = {river_string(probe.target)}\n    module  = {river_string(module)}\n  }}\n}}\n\n"
            + _relabel_block(name, f"prometheus.exporter.blackbox.{name}.targets", labels)
            + f'\nprometheus.scrape "{name}" {{\n  targets         = discovery.relabel.{name}.output\n'
            f"  scrape_interval = {_interval(probe.interval_s)}\n"
            f"  forward_to      = [prometheus.remote_write.hub.receiver]\n}}\n")  # fmt: skip


def _push(base: str, refs: _Refs, agent: Any, logs: bool = True) -> str:
    token = refs.ref(TOKEN_ENV, PUSH_CRED)
    auth = f'    authorization {{\n      type        = "Bearer"\n      credentials = {token}\n    }}\n'
    labels = f"{{\n    agent = {river_string(_slug(agent.id))},\n    site  = {river_string(_slug(agent.site))},\n  }}"
    # a hub outage: samples wait in the WAL (8 h at most) and retry with backoff, logs retry for about an hour;
    # 2000 samples per send stays far below the hub's per-push caps (observe.limits.ALLOY_BATCH)
    return (f'prometheus.remote_write "hub" {{\n  // informational only: the hub stamps agent and site from the token\n'
            f"  external_labels = {labels}\n\n  endpoint {{\n"
            f"    url = {river_string(base + INGEST_METRICS_PATH)}\n\n{auth}\n"
            "    queue_config {\n      capacity             = 10000\n      max_shards           = 4\n"
            "      max_samples_per_send = 2000\n      batch_send_deadline  = \"5s\"\n"
            "      min_backoff          = \"1s\"\n      max_backoff          = \"5m\"\n"
            "      retry_on_http_429    = true\n    }\n  }\n\n"
            "  wal {\n    truncate_frequency = \"2h\"\n    min_keepalive_time = \"5m\"\n"
            "    max_keepalive_time = \"8h\"\n  }\n}\n"
            + (f'\nloki.write "hub" {{\n  external_labels = {labels}\n\n  endpoint {{\n'
            f"    url = {river_string(base + INGEST_LOGS_PATH)}\n\n{auth}\n"
            "    batch_wait          = \"5s\"\n    batch_size          = \"1MiB\"\n"
            "    min_backoff_period  = \"1s\"\n    max_backoff_period  = \"5m\"\n"
            "    max_backoff_retries = 20\n    retry_on_http_429   = true\n  }\n}\n" if logs else ""))  # fmt: skip


def _node(agent: Any) -> str:
    labels = {"host": _slug(agent.id), "hull_target": _slug(agent.id), "hull_target_kind": "node"}
    return ('prometheus.exporter.unix "host" {\n  enable_collectors = ["zfs", "textfile"]\n\n'
            f"  textfile {{\n    directory = {river_string(TEXTFILE_DIR)}\n  }}\n}}\n\n"
            + _relabel_block("host", "prometheus.exporter.unix.host.targets", labels)
            + '\nprometheus.scrape "host" {\n  targets         = discovery.relabel.host.output\n'
            f"  scrape_interval = {_interval(None)}\n  forward_to      = [prometheus.remote_write.hub.receiver]\n}}\n\n"
            'loki.relabel "journal" {\n  forward_to = []\n\n'
            '  rule {\n    source_labels = ["__journal__systemd_unit"]\n    target_label  = "unit"\n  }\n\n'
            '  rule {\n    source_labels = ["__journal_priority_keyword"]\n    target_label  = "level"\n  }\n}\n\n'
            'loki.source.journal "journal" {\n  max_age       = "12h"\n'
            "  relabel_rules = loki.relabel.journal.rules\n"
            f'  labels        = {{job = "journal", host = {river_string(_slug(agent.id))}}}\n'
            f"  forward_to    = [{HUB_LOGS_RECEIVER}]\n}}\n")  # fmt: skip


def _site(agent: Any, refs: _Refs, daemon: str | None) -> str:
    target = river_string(_address(daemon)) if daemon is not None else f"sys.env({river_string(DAEMON_ADDRESS_ENV)})"
    token = refs.ref(DAEMON_TOKEN_ENV, DAEMON_CRED)
    return (f'prometheus.scrape "daemon" {{\n  targets         = [{{"__address__" = {target}, '
            f'"host" = {river_string(_slug(agent.id))}}}]\n'
            f"  job_name        = {river_string(naming.AGENT_DAEMON_JOB)}\n"
            f"  metrics_path    = {river_string(DAEMON_PATH)}\n  scrape_interval = {_interval(None)}\n"
            "  forward_to      = [prometheus.remote_write.hub.receiver]\n\n"
            f'  authorization {{\n    type        = "Bearer"\n    credentials = {token}\n  }}\n}}\n')  # fmt: skip


def render(agent: Any, base_url: str, *, secrets: Secrets = "env", daemon: str | None = None) -> str:
    """Return the Alloy config text of ``agent`` (an ``ObserveAgent``) pushing to the hub at ``base_url``.

    ``secrets="file"`` reads the push token (and a site's daemon bearer) from credential files in ``CRED_DIR``
    instead of the environment. ``daemon`` is a site agent's ``host:port`` of its own daemon; unset, the config
    reads it from ``HULL_DAEMON_ADDRESS``. Disabled scrapes and probes are left out.
    """
    return HEADER + section(agent, base_url, secrets=secrets, daemon=daemon)


def section(agent: Any, base_url: str, *, secrets: Secrets = "env", daemon: str | None = None, logs: bool = True,
            bridge: bool = False) -> str:  # fmt: skip
    """Return ``render``'s text without its header: what the bundled Alloy of a site appends to its own config.

    ``logs=False`` (a site agent only) leaves out the hub's ``loki.write``. ``bridge`` accepts the ``http://`` base
    ``bridge_base`` returns (the hub's own Alloy pushing to itself); any other base must be https.
    """
    if agent.kind not in ("node", "site"):
        raise ValueError("not an agent kind")
    if not logs and agent.kind != "site":
        raise ValueError("a node agent always pushes its journal")
    base = _base(base_url, bridge=bridge)
    refs = _Refs(secrets)
    body = [_node(agent) if agent.kind == "node" else _site(agent, refs, daemon)]
    body += [_scrape(s) for s in agent.scrape if s.enabled]
    body += [_probe(p) for p in agent.probes if p.enabled]
    push = _push(base, refs, agent, logs)
    intro = f"// agent {_slug(agent.id)} ({agent.kind}) of site {_slug(agent.site)}\n"
    return intro + "".join("\n" + block for block in (*refs.files, *body, push))


def _template(name: str) -> str:
    return (FILES_DIR / name).read_text(encoding="utf-8")


def bundle(agent: Any, base_url: str) -> list[AgentFile]:
    """Return the files ``hull observe agent bundle`` writes for ``agent``: config, env template, units, README."""
    config = render(agent, base_url)
    agent_id = _slug(agent.id)
    env = _template("hull.env.tmpl")
    extra = []
    for s in agent.scrape:
        if s.enabled and s.auth == "bearer":
            extra.append(f"{env_name(s.id, 'TOKEN')}=")
        elif s.enabled and s.auth == "basic":
            extra.append(f"{env_name(s.id, 'PASSWORD')}=")
        elif s.enabled and s.kind == "snmp":
            extra.append(f"{env_name(s.id, 'COMMUNITY')}=")
    if agent.kind == "site":
        extra += [f"{DAEMON_ADDRESS_ENV}=", f"{DAEMON_TOKEN_ENV}="]
    env += "".join(f"{line}\n" for line in extra)
    readme = (_template("README.md.tmpl").replace("@AGENT@", agent_id).replace("@KIND@", agent.kind)
              .replace("@INGEST@", _base(base_url)).replace("@ENV_FILE@", ENV_FILE)
              .replace("@TEXTFILE_DIR@", TEXTFILE_DIR))  # fmt: skip
    files = [AgentFile("config.alloy", 0o644, config), AgentFile("hull.env", 0o600, env)]
    if agent.kind == "node":
        icmp = any(p.enabled and p.module == "icmp" for p in agent.probes)
        dropin = _template("alloy-hull.conf.tmpl").replace("@ENV_FILE@", ENV_FILE)
        if icmp:  # a blackbox icmp probe opens a raw socket
            dropin += "AmbientCapabilities=CAP_NET_RAW\n"
        files += [AgentFile("alloy.service.d/hull.conf", 0o644, dropin),
                  AgentFile("hull-backup-metrics", 0o755,
                            _template("hull-backup-metrics.py").replace("@TEXTFILE_DIR@", TEXTFILE_DIR)),
                  AgentFile("hull-backup-metrics.service", 0o644, _template("hull-backup-metrics.service")),
                  AgentFile("hull-backup-metrics.timer", 0o644, _template("hull-backup-metrics.timer"))]  # fmt: skip
    files.append(AgentFile("README.md", 0o644, readme))
    return files
