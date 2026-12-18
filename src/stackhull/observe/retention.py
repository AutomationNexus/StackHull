"""The retention text of the Observe stack's ``prometheus.yml`` and ``loki.yml``.

Neither program takes its retention from an environment variable StackHull could set, and an app's ``command`` is
not templated, so the retention lives in the config file each one reads at start. Both install templates read it from
the ``observe`` template context (``render.files.observe_context``, built from ``observe.retention`` and the federation
role). These functions render the same template with the same context, so the observe sync and an install or
re-render write the same bytes for the same settings: the files are render output, never hook-owned, and a build
that does not know this context (a rollback) renders its own template over them. At the defaults (15 days of
metrics, 14 of logs: ``core.settings.RETENTION_DEFAULTS``) they read 15d and 336h, the values the templates
held before the context existed.
"""

from __future__ import annotations

from typing import Any

from stackhull.core.settings import RETENTION_DAYS_MAX, RETENTION_DEFAULTS
from stackhull.render.files import load_templates, observe_context, render_files

PROMETHEUS_APP, PROMETHEUS_FILE = "prometheus", "prometheus.yml"
LOKI_APP, LOKI_FILE = "loki", "loki.yml"


class RetentionTemplateError(RuntimeError):
    """The install template is missing, or asked for something this render does not give it."""


def _template(app_id: str, name: str, metrics: int, logs: int) -> str:
    """Render one install template exactly as an install does (this template reads no secret)."""
    # only this file: a sibling template may read a secret (Prometheus' web.yml), which this render never resolves
    templates = load_templates(app_id)
    if name not in templates:
        raise RetentionTemplateError(f"the {app_id} bundle has no {name} template")
    context = {"app": {"id": app_id}, "observe": observe_context(metrics, logs)}
    rendered = render_files({name: templates[name]}, context, _no_secret)
    return rendered[name].decode("utf-8")


def _no_secret(name: str) -> Any:
    raise RetentionTemplateError(f"the template asked for a secret: {name!r}")


def _days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or not 0 < days <= RETENTION_DAYS_MAX:
        raise ValueError(f"retention days must be 1-{RETENTION_DAYS_MAX}")
    return days


def prometheus_config(days: int) -> str:
    """Return ``prometheus.yml`` keeping ``days`` days of metrics (``storage.tsdb.retention.time``)."""
    return _template(PROMETHEUS_APP, PROMETHEUS_FILE, _days(days), RETENTION_DEFAULTS["logs"])


def loki_config(days: int) -> str:
    """Return ``loki.yml`` keeping ``days`` days of logs (``limits_config.retention_period``, in hours)."""
    return _template(LOKI_APP, LOKI_FILE, RETENTION_DEFAULTS["metrics"], _days(days))


def configs(settings: Any) -> dict[str, str]:
    """Return ``{app_id: config text}`` for the retention ``settings`` give this host (its federation role)."""
    metrics, logs = settings.observe.retention(settings.federation.role)
    return {PROMETHEUS_APP: prometheus_config(metrics), LOKI_APP: loki_config(logs)}
