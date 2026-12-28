"""The naming module: every derived name comes from one tag, and app ids survive the project prefix."""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

import pytest

from stackhull.apps import manifest
from stackhull.core import naming

# Today's exact values. A name in the first table is built from TAG; one in FIXED is not.
DERIVED = {
    "CLI": "hull",
    "ENV_PREFIX": "HULL_",
    "CONFIG_FILE": "hull.toml",
    "DB_FILE": "hull.db",
    "ROOT_MARKER": ".hull-root",
    "PREFIX": "hull-",
    "VPN_PROJECT": "hull-vpn",
    "VPN_CONTAINER": "hull-vpn-gluetun",
    "DOCKERAPI_MOUNT": "/run/hull-dockerapi",
    "COOKIE_PREFIX": "hull_",
    "COOKIE_ADMIN": "hull_admin",
    "COOKIE_CSRF": "hull_csrf",
    "COOKIE_SSO": "hull_sso",
    "COOKIE_CHALLENGE": "hull_challenge",
    "METRIC_PREFIX": "hull_",
    "METRIC_APP_LABEL": "hull_app",
    "SCRAPE_JOB": "hull-daemon",
    "SCRAPE_USER": "hull",
    "EDGE_SSO": "hull-sso",
    "EDGE_STRIP": "hull-strip",
    "EDGE_HTTPS_REDIRECT": "hull-https-redirect",
    "EDGE_HSTS": "hull-hsts",
    "EDGE_PANEL": "hull-panel",
    "EDGE_REDIRECT": "hull-redirect",
    "EDGE_ACME": "hull-acme",
    "EDGE_TRAEFIK_DASHBOARD": "hull-traefik-dashboard",
    "EDGE_MANAGER": "hull-manager",
    "EDGE_PING_ALLOW": "hull-ping-allow",
    "SIGNIN_PRODUCT": "hull",
    "DNS_OWNER": "hull",
    "NTFY_USER": "hull-bot",
    "NTFY_TOPIC_ACL": "hull-*",
    "NTFY_ALERTS": "hull-alerts",
    "NTFY_GRAFANA": "hull-grafana",
    "GRAFANA_DIR": "dashboards/hull",
    "GRAFANA_PROVIDER_FILE": "hull.yml",
    "GRAFANA_DASHBOARD_UID": "hull-overview",
    "ALLOY_COMPONENT": "hull",
    "CROSSSEED_BEGIN": "/* BEGIN HULL MANAGED */",
    "CROSSSEED_END": "/* END HULL MANAGED */",
    "CROSSSEED_VAR": "hull",
    "PLEX_VPN_PREFS": "hull-vpn-prefs.json",
    "PLEX_VPN_FAILED": "hull-vpn-prefs.failed",
    "PLEX_LIBRARY_PREFS": "hull-library-prefs.json",
    "QUI_LOCAL_ACCESS": "hull-local-access.on",
    "PLEX_LIBRARY_FAILED": "hull-library-prefs.failed",
    "CLYDE_CHECKS_SAVED": "hull-plex-checks.json",
    "ADGUARD_TLS_FAILED": "hull-tls.failed",
    "TAUTULLI_PROXY_ON": "hull-http-proxy.on",
    "STALWART_CERT_ID": "hull",
    "CERT_PROBE_PREFIX": "hull-probe-",
    "VERIFY_LABEL": "hull-verify",
}
# The pre-rename spellings the dual-read paths still accept. Built from OLD_TAG, never literals.
LEGACY = {
    "OLD_TAG": "cs",
    "OLD_ENV_PREFIX": "CS_",
    "OLD_CONFIG_FILE": "cs.toml",
    "OLD_DB_FILE": "cs.db",
    "OLD_ROOT_MARKER": ".cs-root",
    "OLD_BACKUP_MAGIC": b"CSBK1\n",
    "OLD_CROSSSEED_BEGIN": "/* BEGIN CS MANAGED */",
    "OLD_CROSSSEED_END": "/* END CS MANAGED */",
}
FIXED = {
    "PACKAGE": "stackhull",
    "LONG_CLI": "stackhull",
    "INTERNAL_EXEC": "stackhull",
    "INSTALL_TARGET": "/opt/stackhull/current/bin/stackhull",
    "LABEL_PREFIX": "io.stackhull.",
    "PANEL_HOST_DEFAULT": "stackhull",
    "DOCKERAPI_KEY": "dockerapi",
    "AGENT_DAEMON_JOB": "prometheus.scrape.daemon",
}
SOURCE = Path(naming.__file__)


def _assigned_names() -> set[str]:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    return {t.id for node in tree.body if isinstance(node, ast.Assign) for t in node.targets if isinstance(t, ast.Name)}


