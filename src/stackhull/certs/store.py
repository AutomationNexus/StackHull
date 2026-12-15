"""The versioned certificate store and the ``_tls.yml`` edge provider.

``certs/<name>/v<N>/{fullchain.pem,privkey.pem,cert.pfx}``: a version is written once and never
changed, and Traefik's TLS store points at the versioned path, so a new version changes a path
and Traefik reloads it. ``current`` is a relative symlink kept for consumers.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from stackhull.apps.registry import RegistryError
from stackhull.core import activity
from stackhull.core.atomic import atomic_write
from stackhull.core.db import now_iso
from stackhull.core.settings import TRAEFIK_DASHBOARD_HOST
from stackhull.lifecycle import external_routes, records
from stackhull.lifecycle.edge import apply_edge, register_edge_provider
from stackhull.lifecycle.switch_names import group_hosts
from stackhull.render.traefik import app_hosts

DEFAULT = "default"
# Apps whose DoT/DoQ clients are told apart by the first label of the name they connect to:
# a client connects as ``<clientid>.<app host>``, so the certificate serving the app must
# carry ``*.<app host>`` as well.
CLIENT_APPS = ("adguard",)
KEEP = 2
ISSUED = "issued"  # the staged bundle's directory: never ``v<N>``, so version listing and prune skip it
PFX_SECRET = "certs.pfx_passphrase"
CHALLENGES = ("http01", "dns01_cloudflare")
_VERSION = re.compile(r"^v(\d+)$")
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


class CertError(ValueError):
    """A bundle that must not be stored (mismatched key, missing name, unreadable PEM)."""


class CertWithdrawn(CertError):
    """A per-host certificate whose host stopped being wanted while the issue ran (its row is gone)."""


@dataclass(frozen=True)
class BundleInfo:
    """What a certificate bundle says about itself (``CertInfo``)."""

    serial: str
    not_after: str
    sans: tuple[str, ...]
    issuer: str
    staging: bool


@dataclass(frozen=True)
class StagedBundle:
    """A bundle the CA issued that no swap has stored yet (``meta`` holds no secret)."""

    fullchain: bytes
    key: bytes
    meta: dict[str, Any]


@dataclass(frozen=True)
class CertSpec:
    """What a certificate is asked for: its base domain, wildcard choice, challenge and token.

    A NULL column means "follow the setting" (``default`` follows every one of them), which is
    why these are resolved through ``CertStore.spec`` and never read off the row directly.
    """

    name: str
    base_domain: str | None
    wildcard: bool
    challenge: str | None
    provider_ref: str | None


def base_domain(text: str) -> str:
    """Validate a named certificate's base domain (lower-case LDH labels) and return it."""
    parts = text.lower().split(".")
    if not text or len(text) > 253 or not all(_LABEL.match(p) for p in parts):
        raise ValueError(f"{text!r} is not a lower-case LDH domain")
    return text.lower()


def all_names(rt: Any) -> list[str]:
    """Every certificate to consider: the rows plus the implicit ``default``, sorted."""
    rows = rt.db.connection().execute("SELECT name FROM certs").fetchall()
    return sorted({r["name"] for r in rows} | {DEFAULT})



def serving(row: Mapping[str, Any] | None, now: datetime | None = None) -> bool:
    """Return whether a row references a production version that is still valid (``version > 0``, not expired).

    Such a certificate is served, so it stays ``active`` when an issue or renewal fails: the
    failure is kept in ``last_error`` and ``last_attempt_at`` instead of demoting the row. A staging
    certificate is never "serving" here: no client trusts it, so its failed reissue stays ``failed``.
    """
    if not row or (row.get("version") or 0) <= 0 or not row.get("not_after") or row.get("staging"):
        return False
    try:
        until = datetime.fromisoformat(str(row["not_after"]).replace("Z", "+00:00"))
    except ValueError:
        return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > (now or datetime.now(UTC))


def repair_status(db: Any, now: datetime | None = None) -> list[str]:
    """Restore ``active`` on every ``failed`` row whose production version is still valid; return the names.

    A failed issue used to demote a row that still served a valid certificate, and then every
    "is a certificate active" check (``swap.validate_consumers``) refused. ``last_error`` stays.
    """
    rows = db.connection().execute(
        "SELECT name, version, not_after, staging FROM certs WHERE status='failed'").fetchall()  # fmt: skip
    fixed = [r["name"] for r in rows if serving(dict(r), now)]
    if fixed:
        with db.transaction() as conn:
            conn.executemany("UPDATE certs SET status='active' WHERE name=? AND status='failed'",
                             [(n,) for n in fixed])  # fmt: skip
    return sorted(fixed)


def chown(path: Path, uid: int, gid: int) -> None:
    """Change an owner (the store's only chown); a no-op unless root, and tests patch it."""
    if os.name == "posix" and os.geteuid() == 0:
        os.chown(path, uid, gid)


