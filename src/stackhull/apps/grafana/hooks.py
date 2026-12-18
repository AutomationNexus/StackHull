"""grafana hooks: a provisioned datasource per linked store and a contact point for the alert sink.

Notes
-----
Grafana provisions ``/etc/grafana/provisioning/datasources/*.yml`` at start, so a changed link restarts it (the
reconciler does after ``link_*``; ``unlink_*`` restarts here). Removing a provisioned file does not delete the
datasource, so an unlink replaces the file with one that holds only ``deleteDatasources`` (by name and org). That file
is a no-op once the datasource is gone, survives every restart and is replaced by the next link of the same provider.

The ``alert-sink`` link writes ``alerting/<tag>-<provider>.yml``: a webhook contact point that carries the provider's
credential, so the file is written with the secret flag. An unlink writes ``deleteContactPoints`` for the same uid.

The notification policy tree is not a hook's: the observe sync provisions it from the notification settings and from
this link (it copies the sink's URL and credential into a contact point of its own), and the sync runs in the same
links sync as the link. So while the link exists the tree is StackHull's and never names the link's contact point.
Grafana refuses to delete a contact point a policy still uses; that can only happen when a tree from before the
provisioned one (Grafana's own, edited by hand in 1.10) names it and no links sync has run since the upgrade.
"""

from __future__ import annotations

import stackhull.core.naming as naming
from stackhull.lifecycle.hooks import LinkFailed, ManagedRef
import stackhull.links.observe as obs


def _store_login(provider, app, user, secret):
    """Return (user, password) of a bundled store's login, or None before its first redeploy made it.

    A store rendered before the login existed asks for none, so a datasource without it still works.
    """
    if provider.id != app:
        return None
    try:
        return user, provider.secret(secret).reveal()
    except KeyError:  # SecretNotFound (a KeyError): a hook may not import core.secrets
        return None


def _prometheus_login(provider):
    """Return (user, password) of the bundled Prometheus' web.yml login, or None before it exists."""
    return _store_login(provider, obs.PROMETHEUS_APP, obs.PROMETHEUS_USER, obs.PROMETHEUS_SECRET)


def _loki_login(provider):
    """Return (user, password) of the bundled Loki's gateway login, or None before it exists."""
    return _store_login(provider, obs.LOKI_APP, obs.LOKI_USER, obs.LOKI_SECRET)


def _link(ctx, provider, kind, *, default, basic_auth=None):
    if not provider.port:
        raise LinkFailed(f"{provider.name} has no port to read")
    rel = obs.datasource_file(provider.id)
    retire = obs.retire_old(ctx, rel)  # a host that ran a pre-rename release: the old file goes, the old entry with it
    try:
        text = obs.datasource(provider.id, provider.name, kind, provider.url, default=default, retire=retire,
                              basic_auth=basic_auth)  # fmt: skip
    except ValueError:
        raise LinkFailed(f"{provider.name}: its stored login cannot be sent in a header") from None
    # a file holding a password is written in the secret file mode
    ctx.files.write("stack", rel, text, secret=basic_auth is not None)
    return [ManagedRef("datasource", naming.grafana_uid(provider.id), provider.name)]


def _unlink(ctx, provider):
    if ctx.files.write("stack", obs.datasource_file(provider.id), obs.datasource_delete(provider.name)):
        obs.restart_if_running(ctx)


def link_metrics_store(ctx, provider):
    """Provision a Prometheus datasource (the default one) named after the provider, with its login."""
    return _link(ctx, provider, "prometheus", default=True, basic_auth=_prometheus_login(provider))


def unlink_metrics_store(ctx, provider):
    """Delete the datasource, then restart Grafana."""
    _unlink(ctx, provider)


def link_log_store(ctx, provider):
    """Provision a Loki datasource (never the default), with its gateway's login."""
    return _link(ctx, provider, "loki", default=False, basic_auth=_loki_login(provider))


def unlink_log_store(ctx, provider):
    """Delete the datasource, then restart Grafana."""
    _unlink(ctx, provider)


def link_alert_sink(ctx, provider):
    """Provision a webhook contact point that posts to the sink's ``hull-grafana`` topic with its credential."""
    entry = provider.provides
    port = (entry.port if entry is not None else None) or provider.port
    if not port:
        raise LinkFailed(f"{provider.name} has no port to post to")
    scheme = credentials = None
    auth = entry.auth if entry is not None else None
    if auth is not None:
        if auth.header.lower() != "authorization":  # Grafana's webhook sets the Authorization header and no other
            raise LinkFailed(f"{provider.name}: an alert-sink that wants the {auth.header} header is not supported")
        try:
            credentials = provider.secret(auth.secret).reveal()
        except KeyError:  # SecretNotFound
            raise LinkFailed(f"{provider.name} has no {auth.secret} yet") from None
        if auth.value:  # a header value of its own shape is not a scheme and a credential
            raise LinkFailed(f"{provider.name}: an alert-sink credential with its own header value is not supported")
        if not auth.scheme:  # Grafana always sends "<scheme> <credential>"
            raise LinkFailed(f"{provider.name}: an alert-sink credential without a scheme is not supported")
        scheme = auth.scheme
    rel = obs.contact_point_file(provider.id)
    retire = obs.retire_old(ctx, rel)
    try:
        url = obs.contact_point_url(provider.alias, port, entry.path if entry is not None else None)
        text = obs.contact_point(provider.id, provider.name, url, scheme=scheme, credentials=credentials, retire=retire)
    except ValueError as e:
        raise LinkFailed(f"{provider.name}: {e}") from None
    ctx.files.write("stack", rel, text, secret=True)  # fmt: skip
    return [ManagedRef("contact-point", naming.grafana_uid(provider.id), provider.name)]


def unlink_alert_sink(ctx, provider):
    """Delete the contact point, then restart Grafana."""
    if ctx.files.write("stack", obs.contact_point_file(provider.id), obs.contact_point_delete(provider.id)):
        obs.restart_if_running(ctx)
