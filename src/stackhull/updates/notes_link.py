"""Fill an app manifest's ``update.release_notes`` URL template for one release.

Shared by the panel offer (``api.routers.updates.release_notes_url``) and the ``update_applied``
notification: the template names a ``{tag}`` and/or ``{version}`` placeholder and the values are
percent-encoded into it. The manifest validator has already accepted the template; this module keeps the
substitution in one place so the link an operator sees in a mail is exactly the one the panel shows.
"""

from __future__ import annotations

from urllib.parse import quote

from stackhull.updates import versions


def fill(template: str | None, tag: str | None, version: str | None) -> str | None:
    """Return ``template`` with ``{tag}`` and ``{version}`` filled in, or ``None``.

    ``None`` when there is no template, it is not https, or it needs a value this release does not have:
    a half-filled URL is never produced.
    """
    if not template or not template.startswith("https://"):
        return None
    values = {"tag": tag, "version": version}
    if any(f"{{{k}}}" in template and not v for k, v in values.items()):
        return None
    out = template
    for k, v in values.items():
        out = out.replace(f"{{{k}}}", quote(v or "", safe=""))
    return out


def version_text(tag: str, scheme: str, series: str) -> str | None:
    """Return the numeric version of an image tag (``v0.2.21`` -> ``0.2.21``) as the offers show it, or ``None``."""
    parsed = versions.parse(tag, scheme, series)
    return ".".join(map(str, parsed.parts)) if parsed is not None else None
