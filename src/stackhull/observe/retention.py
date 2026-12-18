"""The retention text of the Observe stack's ``prometheus.yml`` and ``loki.yml``.

Neither program takes its retention from an environment variable StackHull could set, and an app's ``command`` is
not templated, so the retention lives in the config file each one reads at start. These functions return that
file: the app's own install template, rendered exactly as an install renders it, with only the retention changed.
At the defaults (15 days of metrics, 14 of logs: ``core.settings.RETENTION_DEFAULTS``) the bytes are the install
template's, so a host that never sets retention is never rewritten or restarted.

Each function finds its retention line in the template by an exact anchor and raises ``RetentionTemplateError``
when the template no longer has it exactly once (a template edit must update the anchor, and the tests say so).
"""

from __future__ import annotations

from typing import Any

from stackhull.core.settings import RETENTION_DAYS_MAX, RETENTION_DEFAULTS
from stackhull.render.files import load_templates, render_files

PROMETHEUS_APP, PROMETHEUS_FILE = "prometheus", "prometheus.yml"
LOKI_APP, LOKI_FILE = "loki", "loki.yml"
_PROM_ANCHOR = "    retention:\n      time: {days}d\n"
_LOKI_ANCHOR = "  retention_period: {hours}h\n"
_LOKI_HEADER = "{days} days of retention."


class RetentionTemplateError(RuntimeError):
    """The install template no longer holds the retention line this module rewrites."""


def _template(app_id: str, name: str) -> str:
    """Render one install template exactly as an install does (this template reads no context and no secret)."""
    # only this file: a sibling template may read a secret (Prometheus' web.yml), which this render never resolves
    templates = load_templates(app_id)
    if name not in templates:
        raise RetentionTemplateError(f"the {app_id} bundle has no {name} template")
    rendered = render_files({name: templates[name]}, {"app": {"id": app_id}}, _no_secret)
    return rendered[name].decode("utf-8")


def _no_secret(name: str) -> Any:
    raise RetentionTemplateError(f"the template asked for a secret: {name!r}")


def _days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or not 0 < days <= RETENTION_DAYS_MAX:
        raise ValueError(f"retention days must be 1-{RETENTION_DAYS_MAX}")
    return days


def _swap(text: str, old: str, new: str, what: str) -> str:
    if text.count(old) != 1:
        raise RetentionTemplateError(f"the {what} template does not hold its retention line exactly once")
    return text.replace(old, new)


def prometheus_config(days: int) -> str:
    """Return ``prometheus.yml`` keeping ``days`` days of metrics (``storage.tsdb.retention.time``)."""
    default = RETENTION_DEFAULTS["metrics"]
    return _swap(_template(PROMETHEUS_APP, PROMETHEUS_FILE), _PROM_ANCHOR.format(days=default),
                 _PROM_ANCHOR.format(days=_days(days)), PROMETHEUS_APP)  # fmt: skip


def loki_config(days: int) -> str:
    """Return ``loki.yml`` keeping ``days`` days of logs (``limits_config.retention_period``, in hours)."""
    default = RETENTION_DEFAULTS["logs"]
    days = _days(days)
    text = _swap(_template(LOKI_APP, LOKI_FILE), _LOKI_ANCHOR.format(hours=default * 24),
                 _LOKI_ANCHOR.format(hours=days * 24), LOKI_APP)  # fmt: skip
    return _swap(text, _LOKI_HEADER.format(days=default), _LOKI_HEADER.format(days=days), LOKI_APP)


def configs(settings: Any) -> dict[str, str]:
    """Return ``{app_id: config text}`` for the retention ``settings`` give this host (its federation role)."""
    metrics, logs = settings.observe.retention(settings.federation.role)
    return {PROMETHEUS_APP: prometheus_config(metrics), LOKI_APP: loki_config(logs)}
