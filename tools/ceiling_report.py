"""Report the tested update ceiling of every bundled container (WP-349d).

A maintainer-side tool: read-only, offline by default (registry data only, no Docker and
no network), never imported by the package and never shipped in the wheel. Run it
with ``PYTHONPATH=./src python tools/ceiling_report.py`` (``--json`` for machine
output, ``--root DIR`` to read a partial catalog such as a test fixture).

``--upstream`` also asks each image's registry, without a login, for its tags and prints a
Markdown table of the newest release against the pin and the ceiling. An upstream that does not
answer is a line in that table, never a failure: the exit code stays 0.

Per app, generation and container it shows the pinned tag, the manifest's
``update.ceiling`` or its ``ceiling_exempt`` reason, whether the pin sits inside
the ceiling, and the untested window the manifest exposes: the releases above
the ceiling and below the nearest known-break block (or the whole range above
the ceiling when no block is written).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from stackhull.apps.registry import Registry
from stackhull.updates import versions


@dataclass(frozen=True)
class Row:
    """One container's ceiling state, as printed by the report."""

    app: str
    generation: int
    container: str
    pin: str
    scheme: str | None
    ceiling: str | None
    ceiling_exempt: str | None
    pin_within_ceiling: bool | None
    untested_window: str | None
    release_notes: str | None
    notes: str | None


def report(registry: Any) -> list[Row]:
    """Return one row per app, generation and container, sorted by app and generation."""
    rows: list[Row] = []
    for app in registry.all():
        for generation in registry.generations_of(app.id):
            manifest = registry.get_generation(app.id, generation)
            for key in sorted(manifest.all_containers, key=lambda k: (k != "main", k)):
                rows.append(_row(manifest.id, generation, key, manifest.all_containers[key]))
    return rows


def _row(app_id: str, generation: int, key: str, spec: Any) -> Row:
    """Build the row of one container; a container without an ``update:`` block is un-gated."""
    update = spec.update
    if update is None:
        return Row(app_id, generation, key, spec.tag, None, None, None, None, None, None, None)
    ceiling = versions.parse_ceiling(update.ceiling, update.scheme) if update.ceiling else None
    notes = update.notes.repo if update.notes is not None else None
    return Row(
        app=app_id,
        generation=generation,
        container=key,
        pin=spec.tag,
        scheme=update.scheme,
        ceiling=update.ceiling,
        ceiling_exempt=update.ceiling_exempt,
        pin_within_ceiling=_pin_within_ceiling(spec, ceiling),
        untested_window=_untested_window(update, ceiling),
        release_notes=update.release_notes,
        notes=notes,
    )


def _pin_parts(spec: Any) -> tuple[int, ...] | None:
    """Return the pin's numeric parts, parsed under its scheme or from its leading numbers (a floating ``14``)."""
    parsed = versions.parse(spec.tag, spec.update.scheme, spec.update.series)
    if parsed is not None:
        return parsed.parts
    match = re.match(r"v?(\d+(?:\.\d+)*)", spec.tag)
    return tuple(int(p) for p in match[1].split(".")) if match else None


def _pin_within_ceiling(spec: Any, ceiling: tuple[int, ...] | None) -> bool | None:
    """Return whether the pin sits inside the ceiling; ``None`` when there is no ceiling to compare with."""
    if ceiling is None:
        return None
    parts = _pin_parts(spec)
    return parts is not None and versions.within_ceiling(versions.Version(parts, 0, spec.tag), ceiling)


def _untested_window(update: Any, ceiling: tuple[int, ...] | None) -> str | None:
    """Describe the releases above the ceiling and below the nearest block, or ``None`` without a ceiling."""
    if ceiling is None:
        return None
    above: list[tuple[tuple[tuple[int, ...], int], str]] = []
    for block in update.blocks:
        bound = versions.parse_bound(block.from_below, update.scheme)
        # the engine compares only the ceiling's first n parts (versions.within_ceiling): a bound that merely
        # extends the prefix (ceiling 1.2, bound 1.2.5) is inside the ceiling, not an upper edge of the window
        if bound is not None and not versions.within_ceiling(bound, ceiling):
            above.append((bound.key, block.from_below))
    ceiling_text = update.ceiling
    if not above:
        return f"above {ceiling_text}"
    return f"above {ceiling_text} and below {min(above)[1]}"


@dataclass(frozen=True)
class Upstream:
    """One container's pin against the newest release its registry lists."""

    app: str
    generation: int
    container: str
    pin: str
    ceiling: str | None
    newest: str | None  # the newest release above the pin, whatever the ceiling
    inside: str | None  # the newest one above the pin that the ceiling allows
    state: str


def upstream(registry: Any, list_tags: Callable[[str], Any]) -> list[Upstream]:
    """Return one row per container, sorted like ``report``; ``list_tags`` is asked once per image.

    Whatever ``list_tags`` raises becomes the state of that image's rows, so one upstream never hides the others.
    """
    seen: dict[str, tuple[list[str], str]] = {}
    out: list[Upstream] = []
    for app in registry.all():
        for generation in registry.generations_of(app.id):
            containers = registry.get_generation(app.id, generation).all_containers
            for key in sorted(containers, key=lambda k: (k != "main", k)):
                spec = containers[key]
                if spec.update is not None and spec.image not in seen:
                    seen[spec.image] = _tags(list_tags, spec.image)
                out.append(_against(app.id, generation, key, spec, *seen.get(spec.image, ([], ""))))
    return out


