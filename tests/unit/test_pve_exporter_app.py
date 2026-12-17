"""The pve-exporter bundled app: manifest, the placeholder pve.yml, networks, nothing published, no credential in it."""

from __future__ import annotations

import re

import pytest
import yaml
from _render_helpers import ctx

import stackhull.links.observe as obs
from stackhull.apps.manifest import AppManifest
from stackhull.apps.registry import LINK_NETWORK_ALLOWED, Registry
from stackhull.apps.stacks import STACKS
from stackhull.core.settings import ObserveTarget
from stackhull.render.compose import render_app
from stackhull.render.files import load_templates, render_files

PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}
TOKEN = "hull_TEST_pve_token_value"


@pytest.fixture(scope="module")
def manifest() -> AppManifest:
    return Registry.load().get("pve-exporter")


@pytest.fixture(scope="module")
def placeholder() -> str:
    templates = load_templates("pve-exporter")
    assert sorted(templates) == ["pve.yml"]
    out = render_files(templates, {"app": {"id": "pve-exporter"}}, lambda n: pytest.fail("no secret"))
    return out["pve.yml"].decode("utf-8")


def targets(*rows):
    return [ObserveTarget.model_validate({**PVE, **row}) for row in rows]


def test_the_manifest_is_in_the_registry_and_in_the_observe_stack_but_not_its_core(manifest):
    main = manifest.containers.main
    assert (manifest.id, manifest.group) == ("pve-exporter", "observe")
    assert (main.image, main.tag, main.runs_as, main.web_port) == (
        "docker.io/prompve/prometheus-pve-exporter", "3.12.0", "uid", 9221)
    assert "pve-exporter" not in STACKS["observe"].core  # installed on its own, like Uptime Kuma


def test_the_tag_fits_its_update_series_and_the_notes_link_adds_the_v(manifest):
    update = manifest.containers.main.update
    assert update.scheme == "semver" and update.ceiling == "3.12"
    assert re.fullmatch(update.series, "3.12.0") and re.fullmatch(update.series, "3.13.1")
    assert not re.fullmatch(update.series, "v3.12.0") and not re.fullmatch(update.series, "4.0.0")
    assert update.release_notes.replace("{version}", "3.12.0") == (
        "https://github.com/prometheus-pve/prometheus-pve-exporter/releases/tag/v3.12.0")
    assert update.notes.repo == "prometheus-pve/prometheus-pve-exporter"
    assert manifest.auto_update.default


def test_it_is_on_hull_observe_only_and_may_join_it(manifest):
    main = manifest.containers.main
    assert main.link_networks == ("observe",) and main.on_default_network is False
    assert "pve-exporter" in LINK_NETWORK_ALLOWED


def test_it_is_internal_only_with_no_login_of_its_own(manifest):
    assert (manifest.exposure.default, manifest.exposure.allowed) == ("internal", ("internal",))
    assert not manifest.own_login and manifest.login_check is None


def test_health_is_the_index_page_that_needs_no_module(manifest):
    probe = manifest.health.probe()
    assert (probe.port, probe.path, probe.expect) == (9221, "/", (200,))


def test_it_provides_its_own_metrics_and_has_no_secret_setting_or_env(manifest):
    (provide,) = manifest.provides
    assert (provide.capability, provide.port, provide.path, provide.auth) == ("metrics", 9221, "/metrics", None)
    assert not manifest.consumes and not manifest.secrets and not manifest.settings
    assert not manifest.containers.main.env and not manifest.sidecars


def test_the_config_file_is_the_only_argument_and_the_files_mount_is_the_only_one(manifest):
    main = manifest.containers.main
    assert main.command == ("--config.file=/etc/prometheus/pve.yml",)
    assert [m.model_dump() for m in main.mounts] == [{"kind": "files", "subpath": None, "target": "/etc/prometheus"}]
    assert main.docker_api is None and not main.docker_socket and not main.cap_add


