"""The 1.x observe targets and federation sites, kept only to read what a 1.x host stored.

2.0 replaced both with push agents (``core.settings.ObserveAgent``): the settings no longer carry them. Migration
2221 stages the raw 1.x ``observe`` and ``federation`` groups in the ``observe_legacy`` settings row, and the
startup upgrade turns what it can into agents; these models are the rules a 1.x release stored them under. Nothing
here is written back to settings. The modules that still import these names are removed with the 1.x features.
"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, ValidationInfo, field_validator, model_validator

from stackhull.core.settings import (
    _OBSERVE_LABEL,
    _OBSERVE_PATH,
    _OBSERVE_USER,
    _PVE_TOKEN,
    _PVE_USER,
    _SITE_ID,
    _base_url,
    _Group,
    _observe_address,
)

FEDERATION_SITES_MAX = 50  # a 1.x hub's fleet list
OBSERVE_TARGETS_MAX = 100  # a 1.x host's observe targets


class FederationSite(_Group):
    """One site a hub polls; its token lives in ``secrets/federation-<id>``, never in settings."""

    id: str  # the slug the spoke reports in ``site_info``, and the token name's suffix
    name: str  # what an operator reads in the fleet view; plain text, never a URL
    target: str  # the spoke's base URL, reached through its own edge
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip().lower()
        if not _SITE_ID.fullmatch(v):
            raise ValueError("must be 1-32 lowercase letters, digits or interior hyphens")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError("must be 1-64 characters")
        if any(ch < " " or ch == "\x7f" for ch in v):
            raise ValueError("must not contain control characters")
        return v

    @field_validator("target")
    @classmethod
    def _target(cls, v: str) -> str:
        return _base_url(v)


OBSERVE_CLEAR_CREDENTIAL = "sends its credential over plain HTTP, readable on the network; prefer scheme https"

OBSERVE_SECRET_PREFIX = "observe-target-"  # a target's credential is the secret ``observe-target-<id>``


def observe_secret_name(target_id: str) -> str:
    """Return the secret store name of an observe target's credential."""
    return f"{OBSERVE_SECRET_PREFIX}{target_id}"


class ObserveTarget(_Group):
    """One host the Observe stack's Prometheus scrapes: a ``node`` exporter or a Proxmox VE API (``pve``).

    The model is flat; the ``kind`` decides which fields apply and the validator refuses the other kind's
    fields at anything but their defaults. Its credential (a basic-auth password, a bearer token or the PVE API
    token value) lives in ``secrets/observe-target-<id>``, never in settings.
    """

    id: str  # the slug of the scrape job, file names and secret name; settings' site slug rules
    kind: Literal["node", "pve"]
    address: str  # host[:port]; stored with the kind's default port added
    name: str | None = None  # what an operator reads; plain text, never a URL
    enabled: bool = True
    host: str | None = None  # the ``host`` label; unset means the id
    role: str | None = None  # an optional ``role`` label (such as ``hypervisor``)
    site: str | None = None  # an optional ``site`` label
    interval_s: int | None = Field(None, ge=15, le=3600)  # unset: the group's ``scrape_interval_s``
    alerts: bool = True  # off: the target's series carry ``hull_alert="off"`` and the observe rules skip them
    # node only
    scheme: Literal["http", "https"] = "http"
    tls_verify: bool = True
    metrics_path: str = "/metrics"  # a reverse proxy may need ``/node/<host>/metrics``
    auth: Literal["none", "basic", "bearer"] = "none"
    auth_user: str | None = None  # the basic-auth user; the password is the secret
    # pve only
    pve_user: str | None = None  # ``user@realm`` of the API token
    pve_key_name: str | None = None  # the API token id ("Token ID" in Proxmox); its value is the secret. Not
    # called pve_token_name: response models keep "token" out of field names (tests/unit/test_api_models.py).
    verify_ssl: bool = True

    @field_validator("address")
    @classmethod
    def _address(cls, v: str, info: ValidationInfo) -> str:
        kind = info.data.get("kind")
        if kind is None:
            return v  # the kind failed its own validation; that error is the one reported
        return _observe_address(v, kind)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip().lower()
        if not _SITE_ID.fullmatch(v):
            raise ValueError("must be 1-32 lowercase letters, digits or interior hyphens")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError("must be 1-64 characters")
        if any(ch < " " or ch == "\x7f" for ch in v):
            raise ValueError("must not contain control characters")
        return v

    @field_validator("host", "role", "site")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        if v is not None and not _OBSERVE_LABEL.fullmatch(v):
            raise ValueError("must be 1-63 letters, digits, dots, underscores or hyphens")
        return v

    @field_validator("metrics_path")
    @classmethod
    def _path(cls, v: str) -> str:
        if not _OBSERVE_PATH.fullmatch(v) or "//" in v or "/../" in f"{v}/" or "/./" in f"{v}/":
            raise ValueError("must be an absolute URL path of letters, digits and . _ ~ / -")
        return v

    @field_validator("auth_user")
    @classmethod
    def _user(cls, v: str | None) -> str | None:
        if v is not None and not _OBSERVE_USER.fullmatch(v):
            raise ValueError("must be 1-64 letters, digits or . _ @ -")
        return v

    @field_validator("pve_user")
    @classmethod
    def _pve_user(cls, v: str | None) -> str | None:
        if v is not None and not _PVE_USER.fullmatch(v):
            raise ValueError("must be a PVE user id such as monitor@pve")
        return v

    @field_validator("pve_key_name")
    @classmethod
    def _pve_token(cls, v: str | None) -> str | None:
        if v is not None and not _PVE_TOKEN.fullmatch(v):
            raise ValueError("must be a PVE API token id: a letter, then letters, digits or . _ -")
        return v

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "node":
            if self.pve_user is not None or self.pve_key_name is not None or not self.verify_ssl:
                raise ValueError("pve_user, pve_key_name and verify_ssl are for a pve target")
            if (self.auth == "basic") != (self.auth_user is not None):
                raise ValueError("auth_user is needed by basic auth, and only by it")
        else:
            if (self.scheme != "http" or not self.tls_verify or self.metrics_path != "/metrics"
                    or self.auth != "none" or self.auth_user is not None):
                raise ValueError("scheme, tls_verify, metrics_path, auth and auth_user are for a node target")
            if self.pve_user is None or self.pve_key_name is None:
                raise ValueError("a pve target needs pve_user and pve_key_name")
        return self

    @property
    def needs_secret(self) -> bool:
        """Whether the target is scraped with a credential (``secrets/observe-target-<id>``)."""
        return self.kind == "pve" or self.auth != "none"

    @property
    def credential_over_http(self) -> bool:
        """Whether a ``node`` target sends its basic or bearer credential over plain HTTP (allowed, but warned about)."""
        return self.kind == "node" and self.scheme == "http" and self.auth != "none"