def test_names_are_built_from_one_tag():
    assert naming.TAG == "hull"
    for name, value in {**DERIVED, **LEGACY, **FIXED}.items():
        assert getattr(naming, name) == value, name
    assert naming.BACKUP_MAGIC == b"HULLBK1\n"
    assert naming.DB_SIDE == ("-wal", "-shm", "-journal")
    assert naming.PROJECT_ID_MAX == 32
    tag, upper = naming.TAG, naming.TAG.upper()
    for name in DERIVED:
        assert tag in getattr(naming, name) or upper in getattr(naming, name), name
    for name in LEGACY:
        value = getattr(naming, name)
        text = value.decode().lower() if isinstance(value, bytes) else value
        assert (naming.OLD_TAG in text or naming.OLD_ENV_PREFIX in text
                or naming.OLD_TAG.upper() in text), name
    assert naming.BACKUP_MAGIC.startswith(upper.encode())
    assert naming.OLD_BACKUP_MAGIC.startswith(naming.OLD_TAG.upper().encode())
    # Every derived value is written in terms of TAG (or of another derived name), never as a literal.
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    literals = {
        t.id for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for t in node.targets if isinstance(t, ast.Name)
    }
    assert literals & set(DERIVED) == set()
    assert literals & set(LEGACY) == {"OLD_TAG"}
    assert literals >= {"TAG", "OLD_TAG", "PACKAGE", "LABEL_PREFIX"}  # INTERNAL_EXEC and PANEL_HOST_DEFAULT are PACKAGE
    # Every module constant is pinned either as derived, as legacy or as fixed; TAG, the id cap, the pattern,
    # the archive magics and DB_SIDE are asserted on their own.
    assert _assigned_names() == (set(DERIVED) | set(LEGACY) | set(FIXED)
                                 | {"TAG", "PROJECT_ID_MAX", "PROJECT_RE", "BACKUP_MAGIC", "DB_SIDE"})
    # The builders follow the same tag.
    assert naming.env("STATE_DIR") == "HULL_STATE_DIR"
    assert naming.old_env("STATE_DIR") == "CS_STATE_DIR"
    assert naming.cmd("doctor", "--fix", "install.cli_link") == "hull doctor --fix install.cli_link"
    assert naming.cmd() == "hull"
    assert naming.metric("jobs") == "hull_jobs"
    assert naming.edge("sso") == naming.EDGE_SSO
    assert naming.file_ref(naming.EDGE_SSO) == "hull-sso@file"
    assert naming.stack_network("media") == "hull-media"
    assert naming.link_network("observe") == "hull-observe"
    assert naming.vpn_network("qbittorrent") == "hull-qbittorrent-vpn"
    assert naming.dockerapi_volume("homepage") == "hull-homepage-dockerapi"
    assert naming.grafana_uid("prometheus") == "hull-prometheus"
    assert naming.selfupdate_unit(1700000000) == "hull-selfupdate-1700000000"
    assert naming.selfrollback_unit("1700000001") == "hull-selfrollback-1700000001"


@pytest.mark.parametrize("app", ["a", "sonarr", "cross-seed", "a1-b2-c3"])
def test_app_id_round_trips_through_the_project_name(app):
    name = naming.project(app)
    assert name == f"hull-{app}"
    assert naming.PROJECT_RE.fullmatch(name)
    assert naming.app_of(name) == app
    assert naming.container(app) == name
    assert naming.container(app, "main") == name
    assert naming.container(app, "gluetun") == f"hull-{app}-gluetun"


@pytest.mark.parametrize("name", ["hull-A", "hull-a-", "hull-1a", "xhull-a", "hull--a", "hull-a--b",
                                  "hull-a_b", "hull-a.b", "hull-"])
def test_the_project_pattern_rejects_names_no_app_id_can_produce(name):
    assert not naming.PROJECT_RE.fullmatch(name)


def test_every_command_name_is_an_installed_entry_point():
    scripts = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    for name in (naming.CLI, naming.LONG_CLI, naming.INTERNAL_EXEC):
        assert scripts.get(name) == "stackhull.cli:main", name


@pytest.mark.parametrize("name", ["", "hull", "hull-", "sonarr", "cs-sonarr", "traefik"])
def test_a_name_without_an_app_id_has_no_app(name):
    assert naming.app_of(name) is None


def test_long_app_ids_fit_independently_of_the_prefix():
    longest = "a" * naming.PROJECT_ID_MAX
    assert manifest._app_id(longest) == longest  # the manifest cap and ours agree
    with pytest.raises(ValueError, match="invalid app id"):
        manifest._app_id(longest + "a")
    name = naming.project(longest)
    assert len(name) == len(naming.PREFIX) + naming.PROJECT_ID_MAX
    assert naming.PROJECT_RE.fullmatch(name)
    assert naming.app_of(name) == longest


def test_names_module_imports_nothing_of_ours():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imported.add((node.module or "").split(".")[0])
    assert imported, "the module imports at least re"
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}
    # Nothing runs at import beyond assignments and definitions (no I/O, no calls into other modules).
    for node in tree.body:
        assert isinstance(node, (ast.Expr, ast.Import, ast.ImportFrom, ast.Assign, ast.FunctionDef)), ast.dump(node)[:80]
        if isinstance(node, ast.Expr):
            assert isinstance(node.value, ast.Constant)  # the module docstring
