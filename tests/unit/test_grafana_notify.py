"""Grafana's notifications from the notification settings: contact points, the policy tree and the SMTP ini."""

from __future__ import annotations

import pytest
import yaml

import stackhull.links.observe as obs

PASSWORD = "s3cret-Smtp-Pass!"  # nosec - a test value
TOKEN = "tk_testtokenvalue0123456789"  # nosec - a test value


def ntfy() -> obs.Ntfy:
    return obs.Ntfy("https://ntfy.example.com", "hull-alerts", TOKEN)


def smtp(**over) -> obs.Smtp:
    kw = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "alerts@example.com",
          "sender": "alerts@example.com", "to": "ops@example.com, oncall@example.com", "password": PASSWORD}
    kw.update(over)
    return obs.Smtp(**kw)


COMBOS = {"none": (None, None), "ntfy": (ntfy(), None), "email": (None, smtp()), "both": (ntfy(), smtp())}


def _policy(text: str) -> dict:
    assert text.startswith("# Managed by StackHull")
    return yaml.safe_load(text)


def _routes(data: dict) -> list[tuple[str, str, bool]]:
    (tree,) = data["policies"]
    return [(r["receiver"], r["object_matchers"][0][2], r.get("continue", False)) for r in tree["routes"]]


@pytest.mark.parametrize("combo", list(COMBOS))
def test_every_combination_renders_a_policy_whose_receivers_exist(combo):
    data = _policy(obs.notify_policy(*COMBOS[combo]))
    assert data["apiVersion"] == 1
    if combo == "none":
        assert data["resetPolicies"] == [obs.ORG_ID] and "policies" not in data and "contactPoints" not in data
        assert {d["uid"] for d in data["deleteContactPoints"]} == {obs.NTFY_UID, obs.EMAIL_UID}
        return
    names = {cp["name"] for cp in data["contactPoints"]}
    (tree,) = data["policies"]
    assert tree["receiver"] in names  # the default receiver is always set and always exists
    assert tree["group_by"] == ["alertname", "site", "agent"]
    assert all(r["receiver"] in names and r["group_by"] == tree["group_by"] for r in tree["routes"])
    deleted = {d["uid"] for d in data.get("deleteContactPoints", [])}
    assert deleted.isdisjoint({r["uid"] for cp in data["contactPoints"] for r in cp["receivers"]})


def test_both_send_critical_to_ntfy_and_email_at_once_and_warning_to_email():
    data = _policy(obs.notify_policy(*COMBOS["both"]))
    assert _routes(data) == [(obs.NTFY_CONTACT, "critical", True), (obs.EMAIL_CONTACT, "critical", False),
                             (obs.EMAIL_CONTACT, "warning", False)]  # fmt: skip
    (tree,) = data["policies"]
    crit, _, warn = tree["routes"]
    assert (crit["group_wait"], crit["repeat_interval"]) == ("10s", "4h")
    assert (warn["group_wait"], warn["repeat_interval"]) == ("5m", "12h")
    assert tree["receiver"] == obs.EMAIL_CONTACT


def test_ntfy_only_is_the_default_and_takes_the_warnings():
    data = _policy(obs.notify_policy(*COMBOS["ntfy"]))
    assert data["policies"][0]["receiver"] == obs.NTFY_CONTACT
    assert _routes(data) == [(obs.NTFY_CONTACT, "critical", False), (obs.NTFY_CONTACT, "warning", False)]
    assert data["deleteContactPoints"] == [{"orgId": obs.ORG_ID, "uid": obs.EMAIL_UID}]


def test_email_only_takes_everything():
    data = _policy(obs.notify_policy(*COMBOS["email"]))
    assert data["policies"][0]["receiver"] == obs.EMAIL_CONTACT
    assert _routes(data) == [(obs.EMAIL_CONTACT, "critical", False), (obs.EMAIL_CONTACT, "warning", False)]
    (cp,) = data["contactPoints"]
    assert cp["receivers"][0]["settings"] == {"addresses": "ops@example.com;oncall@example.com", "singleEmail": True}


def test_the_ntfy_receiver_posts_the_grafana_template_with_the_token():
    (cp,) = _policy(obs.notify_policy(*COMBOS["ntfy"]))["contactPoints"]
    settings = cp["receivers"][0]["settings"]
    assert settings["url"] == "https://ntfy.example.com/hull-alerts?template=grafana"
    assert (settings["authorization_scheme"], settings["authorization_credentials"]) == ("Bearer", TOKEN)


@pytest.mark.parametrize("combo", list(COMBOS))
def test_the_smtp_password_is_never_in_the_policy_or_the_ini(combo):
    ntfy_, smtp_ = COMBOS[combo]
    assert PASSWORD not in obs.notify_policy(ntfy_, smtp_)
    assert PASSWORD not in obs.grafana_ini(smtp_)


