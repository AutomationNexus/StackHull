"""Operator-editable environment of an app: manifest ``settings`` and free-form ``extra_env`` (on unless an app opts out).

``options.settings`` is ``{key: value}`` (a key with no entry uses the manifest default, or no variable at all).
``options.extra_env`` is a list of ``{name, secret, value?}``; a secret entry keeps its value in the SecretStore as
``<app>.extra_env_<name lowercased>`` and the options row never holds it. A name the manifest declares under
``settings_extra_env.secrets`` is always a secret. A row saved before the pack declared it may still hold the value
as plain text: it is rendered as before, never shown, and moved to the SecretStore by the next ``options.store``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from stackhull.apps.manifest import EXTRA_ENV_MAX as MAX_ENTRIES
from stackhull.apps.manifest import EXTRA_ENV_RE, SECRET_NAME_MAX, AppManifest, SettingSpec, owned_env
from stackhull.core.redaction import register_secret_value
from stackhull.render.compose import extra_secret_name as secret_name

MAX_VALUE = 4096
Bad = Callable[[str, str], None]


def by_key(m: AppManifest) -> dict[str, SettingSpec]:
    """Return the manifest's settings by key."""
    return {x.key: x for x in m.settings}


def check_settings(m: AppManifest, value: Any, bad: Bad) -> None:
    """Validate a ``settings`` body ``{key: value | null}`` against the manifest."""
    if not isinstance(value, dict):
        bad("settings", "must be an object")
        return
    known = by_key(m)
    if not known:
        bad("settings", f"{m.id} declares no settings")
        return
    driven = {p.setting for c in m.all_containers.values() for p in c.ports if p.setting}
    for key, v in value.items():
        if key not in known:
            bad(f"settings.{key}", "unknown setting")
        elif v is not None and (why := known[key].problem(v)):
            bad(f"settings.{key}", why)
        elif v is not None and key in driven:
            c = m.all_containers[known[key].container]
            if c.web_port and v == c.web_port:
                bad(f"settings.{key}", f"{v} is the web port of the same container")


def name_problem(m: AppManifest, name: str) -> str | None:
    """Return why ``name`` may not be an extra variable, or ``None``."""
    if not EXTRA_ENV_RE.fullmatch(name):
        return "must be an environment variable name (capital letters, digits, underscore)"
    if owned_env(name):
        return f"{name} is managed by StackHull"
    c = m.all_containers[m.settings_extra_env.container]
    taken = {*c.env, *(s.env for s in m.secrets if s.env and m.settings_extra_env.container in s.containers),
             *(x.env for x in m.settings if x.container == m.settings_extra_env.container),
             *(m.vpn_shared.env if m.vpn_shared else {})}  # fmt: skip
    return f"{name} is already set by the manifest" if name in taken else None


def plain_declared(m: AppManifest, entries: Any) -> dict[str, str]:
    """Return ``{name: value}`` of the declared secrets a stored ``extra_env`` list still holds as plain text."""
    found = {e["name"]: str(e.get("value", "")) for e in entries if isinstance(e, dict) and not e.get("secret")
             and m.settings_extra_env.declares(e.get("name"))} if isinstance(entries, list) else {}  # fmt: skip
    for value in found.values():
        register_secret_value(value)  # masked in every log line from here on, like a stored secret
    return found