def _tags(list_tags: Callable[[str], Any], image: str) -> tuple[list[str], str]:
    """Return the image's tags and what is wrong with the answer (empty when nothing is)."""
    try:
        found = list_tags(image)
        return list(found.tags), "the tag list was cut short" if found.truncated else ""
    except Exception as exc:  # a registry that is down, slow or answers nonsense
        return [], f"no answer ({getattr(exc, 'kind', type(exc).__name__)})"


def _against(app_id: str, generation: int, key: str, spec: Any, tags: list[str], problem: str) -> Upstream:
    update = spec.update
    if update is None:
        return Upstream(app_id, generation, key, spec.tag, None, None, None, "no version rule")
    parts = _pin_parts(spec)
    current = versions.parse(spec.tag, update.scheme, update.series) or (versions.Version(parts, 0, spec.tag) if parts else None)
    ceiling = versions.parse_ceiling(update.ceiling, update.scheme) if update.ceiling else None
    if current is None:
        return Upstream(app_id, generation, key, spec.tag, update.ceiling, None, None, "the pin is not a version")
    best = versions.newest(tags, current, update.scheme, update.series, update.min_parts)
    allowed = [t for t in tags if (v := versions.parse(t, update.scheme, update.series)) is not None
               and (ceiling is None or versions.within_ceiling(v, ceiling))]  # fmt: skip
    inside = versions.newest(allowed, current, update.scheme, update.series, update.min_parts)
    if best is None:
        state = problem or "current"
    else:
        state = "newer release" if best == inside else "newer release above the ceiling"
        state += f"; {problem}" if problem else ""
    return Upstream(app_id, generation, key, spec.tag, update.ceiling, best.tag if best else None,
                    inside.tag if inside else None, state)  # fmt: skip


def render_upstream(rows: list[Upstream]) -> str:
    """Render the rows as Markdown, what needs a look first; a tag comes from outside, so odd characters go."""
    def cell(value: Any) -> str:
        return re.sub(r"[^\w .,:;()+/-]", "?", str(value)) if value is not None else "-"

    quiet = ("current", "no version rule")
    newer = sum(row.newest is not None for row in rows)
    silent = sum(row.state.startswith("no answer") for row in rows)
    head = ("app", "generation", "container", "pin", "ceiling", "newest inside the ceiling", "newest", "state")
    body = [(r.app, r.generation, r.container, r.pin, r.ceiling, r.inside, r.newest, r.state)
            for r in sorted(rows, key=lambda r: r.state in quiet)]  # fmt: skip
    lines = ["# App packs against their upstream", "",
             f"{len(rows)} containers: {newer} with a newer release, {silent} whose registry did not answer.", "",
             "| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]  # fmt: skip
    return "\n".join([*lines, *("| " + " | ".join(cell(c) for c in line) + " |" for line in body)])


def _registry_tags() -> Callable[[str], Any]:
    """Return the lookup of the package's own registry client, with default settings and no login."""
    from stackhull.core.settings import Settings
    from stackhull.docker.registry_client import RegistryClient

    return RegistryClient(Settings(), None).list_tags  # type: ignore[arg-type]  # no entry, so never asked


def render_table(rows: list[Row]) -> str:
    """Render the rows as an aligned plain-text table (exempt reasons are truncated to 60 characters)."""
    header = ("app", "gen", "container", "pin", "ceiling", "pin<=ceiling", "untested window")
    body = [
        [
            row.app,
            str(row.generation),
            row.container,
            row.pin,
            _ceiling_text(row),
            "-" if row.pin_within_ceiling is None else ("yes" if row.pin_within_ceiling else "NO"),
            row.untested_window or "-",
        ]
        for row in rows
    ]
    widths = [max(len(line[i]) for line in (header, *body)) for i in range(len(header))]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(line)).rstrip() for line in (header, *body)]
    return "\n".join(lines)


def _ceiling_text(row: Row) -> str:
    """Return the ceiling column: the prefix, the truncated exemption reason, or ``-``."""
    if row.ceiling_exempt is not None:
        reason = row.ceiling_exempt
        return f"exempt: {reason[:57]}..." if len(reason) > 60 else f"exempt: {reason}"
    return row.ceiling or "-"


def render_json(rows: list[Row]) -> str:
    """Render the rows as a JSON array, with the full exemption reasons and notes sources."""
    return json.dumps([asdict(row) for row in rows], indent=2)


def main(argv: list[str] | None = None, registry: Any = None, list_tags: Callable[[str], Any] | None = None) -> int:
    """Load the registry and print the report; exit 2 with a clear message when the registry cannot load."""
    parser = argparse.ArgumentParser(description="Report each bundled container's tested update ceiling.")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--root", metavar="DIR", help="load app manifests from DIR (default: the packaged catalog)")
    parser.add_argument("--upstream", action="store_true", help="ask the registries for the newest releases (Markdown)")
    args = parser.parse_args(argv)
    if registry is None:
        try:
            registry = Registry.load(Path(args.root) if args.root else None)
        except (ValueError, OSError) as exc:  # RegistryError is a ValueError; a non-UTF-8 app.yml is too
            print(f"ceiling report: cannot load the app registry: {exc}", file=sys.stderr)
            return 2
    if args.upstream:
        found = upstream(registry, list_tags or _registry_tags())
        print(json.dumps([asdict(row) for row in found], indent=2) if args.json else render_upstream(found))
        return 0
    rows = report(registry)
    print(render_json(rows) if args.json else render_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
