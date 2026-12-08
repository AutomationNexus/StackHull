import pytest
from _render_helpers import FIXTURES, ctx, manifest, manifest_text, templates

from stackhull.apps.manifest import parse_manifest
from stackhull.render.compose import render_app, secret_function
from stackhull.render.files import (
    RenderError,
    load_templates,
    render_env_value,
    render_files,
    template_context,
)


def tctx():
    m = manifest()
    return template_context(m, ctx().settings, {"greeting": "hi"})


def test_undefined_variable_names_template():
    with pytest.raises(RenderError, match=r"goldenfix.*'x\.conf'.*line 2"):
        render_files({"x.conf": "a\n{{ nope }}\n"}, tctx(), lambda n: "v")


def test_trailing_newline_kept():
    assert render_files({"a": "x\n"}, tctx(), str)["a"] == b"x\n"
    assert render_files({"a": "x"}, tctx(), str)["a"] == b"x"


def test_loader_strips_j2_and_copies_others():
    t = load_templates("goldenfix", root=FIXTURES)
    assert set(t) == {"entrypoint.sh", "conf/app.conf", "conf/static.conf"}
    assert t["conf/static.conf"] == "static = true\n"
    assert load_templates("heimdall") == {}


def test_secret_placeholder_in_render_app_and_value_in_resolver():
    m = manifest()
    r = render_app(m, ctx(), templates())
    assert r.files["entrypoint.sh"].count('secret("token")') == 1
    out = render_files(
        r.files, r.file_context, secret_function(m, lambda n: f"REAL-{n}")
    )
    assert b"REAL-token" in out["entrypoint.sh"]
    assert b"<secret:" not in out["entrypoint.sh"]


def test_secret_of_another_name_raises():
    m = manifest()
    fn = secret_function(m, lambda n: "v")
    with pytest.raises(RenderError):
        render_files({"a": '{{ secret("other.key") }}'}, tctx(), fn)


def test_env_values_have_no_secret():
    with pytest.raises(RenderError):
        render_env_value('{{ secret("token") }}', tctx())
    assert render_env_value("hi {{ app.name }}", tctx()) == "hi GoldenFix"


def test_sandbox_escape_raises():
    with pytest.raises(RenderError):
        render_files({"a": "{{ ''.__class__.__mro__ }}"}, tctx(), str)


def test_fqdn_and_url_empty_without_domain():
    m = parse_manifest(manifest_text())
    s = ctx().settings.model_copy(update={"edge": ctx().settings.edge.model_copy(update={"domain": None})})
    c = template_context(m, s, {})
    assert c["app"]["fqdn"] == "" and c["app"]["url"] == ""


def test_group_fqdn_follows_the_group_name_and_is_empty_without_one():
    s = ctx().settings
    m = parse_manifest(manifest_text())
    assert template_context(m, s, {})["app"]["group_fqdn"] == ""  # in no group
    grouped = m.model_copy(update={"switch": parse_manifest(
        manifest_text() + "\nswitch: { group: remote-desktop, exclusive: true }\n").switch})
    assert template_context(grouped, s, {})["app"]["group_fqdn"] == f"desk.{s.edge.domain}"
    loose = m.model_copy(update={"switch": parse_manifest(
        manifest_text() + "\nswitch: { group: cf-solver, exclusive: false }\n").switch})
    assert template_context(loose, s, {})["app"]["group_fqdn"] == ""  # the group has no name
    no_domain = s.model_copy(update={"edge": s.edge.model_copy(update={"domain": None})})
    assert template_context(grouped, no_domain, {})["app"]["group_fqdn"] == ""
