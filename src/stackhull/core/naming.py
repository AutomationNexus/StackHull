"""Every on-host, wire and command name built from the short command tag.

Stdlib only and free of I/O, so any module can import it. A name here is derived from ``TAG`` unless it
is marked fixed; the fixed ones do not follow the tag.
"""

from __future__ import annotations

import re

TAG = "hull"
OLD_TAG = "cs"  # the tag every release before the rename used; stored names must stay readable
PACKAGE = "stackhull"  # fixed: the Python package, the unit, the dirs and the label namespace

# ---------------------------------------------------------------- commands

CLI = TAG
LONG_CLI = PACKAGE
# Fixed: the entry point the manager starts inside a venv (the unit, the finisher, the selftest, the PATH
# links). A rollback runs it from the previous version's venv, so it must be one every published version ships.
INTERNAL_EXEC = PACKAGE
INSTALL_TARGET = f"/opt/{PACKAGE}/current/bin/{INTERNAL_EXEC}"


def cmd(*words: object) -> str:
    """Return the command line a person types, e.g. ``cmd("doctor", "--fix", x)`` -> ``"hull doctor --fix x"``."""
    return " ".join((CLI, *(str(w) for w in words)))


# ---------------------------------------------------------------- environment and files

ENV_PREFIX = f"{TAG.upper()}_"
OLD_ENV_PREFIX = f"{OLD_TAG.upper()}_"


def env(name: str) -> str:
    """Return the environment variable ``name`` under our prefix, e.g. ``env("STATE_DIR")`` -> ``"HULL_STATE_DIR"``."""
    return ENV_PREFIX + name


def old_env(name: str) -> str:
    """Return the pre-rename spelling of ``name``, e.g. ``old_env("STATE_DIR")`` -> ``"CS_STATE_DIR"``."""
    return OLD_ENV_PREFIX + name


# Stored on hosts and in backup archives. Changing TAG must keep every old name readable. Before the tag
# moves: read the old config file and database first (rename or a read fallback), match backup archives by
# the magic's shape rather than its exact bytes, accept the old root marker in adopt's target checks, and
# resolve the database copy a self-update keeps beside the old file. Panel session cookies and any CS_*
# variables hosts set are expected to reset with the tag; say so in the release notes. The state directory
# is the exception: ``CS_STATE_DIR`` still resolves (H1.2), and so does an operator's custom ``state_dir``
# in the old config file (H1.3).
CONFIG_FILE = f"{TAG}.toml"
OLD_CONFIG_FILE = f"{OLD_TAG}.toml"
DB_FILE = f"{TAG}.db"
OLD_DB_FILE = f"{OLD_TAG}.db"
DB_SIDE = ("-wal", "-shm", "-journal")
ROOT_MARKER = f".{TAG}-root"
OLD_ROOT_MARKER = f".{OLD_TAG}-root"
BACKUP_MAGIC = f"{TAG.upper()}BK1\n".encode()
OLD_BACKUP_MAGIC = f"{OLD_TAG.upper()}BK1\n".encode()

# ---------------------------------------------------------------- Docker objects

PREFIX = f"{TAG}-"
PROJECT_ID_MAX = 32  # the app id cap; the project name is ``PREFIX`` plus up to this many characters
PROJECT_RE = re.compile(rf"^{re.escape(PREFIX)}[a-z][a-z0-9]*(-[a-z0-9]+)*$")
LABEL_PREFIX = "io.stackhull."  # fixed


def project(app: str) -> str:
    """Return the Compose project name of app ``app``."""
    return PREFIX + app


def container(app: str, key: str = "main") -> str:
    """Return the container name of ``key`` in app ``app``: the project name for ``main``, else ``<project>-<key>``."""
    return project(app) if key == "main" else f"{PREFIX}{app}-{key}"


def app_of(name: str) -> str | None:
    """Return the app id of a project name, or ``None`` when ``name`` is not a valid project name for us."""
    if PROJECT_RE.fullmatch(name) is None:
        return None
    return name[len(PREFIX):]


def stack_network(stack: str) -> str:
    """Return the Docker network name of app stack ``stack``."""
    return PREFIX + stack


def link_network(name: str) -> str:
    """Return the Docker network name of link network ``name``."""
    return PREFIX + name


def vpn_network(app: str) -> str:
    """Return the name of app ``app``'s internal VPN sidecar network."""
    return f"{PREFIX}{app}-vpn"


DOCKERAPI_KEY = "dockerapi"  # the socket-proxy suffix: service ``<app>-dockerapi``


def dockerapi_volume(app: str) -> str:
    """Return the name of app ``app``'s socket-proxy volume (and container)."""
    return f"{PREFIX}{app}-{DOCKERAPI_KEY}"