def covers(sans: tuple[str, ...] | list[str], host: str) -> bool:
    """Return whether ``host`` is a SAN or matches a one-label wildcard SAN."""
    host = host.lower()
    return host in sans or f"*.{host.partition('.')[2]}" in sans


def _serves_names(row: Mapping[str, Any] | None, sans: tuple[str, ...]) -> bool:
    """Whether ``row`` serves a production version whose stored SANs cover every name in ``sans``."""
    if not serving(row):
        return False
    try:
        have = json.loads(row.get("domains_json") or "[]")
    except ValueError:
        return False
    return isinstance(have, list) and all(covers(have, san) for san in sans)


def parse_bundle(fullchain: bytes, key: bytes, names: tuple[str, ...] = ()) -> BundleInfo:
    """Check the key matches the leaf and every name in ``names`` is covered; describe the leaf."""
    try:
        chain = x509.load_pem_x509_certificates(fullchain)
        private = serialization.load_pem_private_key(key, None)
    except (ValueError, TypeError) as exc:
        raise CertError("the certificate or key is not readable PEM") from exc
    if not chain:
        raise CertError("the bundle holds no certificate")
    leaf, spki = chain[0], serialization.PublicFormat.SubjectPublicKeyInfo
    der = serialization.Encoding.DER
    if leaf.public_key().public_bytes(der, spki) != private.public_key().public_bytes(der, spki):
        raise CertError("the private key does not match the certificate")
    try:
        sans = tuple(
            n.lower() for n in leaf.extensions.get_extension_for_class(
                x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        )  # fmt: skip
    except x509.ExtensionNotFound:
        sans = ()
    if missing := [n for n in names if not covers(sans, n)]:
        raise CertError(f"the certificate does not cover {', '.join(missing)}")
    issuer = leaf.issuer.rfc4514_string()
    return BundleInfo(
        format(leaf.serial_number, "x"),
        leaf.not_valid_after_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
        sans, issuer, "STAGING" in issuer.upper(),
    )  # fmt: skip


def _pair(name: str, version: int) -> dict[str, str]:
    """Return the versioned path pair Traefik loads (never ``current``)."""
    return {"certFile": f"/certs/{name}/v{version}/fullchain.pem",
            "keyFile": f"/certs/{name}/v{version}/privkey.pem"}  # fmt: skip


def render_tls(name: str, version: int) -> bytes:
    """Render ``_tls.yml`` for one certificate (the single-certificate form)."""
    return render_tls_all({name: version})


def render_tls_all(certs: Mapping[str, int], preferred: str | None = None) -> bytes:
    """Render ``_tls.yml`` for every active certificate.

    ``tls.certificates`` lists each pair (sorted by name, so the file is deterministic); Traefik
    picks by SNI. ``stores.default.defaultCertificate`` names ``default`` while it is present.
    Without it, ``preferred`` (the panel's host certificate) is the default while it is present;
    otherwise no ``stores`` block is rendered: a client without SNI gets no certificate rather
    than another host's one.
    """
    pairs = [_pair(n, v) for n, v in sorted(certs.items())]
    doc: dict[str, Any] = {"tls": {
        "certificates": pairs,
        "options": {"default": {"minVersion": "VersionTLS12"}},
    }}  # fmt: skip
    chosen: tuple[str, int] | None = None
    if (version := certs.get(DEFAULT)) is not None:
        chosen = (DEFAULT, version)
    elif preferred is not None and preferred in certs:
        chosen = (preferred, certs[preferred])
    if chosen is not None:
        doc["tls"]["stores"] = {"default": {"defaultCertificate": _pair(*chosen)}}
    return yaml.safe_dump(doc, sort_keys=True, default_flow_style=False, width=4096).encode()


class CertStore:
    """Versions on disk plus the ``certs`` row that says which one Traefik references."""

    def __init__(self, rt: Any) -> None:
        """Bind to a runtime (``db``, ``paths``, ``settings``, ``secrets``)."""
        self.rt = rt
        self.root = rt.paths.root / "certs"

    def version_dir(self, name: str, n: int) -> Path:
        """Return the host directory of version ``n``."""
        return self.root / name / f"v{n}"

    def tls_paths(self, name: str, n: int) -> tuple[str, str]:
        """Return the container paths (``/certs/...``) of version ``n``'s chain and key."""
        return f"/certs/{name}/v{n}/fullchain.pem", f"/certs/{name}/v{n}/privkey.pem"

    def row(self, name: str = DEFAULT) -> dict[str, Any] | None:
        """Return the ``certs`` row as a dict, or None."""
        r = self.rt.db.connection().execute("SELECT * FROM certs WHERE name=?", (name,)).fetchone()
        return dict(r) if r else None

    def active(self, name: str = DEFAULT) -> int | None:
        """Return the version Traefik references, or None."""
        r = self.row(name)
        return r["version"] if r and r["version"] > 0 else None

    def versions(self, name: str = DEFAULT) -> list[int]:
        """Return the version numbers on disk, ascending."""
        d = self.root / name
        found = [int(m.group(1)) for p in d.iterdir() if (m := _VERSION.match(p.name))] if d.is_dir() else []
        return sorted(found)

    # -- named certificates: the spec, the name set, and the three refusals

    def rows(self) -> list[dict[str, Any]]:
        """Return every ``certs`` row, sorted by name (the deterministic iteration order)."""
        return [dict(r) for r in self.rt.db.connection().execute("SELECT * FROM certs ORDER BY name")]

    def host_rows(self) -> list[dict[str, Any]]:
        """Return every per-host certificate row, sorted by name."""
        return [dict(r) for r in self.rt.db.connection().execute(
            "SELECT * FROM certs WHERE kind='host' ORDER BY name")]  # fmt: skip

    def uses_host_certs(self) -> bool:
        """Return whether per-host certificates are in use: an ``edge.domain`` and at least one host row.

        Clearing ``edge.domain`` ends host mode at once, even before ``sync_hosts`` has removed rows.
        """
        if not self.rt.settings.edge.domain:
            return False
        return self.rt.db.connection().execute(
            "SELECT 1 FROM certs WHERE kind='host' LIMIT 1").fetchone() is not None  # fmt: skip

    def default_retired(self) -> bool:
        """Whether the legacy shared ``default`` certificate is retired (host mode, no row left)."""
        return self.uses_host_certs() and self.row(DEFAULT) is None

    def wanted(self, name: str) -> bool:
        """Whether ``name`` is still a wanted certificate.

        A host certificate (named after its FQDN) is wanted only while host mode still desires it: an
        app uninstalled or moved to internal can leave its row briefly present until the edge apply
        syncs rows. ``default`` is wanted until host mode retires it (a row present means still
        serving; no row means never issued or already retired). A named certificate is wanted while
        its row exists.
        """
        if name == DEFAULT:
            return not self.default_retired()
        if "." in name:  # a host certificate is named after its FQDN; named names never contain a dot
            return name in self.desired_hosts()
        return self.row(name) is not None

    def desired_hosts(self, skip: str | None = None) -> dict[str, tuple[str, ...]]:
        """Return ``{primary FQDN: SANs}`` for every per-host certificate the edge needs now.

        Stable order: panel, dashboard, apps sorted by certificate name, external routes sorted.
        An app on a named certificate is left out. A certificate consumer gets ONE certificate
        covering all its hosts, named after its primary host — on ``lan`` exposure too, since it
        reads the certificate files directly and has no Traefik route. A client-name app (AdGuard)
        on domain exposure also carries ``*.<primary>`` for its DoT/DoQ client names when the
        Cloudflare DNS-01 challenge is configured (HTTP-01 needs an explicit record for every
        nested name, which the client names cannot have).
        """
        s = self.rt.settings
        dom = s.edge.domain
        if not dom:
            return {}
        out: dict[str, tuple[str, ...]] = {}
        panel = f"{s.edge.panel_host}.{dom}"
        out[panel] = (panel,)
        if getattr(s.edge, "traefik_dashboard", False):
            dash = f"{TRAEFIK_DASHBOARD_HOST}.{dom}"
            out.setdefault(dash, (dash,))
        apps: dict[str, tuple[str, ...]] = {}
        for app_id in records.installed_apps(self.rt.db):
            if app_id == skip:
                continue
            rec = records.get_app(self.rt.db, app_id)
            if rec is None or self.assigned(app_id) != DEFAULT:
                continue
            try:
                m = self.rt.registry.get(app_id)
            except (RegistryError, KeyError):
                continue
            consumer = "certs" in m.capabilities
            if rec.exposure != "domain" and not (consumer and rec.exposure == "lan"):
                continue
            labels = sorted(set([*app_hosts(m), *group_hosts(self.rt, app_id)]))
            fqdns = [f"{h}.{dom}" for h in labels]
            if consumer:
                primary = f"{m.http_host}.{dom}"
                sans: tuple[str, ...] = (primary, *sorted(h for h in set(fqdns) if h != primary))
                if (rec.exposure == "domain" and app_id in CLIENT_APPS
                        and s.certs.challenge == "dns01_cloudflare"):
                    sans = (*sans, f"*.{primary}")
                apps[primary] = sans
            else:
                for fqdn in fqdns:
                    apps[fqdn] = (fqdn,)
        for name in sorted(apps):
            out.setdefault(name, apps[name])
        for host in sorted(set(external_routes.servable_hosts(self.rt))):
            fqdn = f"{host}.{dom}"
            out.setdefault(fqdn, (fqdn,))
        return out

    def spec(self, name: str = DEFAULT) -> CertSpec:
        """Return the resolved spec: ``default`` follows ``edge.domain`` and ``certs.*``."""
        s = self.rt.settings
        if name == DEFAULT:  # reserved: every column is NULL and the settings are the truth
            return CertSpec(DEFAULT, s.edge.domain, s.certs.wildcard, s.certs.challenge, None)
        row = self.row(name) or {}
        if row.get("kind") == "host":  # a host certificate follows edge.domain and the certs settings
            return CertSpec(name, s.edge.domain, False, s.certs.challenge, None)
        wildcard = row.get("wildcard")
        return CertSpec(
            name, row.get("base_domain"), bool(wildcard) if wildcard is not None else False,
            row.get("challenge") or s.certs.challenge, row.get("provider_ref"),
        )  # fmt: skip

    def assigned(self, app_id: str) -> str:
        """Return the certificate an app is assigned to (no row means ``default``)."""
        r = self.rt.db.connection().execute(
            "SELECT cert_name FROM cert_assignments WHERE app_id=?", (app_id,)).fetchone()
        return r["cert_name"] if r else DEFAULT

    def app_domain(self, app_id: str) -> str | None:
        """Return an app's certificate base domain; ``None`` means it renders on ``edge.domain``."""
        name = self.assigned(app_id)
        return None if name == DEFAULT else self.spec(name).base_domain

    def names(self, name: str = DEFAULT, skip: str | None = None) -> tuple[str, ...]:
        """Return the names certificate ``name`` must cover (the set overlap is decided on).

        The wildcard pair for a wildcard certificate; otherwise the hosts of the installed
        domain-exposed apps it serves, plus the panel host and the servable external routes
        for ``default`` alone. ``skip``
        leaves one app out, so moving that app between certificates is judged on where it is
        going rather than on where it is.
        """
        row = self.row(name)
        if row is not None and row.get("kind") == "host":
            return self.desired_hosts(skip).get(name, ())
        if name == DEFAULT and self.uses_host_certs() and row is None:
            return ()  # per-host mode and the legacy default row is gone (retired)
        spec = self.spec(name)
        if not spec.base_domain:
            return ()  # a named certificate with no base domain is never issued
        if spec.wildcard:
            out = [spec.base_domain, f"*.{spec.base_domain}"]
            if name == DEFAULT:  # the nested wildcard a client app's DoT/DoQ names need
                out.extend(self._client_wildcards(spec.base_domain, skip))
            return tuple(out)
        hosts: list[str] = []
        if name == DEFAULT:
            hosts.append(self.rt.settings.edge.panel_host)
            if getattr(self.rt.settings.edge, "traefik_dashboard", False):
                hosts.append(TRAEFIK_DASHBOARD_HOST)
        for app_id in records.installed_apps(self.rt.db):
            rec = records.get_app(self.rt.db, app_id)
            if app_id == skip or rec is None or rec.exposure != "domain":
                continue
            if self.assigned(app_id) != name:
                continue
            try:
                hosts.extend(app_hosts(self.rt.registry.get(app_id)))
                hosts.extend(group_hosts(self.rt, app_id))
            except RegistryError:  # a removed custom app holds no host
                continue
        if name == DEFAULT:  # the external routes the edge serves (enabled, no conflict, valid)
            hosts.extend(external_routes.servable_hosts(self.rt))
        ordered = [self.rt.settings.edge.panel_host] if name == DEFAULT else []
        ordered += sorted(set(hosts) - set(ordered))
        return tuple(f"{h}.{spec.base_domain}" for h in ordered)

    def _client_wildcards(self, base: str, skip: str | None = None) -> list[str]:
        """Return ``*.<host>.<base>`` for each installed domain-exposed client-name app.

        Gated on the app being installed on ``domain`` exposure rather than on ``certs.consumers``: a fresh
        install must get the nested SAN with its *first* issue, before the reconcile adds the consumer.
        """
        out: list[str] = []
        installed = set(records.installed_apps(self.rt.db))
        for app_id in CLIENT_APPS:
            if app_id == skip or app_id not in installed:
                continue
            rec = records.get_app(self.rt.db, app_id)
            if rec is None or rec.exposure != "domain":
                continue
            if self.assigned(app_id) != DEFAULT:  # a named certificate serves it, not this one
                continue
            try:
                out.append(f"*.{self.rt.registry.get(app_id).http_host}.{base}")
            except RegistryError:  # a removed custom app holds no host
                continue
        return out

    def _collision(self, names: Sequence[str], exclude: str, skip: str | None = None) -> str | None:
        """Return the first name pair that would collide with another certificate, or None.

        ``covers`` is consulted both ways: a certificate carrying ``*.example.com`` must block a
        second one carrying ``a.example.com``, and the reverse ordering must block identically.
        """
        for other in all_names(self.rt):
            if other == exclude:
                continue
            for mine in names:
                for theirs in self.names(other, skip=skip):
                    if covers((theirs,), mine) or covers((mine,), theirs):
                        return f"{mine} overlaps {theirs}, which certificate {other} carries"
        return None

    def add(self, name: str, domain: str, wildcard: bool = False, challenge: str | None = None,
            provider_ref: str | None = None) -> dict[str, Any]:
        """Create a pending named certificate, refusing a bad name, a reserved one or an overlap."""
        if not _NAME.fullmatch(name):
            raise ValueError(f"{name!r} is not a lower-case name of up to 31 characters")
        if name == DEFAULT:
            raise ValueError(f"{DEFAULT} is reserved and follows the settings")
        if self.row(name) is not None:
            raise ValueError(f"certificate {name} already exists")
        base = base_domain(domain)
        chosen = challenge or self.rt.settings.certs.challenge
        if chosen not in CHALLENGES:
            raise ValueError(f"{chosen!r} is not a supported challenge")
        if wildcard and chosen != "dns01_cloudflare":
            raise ValueError("a wildcard needs the dns01_cloudflare challenge")
        if msg := self._collision((base, f"*.{base}") if wildcard else (), exclude=name):
            raise ValueError(msg)
        with self.rt.db.transaction() as conn:
            conn.execute(
                "INSERT INTO certs(name, base_domain, wildcard, challenge, provider_ref, status,"
                " staging, updated_at) VALUES (?,?,?,?,?,'pending',?,?)",
                (name, base, int(wildcard), chosen, provider_ref,
                 int(self.rt.settings.certs.staging), now_iso()),
            )  # fmt: skip
        return self.row(name) or {}

    def set_domain(self, name: str, domain: str) -> dict[str, Any]:
        """Change a named certificate's base domain, refusing a change that would overlap."""
        if name == DEFAULT:
            raise ValueError(f"{DEFAULT} follows edge.domain and cannot be changed here")
        row = self.row(name)
        if row is None:
            raise ValueError(f"certificate {name} does not exist")
        if row.get("kind") == "host":
            raise ValueError(f"certificate {name} is a host certificate and follows edge.domain")
        base = base_domain(domain)
        if row["wildcard"]:
            names = (base, f"*.{base}")
        else:  # the apps it serves follow it to the new base
            names = tuple(f"{h}.{base}" for a in self._served(name) for h in self._app_hosts(a))
        if msg := self._collision(names, exclude=name):
            raise ValueError(msg)
        with self.rt.db.transaction() as conn:
            conn.execute("UPDATE certs SET base_domain=?, updated_at=? WHERE name=?",
                         (base, now_iso(), name))  # fmt: skip
        return self.row(name) or {}

    def _served(self, name: str) -> list[str]:
        """Return the installed domain-exposed apps assigned to ``name``, sorted."""
        out = []
        for app_id in records.installed_apps(self.rt.db):
            rec = records.get_app(self.rt.db, app_id)
            if rec is not None and rec.exposure == "domain" and self.assigned(app_id) == name:
                out.append(app_id)
        return out

    def _app_hosts(self, app_id: str) -> list[str]:
        try:
            return [*app_hosts(self.rt.registry.get(app_id)), *group_hosts(self.rt, app_id)]
        except RegistryError:
            return []

    def assign(self, app_id: str, name: str = DEFAULT) -> None:
        """Point an app at a certificate, refusing a consumer on a named one or an overlap."""
        try:
            m = self.rt.registry.get(app_id)
        except (RegistryError, KeyError):
            raise ValueError(f"{app_id}: unknown app") from None
        if name != DEFAULT and self.row(name) is None:
            raise ValueError(f"certificate {name} does not exist")
        if name != DEFAULT and (r := self.row(name)) is not None and r.get("kind") == "host":
            raise ValueError(f"certificate {name} is a host certificate and cannot be assigned")
        if name != DEFAULT and (app_id in self.rt.settings.certs.consumers
                                or "certs" in m.capabilities):  # fmt: skip
            raise ValueError(f"{app_id} is a certificate consumer and stays on {DEFAULT} "
                             f"(moving a consumer to another certificate is not supported)")  # fmt: skip
        if not (base := self.spec(name).base_domain):
            raise ValueError(f"certificate {name} has no base domain")
        names = [f"{h}.{base}" for h in [*app_hosts(m), *group_hosts(self.rt, app_id)]]
        if msg := self._collision(names, exclude=name, skip=app_id):
            raise ValueError(msg)
        with self.rt.db.transaction() as conn:
            if name == DEFAULT:  # no row means default
                conn.execute("DELETE FROM cert_assignments WHERE app_id=?", (app_id,))
            else:
                conn.execute(
                    "INSERT INTO cert_assignments(app_id, cert_name, updated_at) VALUES (?,?,?)"
                    " ON CONFLICT(app_id) DO UPDATE SET cert_name=excluded.cert_name,"
                    " updated_at=excluded.updated_at",
                    (app_id, name, now_iso()),
                )  # fmt: skip

    def remove(self, name: str) -> None:
        """Delete a named certificate and its versions; ``default`` and an assigned one are refused."""
        if name == DEFAULT:
            raise ValueError(f"{DEFAULT} is reserved and cannot be removed")
        row = self.row(name)
        if row is None:
            raise ValueError(f"certificate {name} does not exist")
        if row.get("kind") == "host":
            raise ValueError(f"certificate {name} is a host certificate and is managed automatically")
        busy = self.rt.db.connection().execute(
            "SELECT 1 FROM cert_assignments WHERE cert_name=? LIMIT 1", (name,)).fetchone()
        if busy:
            raise ValueError(f"certificate {name} is still assigned to an app")
        with self.rt.db.transaction() as conn:
            conn.execute("DELETE FROM certs WHERE name=?", (name,))
        shutil.rmtree(self.root / name, ignore_errors=True)

    def sync_hosts(self) -> list[str]:
        """Create/remove per-host rows for the current edge, retire the legacy default, prune orphan dirs.

        Returns the changed certificate names (created, removed, or the retired ``default``). Without an
        ``edge.domain`` no host is desired: every host row is removed (host mode ends with the domain) and
        nothing is created or retired. A host directory still referenced by ``_tls.yml`` is kept until a
        later edge apply drops it.
        """
        desired = self.desired_hosts()  # empty without edge.domain: the host rows are removed below
        rows = {r["name"]: r for r in self.rows() if r.get("kind") == "host"}
        changed: list[str] = []
        for name in sorted(set(rows) - set(desired)):
            with self.rt.db.transaction() as conn:
                conn.execute("DELETE FROM certs WHERE name=?", (name,))
            changed.append(name)
        now = now_iso()
        for name in sorted(set(desired) - set(rows)):
            with self.rt.db.transaction() as conn:
                # a dotted 'named' row at the same name (from an older failure path) is adopted, not duplicated
                conn.execute(
                    "INSERT INTO certs(name, kind, base_domain, wildcard, challenge, provider_ref, status,"
                    " staging, version, updated_at) VALUES (?,'host',NULL,NULL,NULL,NULL,'pending',0,0,?)"
                    " ON CONFLICT(name) DO UPDATE SET kind='host', base_domain=NULL, wildcard=NULL,"
                    " challenge=NULL, provider_ref=NULL, updated_at=excluded.updated_at"
                    " WHERE certs.kind <> 'host'",
                    (name, now),
                )  # fmt: skip
            changed.append(name)
        current = {r["name"]: r for r in self.rows()}
        legacy = current.get(DEFAULT)
        if legacy is not None and desired and all(_serves_names(current.get(n), sans) for n, sans in desired.items()):
            with self.rt.db.transaction() as conn:
                conn.execute("DELETE FROM certs WHERE name=?", (DEFAULT,))
            changed.append(DEFAULT)
            current.pop(DEFAULT, None)
        self._prune_orphan_dirs(current)
        return sorted(changed)

    def _prune_orphan_dirs(self, current: Mapping[str, Any]) -> None:
        """Remove cert directories no row names, skipping one ``_tls.yml`` still references."""
        if not self.root.is_dir():
            return
        tls = self.rt.paths.root / "traefik" / "dynamic" / "_tls.yml"
        try:
            text = tls.read_text(encoding="utf-8") if tls.is_file() else ""
        except OSError:
            return  # cannot tell what the edge references: prune nothing
        for p in sorted(self.root.iterdir()):
            if p.name in current or not p.is_dir():
                continue
            if f"/certs/{p.name}/" in text:
                continue
            shutil.rmtree(p, ignore_errors=True)

    def active_all(self) -> dict[str, int]:
        """Return ``{name: version}`` for every certificate Traefik must serve, sorted."""
        rows = self.rt.db.connection().execute(
            "SELECT name, version FROM certs WHERE version>0 ORDER BY name").fetchall()
        return {r["name"]: r["version"] for r in rows}

    def ever_issued(self) -> bool:
        """Return whether any certificate has ever been activated by a swap.

        The append-only activity log never prunes ``cert.issued`` rows, so this survives the removal
        of every certificate row (a cleared edge domain) and tells a first install from a re-set one.
        """
        return self.rt.db.connection().execute(
            "SELECT 1 FROM activity WHERE action='cert.issued' LIMIT 1").fetchone() is not None  # fmt: skip

    def _dir(self, path: Path) -> None:
        path.mkdir(mode=0o750, exist_ok=True)
        os.chmod(path, 0o750)  # nosec B103 - group-readable by media.pgid on purpose
        chown(path, 0, self.rt.settings.media.pgid)

    def _put(self, path: Path, data: bytes) -> None:
        atomic_write(path, data, 0o640)
        chown(path, 0, self.rt.settings.media.pgid)

    def _pfx(self, fullchain: bytes, key: bytes) -> bytes:
        s = self.rt.secrets
        phrase = (s.get(PFX_SECRET) if s.exists(PFX_SECRET) else
                  s.generate(PFX_SECRET, kind="password")).reveal()  # fmt: skip
        chain = x509.load_pem_x509_certificates(fullchain)
        legacy = (  # Plex's older builds cannot read the AES form
            serialization.PrivateFormat.PKCS12.encryption_builder()
            .key_cert_algorithm(pkcs12.PBES.PBESv1SHA1And3KeyTripleDESCBC)
            .hmac_hash(hashes.SHA1())  # nosec B303 - the legacy MAC that form needs
            .build(phrase.encode())
        )
        return pkcs12.serialize_key_and_certificates(
            b"stackhull", serialization.load_pem_private_key(key, None),
            chain[0], chain[1:], legacy,
        )  # fmt: skip

    def write_version(self, name: str, fullchain: bytes, key: bytes, names: tuple[str, ...] = ()) -> int:
        """Validate and write a new version; return N (never a reused number)."""
        parse_bundle(fullchain, key, names)
        base = self.root / name
        self._dir(self.root)
        self._dir(base)
        for stale in base.glob("v*.tmp-*"):
            shutil.rmtree(stale, ignore_errors=True)
        row = self.row(name)
        n = max([*self.versions(name), row["version"] if row else 0]) + 1
        tmp = base / f"v{n}.tmp-{secrets.token_hex(4)}"
        self._dir(tmp)
        try:
            self._put(tmp / "fullchain.pem", fullchain)
            self._put(tmp / "privkey.pem", key)
            self._put(tmp / "cert.pfx", self._pfx(fullchain, key))
            tmp.rename(base / f"v{n}")
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return n

    # -- the staged bundle: an issued certificate survives an interrupted swap, so it is never ordered twice

    def issued_dir(self, name: str) -> Path:
        """Return the directory of the staged bundle (``certs/<name>/issued``)."""
        return self.root / name / ISSUED

    def stage_issued(self, name: str, fullchain: bytes, key: bytes, meta: Mapping[str, Any]) -> None:
        """Keep a bundle the CA issued until a swap stores it; written whole or not at all.

        Same modes and owner as a version (the key is as protected as ``v<N>/privkey.pem``). A bundle
        staged earlier is renamed aside first and removed only once the new one is in place; a failed
        rename puts it back.
        """
        base, final = self.root / name, self.issued_dir(name)
        self._dir(self.root)
        self._dir(base)
        self._clear_leftovers(base)
        token = secrets.token_hex(4)
        tmp, old = base / f".{ISSUED}.tmp-{token}", base / f".{ISSUED}.old-{token}"
        self._dir(tmp)
        try:
            self._put(tmp / "fullchain.pem", fullchain)
            self._put(tmp / "privkey.pem", key)
            self._put(tmp / "meta.json", json.dumps(dict(meta), sort_keys=True).encode())
            if final.is_dir():
                final.rename(old)
            try:
                tmp.rename(final)
            except BaseException:
                if old.is_dir() and not final.exists():
                    old.rename(final)
                raise
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(old, ignore_errors=True)

    def note_issued_failure(self, name: str, swap: bool = False) -> int:
        """Record a failed attempt with the staged bundle in its ``meta.json``; return its failed swaps.

        ``failed_at`` marks that a failure was recorded after staging (the backoff applies again);
        ``failures`` counts the swaps that ran with this bundle and failed.
        """
        d = self.issued_dir(name)
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            raise CertError("the staged certificate is unreadable (meta.json is not an object)")
        meta["failed_at"] = now_iso()
        if swap:
            meta["failures"] = int(meta.get("failures", 0)) + 1
        self._put(d / "meta.json", json.dumps(meta, sort_keys=True).encode())
        return int(meta.get("failures", 0))

    @staticmethod
    def _clear_leftovers(base: Path) -> None:
        """Remove half-written or set-aside bundles (each may hold a full key)."""
        for pattern in (f".{ISSUED}.tmp-*", f".{ISSUED}.old-*"):
            for stale in base.glob(pattern):
                shutil.rmtree(stale, ignore_errors=True)

    def has_issued(self, name: str) -> bool:
        """Return whether a staged bundle exists (no file is read)."""
        return self.issued_dir(name).is_dir()

    def staged_issued(self, name: str) -> StagedBundle | None:
        """Return the staged bundle, or None; raise ``CertError`` when it is there but unreadable."""
        d = self.issued_dir(name)
        if not d.is_dir():
            return None
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("meta.json is not an object")
            return StagedBundle((d / "fullchain.pem").read_bytes(), (d / "privkey.pem").read_bytes(), meta)
        except (OSError, ValueError) as exc:
            raise CertError(f"the staged certificate is unreadable ({type(exc).__name__})") from None

    def clear_issued(self, name: str) -> None:
        """Delete the staged bundle (stored, rejected or replaced) and any half-written copy."""
        shutil.rmtree(self.issued_dir(name), ignore_errors=True)
        if (base := self.root / name).is_dir():
            self._clear_leftovers(base)

    def set_row(self, name: str, n: int) -> dict[str, Any] | None:
        """Upsert the row to reference version ``n`` (status ``pending``); return the previous row."""
        d = self.version_dir(name, n)
        info = parse_bundle((d / "fullchain.pem").read_bytes(), (d / "privkey.pem").read_bytes())
        before = self.row(name)
        # a host certificate is named after its FQDN; named certificate names never contain a dot
        kind = "host" if (before and before.get("kind") == "host") or (before is None and "." in name) else "named"
        if kind == "host" and before is None and name not in self.desired_hosts():
            # an edge sync removed this host's row while the issue ran: never put a withdrawn host back
            raise CertWithdrawn(f"certificate {name} is no longer wanted")
        # a named certificate keeps the challenge it was created with; a host row follows the settings
        challenge = None if kind == "host" else self.spec(name).challenge
        with self.rt.db.transaction() as conn:
            conn.execute(
                "INSERT INTO certs(name, kind, domains_json, challenge, issuer, serial, not_after, version,"
                " status, staging, updated_at) VALUES (?,?,?,?,?,?,?,?,'pending',?,?) ON CONFLICT(name)"
                " DO UPDATE SET kind=excluded.kind, domains_json=excluded.domains_json,"
                " challenge=excluded.challenge,"
                " issuer=excluded.issuer, serial=excluded.serial, not_after=excluded.not_after,"
                " version=excluded.version, staging=excluded.staging, updated_at=excluded.updated_at",
                (name, kind, json.dumps(sorted(info.sans)), challenge, info.issuer, info.serial, info.not_after,
                 n, int(info.staging), now_iso()),
            )  # fmt: skip
        return before

    def point(self, ctx: Any, name: str, n: int, *, hooks: bool = True) -> None:
        """Make the row reference version ``n``, then re-render the edge (restores the row on failure).

        ``hooks=False`` renders the edge without running its post-apply hooks: a revert to the
        previous version must not queue the certificate that just failed its edge check.
        """
        before = self.set_row(name, n)
        try:
            if hooks:
                apply_edge(ctx)
            else:
                apply_edge(ctx, hooks=False)
        except BaseException:
            if before is not None:
                self._restore(before)
            else:
                with self.rt.db.transaction() as conn:
                    conn.execute("DELETE FROM certs WHERE name=?", (name,))
            raise

    def _restore(self, row: dict[str, Any]) -> None:
        cols = ", ".join(f"{k}=?" for k in row if k != "name")
        with self.rt.db.transaction() as conn:
            conn.execute(f"UPDATE certs SET {cols} WHERE name=?",  # nosec B608 - fixed column names
                         [v for k, v in row.items() if k != "name"] + [row["name"]])

    def activate(self, name: str, n: int) -> None:
        """Flip ``current`` to a relative link at ``v<n>``, mark the row active, prune."""
        base = self.root / name
        tmp = base / f".current.{secrets.token_hex(4)}"
        os.symlink(f"v{n}", tmp)
        os.replace(tmp, base / "current")
        with self.rt.db.transaction() as conn:
            conn.execute("UPDATE certs SET status='active', last_error=NULL, updated_at=? WHERE name=?",
                         (now_iso(), name))  # fmt: skip
        self.prune(name)

    def prune(self, name: str) -> list[int]:
        """Delete all but the newest ``KEEP`` versions, never the referenced one; return the deleted."""
        keep = set(self.versions(name)[-KEEP:]) | {self.active(name)}
        gone = [v for v in self.versions(name) if v not in keep]
        for v in gone:
            shutil.rmtree(self.version_dir(name, v), ignore_errors=True)
        return gone

    def record_issued(self, name: str, n: int, info: BundleInfo) -> None:
        """Write the ``cert.issued`` activity row (never the key or the passphrase)."""
        activity.record(
            self.rt.db, actor="system", action="cert.issued", target=name,
            detail={"version": n, "serial": info.serial, "not_after": info.not_after,
                    "staging": info.staging},
        )  # fmt: skip


def tls_provider(rt: Any) -> dict[str, bytes]:
    """Render ``_tls.yml`` for every certificate that references a version, else nothing."""
    certs = CertStore(rt).active_all()
    s = rt.settings
    preferred = f"{s.edge.panel_host}.{s.edge.domain}" if s.edge.domain else None
    return {"dynamic/_tls.yml": render_tls_all(certs, preferred=preferred)} if certs else {}


register_edge_provider("tls", tls_provider)
__all__ = ["BundleInfo", "CertError", "CertSpec", "CertStore", "CertWithdrawn", "StagedBundle", "all_names",
           "base_domain", "covers", "parse_bundle", "render_tls", "render_tls_all", "repair_status",
           "serving"]  # fmt: skip
