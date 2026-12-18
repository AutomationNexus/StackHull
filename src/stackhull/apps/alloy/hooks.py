"""alloy hooks: the linked ``log-store`` is where the log pipeline pushes.

Notes
-----
``config.alloy`` is a template rendered at install with no pipeline (nothing is read until a log store is linked).
The link hook rewrites it through the ``stack`` root with the whole pipeline and the provider's push URL, and the
reconciler restarts Alloy after a changed link (StackHull enables no Alloy reload endpoint). An unlink writes the unlinked
form back and restarts Alloy here: the reconciler does not after ``unlink_*``. A provide with ``auth`` is refused:
the credential would have to sit in the config file. The bundled Loki's own gateway login is the exception: the hook
writes its password to ``loki-login.cred`` (the secret flag: mode 0640) and the config reads that file with
``local.file``, so the password is never in ``config.alloy``. A Loki rendered before its login existed gets none.

A site that pushes to its hub has a hub section after ``links.observe.ALLOY_PUSH_MARKER``, written by the observe
sync (it alone reads the push token). Every write here keeps that section as it is on disk, so a link change and the
sync never undo each other.
"""

from __future__ import annotations

from stackhull.lifecycle.hooks import LinkFailed, ManagedRef
import stackhull.links.observe as obs

AUTH_REFUSED = "log-store with auth: not supported yet"


def _push(ctx):
    """Return the hub section of the ``config.alloy`` on disk, or ``None`` (none, or a file this hook did not write)."""
    parsed = obs.alloy_parse(ctx.files.read("stack", obs.ALLOY_FILE))
    return parsed[1] if parsed is not None else None


def link_log_store(ctx, provider):
    """Write ``config.alloy`` with the pipeline pushing to the provider's Loki push URL."""
    push = _push(ctx)
    entry = provider.provides
    if entry is not None and entry.auth is not None:
        changed = ctx.files.write("stack", obs.ALLOY_FILE, obs.alloy_config(None, push))  # never keep pushing
        changed = ctx.files.remove("stack", obs.LOKI_CRED_FILE) or changed  # after the config that named it
        if changed:
            obs.restart_if_running(ctx)
        raise LinkFailed(AUTH_REFUSED)
    # the provide's own port first, as Prometheus does: both are the ports the provider runs on now
    port = (entry.port if entry is not None else None) or provider.port
    if not port:
        raise LinkFailed(f"{provider.name} has no port to push to")
    try:
        url = obs.alloy_push_url(provider.alias, port, entry.path if entry is not None else None)
    except ValueError as e:
        raise LinkFailed(f"{provider.name}: {e}") from None
    password = _loki_password(provider)
    if password is None:
        ctx.files.write("stack", obs.ALLOY_FILE, obs.alloy_config(url, push))  # before the file it named goes
        ctx.files.remove("stack", obs.LOKI_CRED_FILE)
    else:
        try:
            obs.credential(password)
        except ValueError:
            raise LinkFailed(f"{provider.name}: its stored login cannot be sent in a header") from None
        ctx.files.write("stack", obs.LOKI_CRED_FILE, password, secret=True)  # before the config that names it
        ctx.files.write("stack", obs.ALLOY_FILE, obs.alloy_config(url, push, login=True))
    return [ManagedRef("config", provider.id, url)]


def _loki_password(provider):
    """Return the bundled Loki's gateway password, or None (another log store, or a Loki before its login)."""
    if provider.id != obs.LOKI_APP:
        return None
    try:
        return provider.secret(obs.LOKI_SECRET).reveal()
    except KeyError:  # SecretNotFound (a KeyError): a hook may not import core.secrets
        return None


def unlink_log_store(ctx, provider):
    """Write the unlinked form (no pipeline), then restart Alloy so it stops reading."""
    changed = ctx.files.write("stack", obs.ALLOY_FILE, obs.alloy_config(None, _push(ctx)))
    changed = ctx.files.remove("stack", obs.LOKI_CRED_FILE) or changed  # after the config that named it
    if changed:
        obs.restart_if_running(ctx)