VPN_PROJECT = project("vpn")
VPN_CONTAINER = container("vpn", "gluetun")
DOCKERAPI_MOUNT = f"/run/{PREFIX}{DOCKERAPI_KEY}"

# ---------------------------------------------------------------- web: cookies, metrics, edge

COOKIE_PREFIX = f"{TAG}_"
COOKIE_ADMIN = f"{COOKIE_PREFIX}admin"
COOKIE_CSRF = f"{COOKIE_PREFIX}csrf"
COOKIE_SSO = f"{COOKIE_PREFIX}sso"
COOKIE_CHALLENGE = f"{COOKIE_PREFIX}challenge"

METRIC_PREFIX = f"{TAG}_"


def metric(name: str) -> str:
    """Return the Prometheus name ``name`` under our prefix, e.g. ``metric("jobs")`` -> ``"hull_jobs"``."""
    return METRIC_PREFIX + name


METRIC_APP_LABEL = metric("app")
SCRAPE_JOB = f"{PREFIX}daemon"
# a site agent's Alloy scrape of its own daemon (``observe.agent_config`` pins its ``job_name`` to this, Alloy's
# default for the component): the one pushed job the hub's own agent may carry the hub's receipt series in
AGENT_DAEMON_JOB = "prometheus.scrape.daemon"
SCRAPE_USER = TAG


def edge(name: str) -> str:
    """Return the name of an edge (Traefik) router, middleware or service of ours."""
    return PREFIX + name


def file_ref(name: str) -> str:
    """Return the reference to a Traefik object defined by the file provider."""
    return f"{name}@file"


EDGE_SSO = edge("sso")
EDGE_STRIP = edge("strip")
EDGE_HTTPS_REDIRECT = edge("https-redirect")
EDGE_HSTS = edge("hsts")
EDGE_PANEL = edge("panel")
EDGE_REDIRECT = edge("redirect")
EDGE_ACME = edge("acme")
EDGE_TRAEFIK_DASHBOARD = edge("traefik-dashboard")
EDGE_MANAGER = edge("manager")
EDGE_PING_ALLOW = edge("ping-allow")

PANEL_HOST_DEFAULT = PACKAGE  # the panel host label a fresh install uses; a stored pre-rename default is migrated
SIGNIN_PRODUCT = TAG  # the API value for "behind our sign-in"
DNS_OWNER = TAG

# ---------------------------------------------------------------- names inside apps

NTFY_USER = f"{PREFIX}bot"
NTFY_TOPIC_ACL = f"{PREFIX}*"
NTFY_ALERTS = f"{PREFIX}alerts"
NTFY_GRAFANA = f"{PREFIX}grafana"

GRAFANA_DIR = f"dashboards/{TAG}"
GRAFANA_PROVIDER_FILE = f"{TAG}.yml"
GRAFANA_DASHBOARD_UID = f"{PREFIX}overview"


def grafana_uid(provider: str) -> str:
    """Return the uid of the provisioned datasource or contact point of ``provider``."""
    return PREFIX + provider


ALLOY_COMPONENT = TAG
CROSSSEED_BEGIN = f"/* BEGIN {TAG.upper()} MANAGED */"
CROSSSEED_END = f"/* END {TAG.upper()} MANAGED */"
OLD_CROSSSEED_BEGIN = f"/* BEGIN {OLD_TAG.upper()} MANAGED */"
OLD_CROSSSEED_END = f"/* END {OLD_TAG.upper()} MANAGED */"
CROSSSEED_VAR = TAG
PLEX_VPN_PREFS = f"{PREFIX}vpn-prefs.json"
PLEX_VPN_FAILED = f"{PREFIX}vpn-prefs.failed"
PLEX_LIBRARY_PREFS = f"{PREFIX}library-prefs.json"
PLEX_LIBRARY_FAILED = f"{PREFIX}library-prefs.failed"
CLYDE_CHECKS_SAVED = f"{PREFIX}plex-checks.json"
ADGUARD_TLS_FAILED = f"{PREFIX}tls.failed"
TAUTULLI_PROXY_ON = f"{PREFIX}http-proxy.on"
QUI_LOCAL_ACCESS = f"{PREFIX}local-access.on"
STALWART_CERT_ID = TAG

# ---------------------------------------------------------------- certificates and self-update

CERT_PROBE_PREFIX = f"{PREFIX}probe-"
VERIFY_LABEL = f"{PREFIX}verify"


def selfupdate_unit(ts: object) -> str:
    """Return the transient unit name of the self-update finisher started at ``ts``."""
    return f"{PREFIX}selfupdate-{ts}"


def selfrollback_unit(ts: object) -> str:
    """Return the transient unit name of the self-rollback finisher started at ``ts``."""
    return f"{PREFIX}selfrollback-{ts}"