def test_the_compose_publishes_nothing_and_mounts_the_files_read_only(manifest):
    rendered = render_app(manifest, ctx(digests={"main": "sha256:" + "a" * 64}), load_templates("pve-exporter"))
    text = rendered.compose_yaml.decode("utf-8")
    doc = yaml.safe_load(text)
    service = doc["services"]["pve-exporter"]
    assert "ports" not in service and "docker.sock" not in text and "privileged" not in service
    assert set(service["networks"]) == {"hull-observe"} and set(doc["networks"]) == {"hull-observe"}
    assert service["command"] == ["--config.file=/etc/prometheus/pve.yml"]
    (mount,) = [v for v in service["volumes"] if v["target"] == "/etc/prometheus"]
    assert mount["read_only"] is True and mount["source"].endswith("/stacks/pve-exporter/files")
    assert not any("secret" in key.lower() or "token" in key.lower() for key in service.get("environment", {}))


def test_the_placeholder_is_a_module_the_exporter_accepts_and_holds_no_credential(placeholder):
    """The exporter (config_from_yaml) refuses a file with no module and a module with no key."""
    data = yaml.safe_load(placeholder)
    assert isinstance(data, dict) and len(data) == 1
    ((_, module),) = data.items()
    assert isinstance(module, dict) and module  # a non-empty mapping is all it asks of a module
    assert set(module) == {"verify_ssl"} and not re.search(r"token|password|secret", placeholder, re.I)


def test_no_target_id_can_be_the_placeholders_name(placeholder):
    (name,) = yaml.safe_load(placeholder)
    assert name.startswith("_")  # a target id is a slug that starts with a letter or digit
    with pytest.raises(ValueError):
        ObserveTarget.model_validate({**PVE, "id": name})


def test_a_module_for_every_usable_target_reads_back_and_the_placeholder_is_not_one(placeholder):
    one = targets({})
    text = obs.pve_modules(one, {"pve-a": TOKEN})
    assert obs.pve_modules_ok(text, ["pve-a"])
    assert yaml.safe_load(text)["pve-a"] == {
        "user": "monitor@pve", "token_name": "hull", "token_value": TOKEN, "verify_ssl": True}
    assert not obs.pve_modules_ok(placeholder, ["pve-a"])  # the sync never takes the placeholder for a target's file


@pytest.mark.parametrize(
    "text",
    [
        "",  # empty file
        "{}\n",  # the exporter's "No modules specified"
        "- pve-a\n",  # not a mapping
        "pve-a: {}\n",  # a module with nothing in it
        "pve-a:\n  user: monitor@pve\n  token_name: hull\n  token_value: x\n",  # verify_ssl missing
        "pve-a:\n  user: monitor@pve\n  token_name: hull\n  token_value: x\n  verify_ssl: yes please\n",
        "pve-a:\n  user: monitor@pve\n  token_name: hull\n  token_value: has a space\n  verify_ssl: true\n",
        "pve-a:\n  user: monitor@pve\n  token_name: hull\n  token_value: x\n  verify_ssl: true\n  extra: 1\n",
        "pve-b:\n  user: monitor@pve\n  token_name: hull\n  token_value: x\n  verify_ssl: true\n",  # another id
        "pve-a: [unclosed\n",
    ],
)
def test_a_pve_file_that_would_stop_the_exporter_is_not_accepted(text):
    assert not obs.pve_modules_ok(text, ["pve-a"])


def test_the_builder_quotes_what_yaml_would_read_as_another_type():
    rows = targets({"id": "yes"}, {"id": "1234", "address": "192.168.1.21"})
    tokens = {"yes": "12345", "1234": "true"}
    text = obs.pve_modules(rows, tokens)
    data = yaml.safe_load(text)
    assert set(data) == {"yes", "1234"} and data["yes"]["token_value"] == "12345" and data["1234"]["token_value"] == "true"
    assert obs.pve_modules_ok(text, tokens)


def test_a_target_without_a_token_gets_no_module_and_never_another_targets():
    text = obs.pve_modules(targets({}, {"id": "pve-b", "address": "192.168.1.21"}), {"pve-a": TOKEN})
    assert list(yaml.safe_load(text)) == ["pve-a"]