def check_extra(rt: Any, m: AppManifest, value: Any, bad: Bad, old: Any = None) -> None:
    """Validate an ``extra_env`` body: a full list of ``{name, secret, value?}``; ``old`` is the stored list."""
    if not m.settings_extra_env.enabled:
        bad("extra_env", f"{m.id} does not take extra environment variables")
        return
    if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
        bad("extra_env", "must be a list of objects")
        return
    if len(value) > MAX_ENTRIES:
        bad("extra_env", f"at most {MAX_ENTRIES} variables")
        return
    seen: set[str] = set()
    plain = plain_declared(m, old)
    for i, e in enumerate(value):
        at = f"extra_env.{i}"
        for k in sorted(set(e) - {"name", "value", "secret"}):
            bad(f"{at}.{k}", "unknown field")
        name, val, secret = e.get("name"), e.get("value"), e.get("secret", False)
        if not isinstance(secret, bool):
            bad(f"{at}.secret", "must be true or false")
            continue
        if not isinstance(name, str) or (why := name_problem(m, name)):
            bad(f"{at}.name", why if isinstance(name, str) else "must be text")
            continue
        if name in seen:
            bad(f"{at}.name", f"{name} is listed twice")
        seen.add(name)
        if m.settings_extra_env.declares(name):
            if not secret and val is not None:
                bad(f"{at}.value", f"{name} is a secret of this app: it cannot be saved as plain text (send secret: true)")
                continue
            secret = True
            if val is None and name in plain:
                continue  # kept: the save moves it to the SecretStore
        if len(secret_name(m.id, name)) > SECRET_NAME_MAX:
            bad(f"{at}.name", f"must be at most {SECRET_NAME_MAX - len(secret_name(m.id, ''))} characters for {m.id}")
            continue
        if val is None:
            if not secret or not rt.secrets.exists(secret_name(m.id, name)):
                bad(f"{at}.value", "a value is required")  # only a stored secret may be left out (kept)
        elif not isinstance(val, str) or not val:
            bad(f"{at}.value", "must be non-empty text")
        elif len(val) > MAX_VALUE:
            bad(f"{at}.value", f"must be at most {MAX_VALUE} characters")
        elif any(not c.isprintable() for c in val):
            bad(f"{at}.value", "must be printable text without a newline or NUL")
        elif secret and "'" in val:
            bad(f"{at}.value", "a secret value may not contain a single quote")
        elif secret and val.endswith("\\"):
            bad(f"{at}.value", "a secret value may not end with a backslash")


def without_plain(rt: Any, m: AppManifest, recorded: dict[str, Any], current: Any) -> dict[str, Any]:
    """Return an older copy of the app's options without the plain text of its declared secrets.

    An entry becomes the secret form while the SecretStore has the value and is dropped when it has none (removed
    since: a restore could not render it). What the ``current`` list itself still holds as plain text stays.
    """
    entries = recorded.get("extra_env")
    if not isinstance(entries, list):
        return recorded
    waiting = plain_declared(m, current)
    out = []
    for e in entries:
        name = e.get("name") if isinstance(e, dict) else None
        if not m.settings_extra_env.declares(name) or name in waiting:
            out.append(e)
        elif rt.secrets.exists(secret_name(m.id, name)):
            out.append({"name": name, "secret": True})
    return {**recorded, "extra_env": out}


def movable(value: str) -> bool:
    """Say whether an old plain value can be a secret as it is.

    The stack's env file writes it in single quotes: it can hold no quote, and a backslash at the end escapes the last one.
    """
    return bool(value) and "'" not in value and not value.endswith("\\")


def sets_secret(incoming: Any) -> bool:
    """Say whether an ``extra_env`` body carries a new secret value (a credential change: needs a re-auth)."""
    return isinstance(incoming, list) and any(
        isinstance(e, dict) and e.get("secret") is True and isinstance(e.get("value"), str) for e in incoming)


def changed(m: AppManifest, old: Any, incoming: Any) -> bool:
    """Say whether an ``extra_env`` body differs from the stored list (a kept secret is ``{name, secret}``)."""
    if not isinstance(incoming, list):
        return False
    def norm(e: Any) -> Any:
        if not isinstance(e, dict):
            return e
        if e.get("secret") is True:
            return ("s", e.get("name"), e.get("value") if isinstance(e.get("value"), str) else None)
        if e.get("value") is None and m.settings_extra_env.declares(e.get("name")):
            return ("s", e.get("name"), None)
        return ("p", e.get("name"), e.get("value"))
    return [norm(e) for e in incoming] != [norm(e) for e in kept(m, old)]