def test_the_ini_reads_the_password_from_the_secret_file():
    ini = obs.grafana_ini(smtp())
    assert "enabled = true" in ini and "host = smtp.example.com:587" in ini
    assert f"password = $__file{{/etc/grafana/provisioning/{obs.SMTP_PASSWORD_FILE}}}" in ini
    assert "startTLS_policy = MandatoryStartTLS" in ini
    no_user = obs.grafana_ini(smtp(username=None, password=None, security="none", port=25))
    assert "password" not in no_user and "user" not in no_user and "NoStartTLS" in no_user
    assert obs.grafana_ini(None).endswith("[smtp]\nenabled = false\n")


def test_the_shipped_ini_is_the_one_the_sync_writes_without_smtp():
    from stackhull.render.files import load_templates

    assert load_templates("grafana")[obs.GRAFANA_INI] == obs.grafana_ini(None)


@pytest.mark.parametrize("over", [
    {"host": "smtp.example.com\n[x]"}, {"host": "$__env{HOME}"}, {"port": 70000}, {"port": True},
    {"security": "tls", "port": 587}, {"security": "ssl"}, {"sender": "a b@example.com"},
    {"to": ""}, {"to": "ops@example.com\nbcc@example.com"}, {"username": "a;b"},
    {"username": "u", "password": None}, {"security": "none", "port": 25},
])
def test_the_smtp_builder_refuses_what_the_ini_cannot_hold(over):
    with pytest.raises(ValueError):
        smtp(**over)


@pytest.mark.parametrize("args", [
    ("http://ntfy.example.com", "hull-alerts", TOKEN),  # a token only over https
    ("https://ntfy.example.com", "a/b", None), ("https://ntfy.example.com", "", None),
    ("https://ntfy.example.com?x=1", "t", None), ("ftp://ntfy.example.com", "t", None),
    ("https://ntfy.example.com", "t", "bad token"),
    ("https://ntfy.example.com", "t", "tk_$HOME"),
])
def test_the_ntfy_builder_refuses_a_bad_server_topic_or_token(args):
    with pytest.raises(ValueError):
        obs.Ntfy(*args)


def test_the_files_hold_no_jinja_opener():
    for ntfy_, smtp_ in COMBOS.values():
        for text in (obs.notify_policy(ntfy_, smtp_), obs.grafana_ini(smtp_)):
            assert not any(opener in text for opener in ("{{", "{%", "{#"))


@pytest.mark.parametrize(("sender", "name"), [
    ("Ops Team <alerts@example.com>", "Ops Team"), ("alerts@example.com", obs.FROM_NAME_DEFAULT),
    ('"Evil\\n[x]" <alerts@example.com>', obs.FROM_NAME_DEFAULT), ("$HOME <alerts@example.com>", obs.FROM_NAME_DEFAULT),
])  # fmt: skip
def test_a_display_name_sender_gives_from_name_and_the_bare_address(sender, name):
    ini = obs.grafana_ini(smtp(sender=sender, to="Ops <ops@example.com>"))
    assert "from_address = alerts@example.com\n" in ini and f"from_name = {name}\n" in ini
    assert smtp(to="Ops <ops@example.com>").receiver()["settings"]["addresses"] == "ops@example.com"
    assert "$HOME" not in ini and "[x]" not in ini


def test_implicit_tls_off_port_465_says_how_to_fix_it():
    with pytest.raises(ValueError, match="port 465 or STARTTLS"):
        smtp(security="tls", port=587)


SINK_URL = "http://ntfy.hull-observe:80/hull-grafana?template=grafana"


def test_the_linked_sink_becomes_our_own_contact_point_with_its_url_and_token():
    sink = obs.Ntfy.from_sink(obs.contact_point("ntfy", "StackHull ntfy sink", SINK_URL, scheme="Bearer",
                                                credentials="tk_" + "s" * 29))  # fmt: skip
    data = yaml.safe_load(obs.notify_policy(sink, None))
    (point,) = data["contactPoints"]
    (receiver,) = point["receivers"]
    assert receiver["uid"] == obs.NTFY_UID and receiver["settings"]["url"] == SINK_URL
    assert receiver["settings"]["authorization_scheme"] == "Bearer"
    assert "hull-ntfy" not in str(data["policies"])  # the tree never names the link's contact point


@pytest.mark.parametrize("raw", [None, b"", b"::", obs.contact_point_delete("ntfy"), b"contactPoints: []",
                                 b"contactPoints: [{receivers: [{type: webhook, settings: {url: 'http://n/t?$HOME'}}]}]"])
def test_a_sink_file_without_one_webhook_gives_no_target(raw):
    assert obs.Ntfy.from_sink(raw) is None