def kept(m: AppManifest, entries: Any) -> list[Any]:
    """Return the body that keeps a stored ``extra_env`` list as it is: a declared secret is named without its value."""
    return [{"name": e["name"], "secret": True}
            if isinstance(e, dict) and m.settings_extra_env.declares(e.get("name")) else e
            for e in (entries if isinstance(entries, list) else [])]  # fmt: skip


def declared_view(rt: Any, m: AppManifest, entries: Any) -> list[dict[str, Any]]:
    """Return the declared secrets for the panel: ``set``, and ``plain_text`` while the row still holds the value."""
    plain = plain_declared(m, entries)
    named = {e.get("name") for e in entries if isinstance(e, dict)} if isinstance(entries, list) else set()
    return [{"env": x.env, "label": x.label, "help": x.help, "plain_text": x.env in plain,
             "set": x.env in plain or (x.env in named and rt.secrets.exists(secret_name(m.id, x.env)))}
            for x in m.settings_extra_env.secrets]  # fmt: skip


def view(rt: Any, app_id: str, entries: Any, m: AppManifest | None = None) -> list[dict[str, Any]]:
    """Return ``extra_env`` for the panel: a secret's value is ``{"set": bool}``, never the value.

    With ``m``, a declared secret still stored as plain text reads as a set secret too.
    """
    out = []
    plain = plain_declared(m, entries) if m else {}
    for e in entries if isinstance(entries, list) else []:
        if e["name"] in plain:
            out.append({"name": e["name"], "secret": True, "value": {"set": True}})
        elif e.get("secret"):
            out.append({"name": e["name"], "secret": True, "value": {"set": rt.secrets.exists(secret_name(app_id, e["name"]))}})
        else:
            out.append({"name": e["name"], "secret": False, "value": e.get("value", "")})
    return out


def apply_extra(rt: Any, m: AppManifest, old: Any, incoming: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Store the secret values, delete the dropped secrets; return the options list and ``extra_env.<NAME>`` names."""
    new: list[dict[str, Any]] = []
    touched: list[str] = []
    plain = plain_declared(m, old)
    for e in incoming:
        name = e["name"]
        if e.get("secret", False) or m.settings_extra_env.declares(name):
            value = e.get("value")
            if value is None and name in plain and rt.secrets.exists(secret_name(m.id, name)):
                # An older copy of the row came back (an undone change writes the row it read). The stored value is the
                # newer one: a save that sets the name as plain text, or leaves it out, deletes the stored secret.
                if rt.secrets.meta(secret_name(m.id, name)) is None:  # an older database came back: index the file again
                    value = rt.secrets.get(secret_name(m.id, name)).reveal()
                else:
                    touched.append(f"extra_env.{name}")  # the app may still run on the older value
            elif value is None and name in plain:
                value = plain[name]
                if not movable(value):
                    new.append({"name": name, "secret": False, "value": value})
                    continue
            if isinstance(value, str):
                rt.secrets.set(secret_name(m.id, name), value, kind="token", owner_app=m.id)
                touched.append(f"extra_env.{name}")
            elif not rt.secrets.exists(secret_name(m.id, name)):
                continue  # another save removed it after this one was checked: it stays removed
            new.append({"name": name, "secret": True})
        else:
            new.append({"name": name, "secret": False, "value": e["value"]})
            if rt.secrets.exists(secret_name(m.id, name)) and rt.secrets.delete(secret_name(m.id, name)):
                touched.append(f"extra_env.{name}")  # it was a secret: the old value goes
    secret = {e["name"] for e in new if e["secret"]}
    for e in old if isinstance(old, list) else []:  # also behind a plain entry: a stored value may outlive an older row
        if isinstance(e, dict) and e["name"] not in secret and rt.secrets.delete(secret_name(m.id, e["name"])):
            touched.append(f"extra_env.{e['name']}")
    return new, touched
