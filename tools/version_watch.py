"""List the pinned versions that a published security advisory covers, and the age of the pinned tools.

A maintainer-side tool: never imported by the package and never shipped in the wheel. The weekly
workflow runs it with ``PYTHONPATH=./src python tools/version_watch.py``; it prints Markdown.

For every bundled container whose program has a public GitHub repository it asks that repository for
its published advisories and compares their version ranges with the pin. The exit code is 1 when a
critical or high advisory with a named fixed version covers a pin and ``tools/accepted_advisories.toml``
does not accept it, because only a red scheduled run sends a mail. Exit code 3 means the answer is not
complete: a repository could not be asked, or its list was cut short or held an entry without a readable
id. It goes before 1, and the findings are printed all the same. Exit code 2 means the tool could not do
its work: the app catalog does not load, or the accepted list is not valid.

Everything else is counted and stays green: other findings, a program that publishes no advisories, and
a range or a fixed version that cannot be read. An old generation of an app, kept so that an existing
installation can upgrade, is counted and not compared: its way out is the upgrade, not another pin.

``--summary`` prints numbers only, without the name of an app or an advisory: the summary and the log
of a run in a public repository are public.

``GITHUB_TOKEN`` or ``GH_TOKEN`` in the environment raises GitHub's request limit; it is sent to
``api.github.com`` only.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from stackhull.apps.registry import Registry
from stackhull.updates import versions

ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = Path(__file__).with_name("accepted_advisories.toml")
LOCK = "src/stackhull/updates/requirements.lock"
LOCK_MAX_DAYS = 31

API = "https://api.github.com"
PYTHON_LINES = "https://peps.python.org/api/release-cycle.json"
ANSWER_MAX = 16 << 20
PAGES_MAX = 10
RETRY_AFTER = 5  # seconds; one short break in the network is not worth a mail

SEVERITIES = ("critical", "high", "medium", "low")
RED = ("critical", "high")

# Images StackHull builds from another project's release; a fourth number counts StackHull's own builds.
OWN_IMAGES = "ghcr.io/automationnexus/"

# The program's own repository where the manifest names none, or names the one that only packs the image.
SOURCES = {
    "docker.io/apache/tika": "apache/tika",
    "docker.io/gotenberg/gotenberg": "gotenberg/gotenberg",
    "docker.io/library/redis": "redis/redis",
    "docker.io/valkey/valkey": "valkey-io/valkey",
    "ghcr.io/cross-seed/cross-seed": "cross-seed/cross-seed",
    "ghcr.io/hotio/whisparr": "Whisparr/Whisparr",
    "ghcr.io/immich-app/immich-machine-learning": "immich-app/immich",
    "godver3/clyde": "godver3/clyde",
    "lscr.io/linuxserver/bazarr": "morpheus65535/bazarr",
    "lscr.io/linuxserver/code-server": "coder/code-server",
    "lscr.io/linuxserver/heimdall": "linuxserver/Heimdall",
    "lscr.io/linuxserver/lidarr": "Lidarr/Lidarr",
    "lscr.io/linuxserver/prowlarr": "Prowlarr/Prowlarr",
    "lscr.io/linuxserver/qbittorrent": "qbittorrent/qBittorrent",
    "lscr.io/linuxserver/radarr": "Radarr/Radarr",
    "lscr.io/linuxserver/sabnzbd": "sabnzbd/sabnzbd",
    "lscr.io/linuxserver/sonarr": "Sonarr/Sonarr",
    "lscr.io/linuxserver/tautulli": "Tautulli/Tautulli",
    "stalwartlabs/stalwart": "stalwartlabs/stalwart",
}
NO_SOURCE = {
    "ghcr.io/immich-app/postgres": "PostgreSQL publishes its advisories outside GitHub",
    "lscr.io/linuxserver/chrome": "Chrome publishes its advisories outside GitHub",
    "lscr.io/linuxserver/firefox": "Firefox publishes its advisories outside GitHub",
    "lscr.io/linuxserver/plex": "Plex has no public repository",
}


# --- version ranges -------------------------------------------------------------------------------

Parts = tuple[int, ...]


_GHSA = re.compile(r"GHSA(-[0-9a-z]{4}){3}")


class Unreadable(ValueError):
    """A range or a version in a form this tool does not know."""


@dataclass(frozen=True)
class Bound:
    """One side of a range, or an exact version (``op`` is ``=``)."""

    op: str
    parts: Parts
    pre: bool  # a pre-release sorts just below its release

    def holds(self, pin: Parts) -> bool | None:
        """Return whether the pin satisfies the bound; ``None`` when the bound is too short to tell.

        ``<= 2.18`` can mean 2.18.0 or all of 2.18, so it says nothing about 2.18.5.
        """
        longer = len(pin) > len(self.parts) and pin[: len(self.parts)] == self.parts and any(pin[len(self.parts) :])
        if longer and not self.pre and self.op in ("<=", "=", ">"):
            return None
        size = max(len(pin), len(self.parts))
        left, right = (_pad(pin, size), 1), (_pad(self.parts, size), 0 if self.pre else 1)
        return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right, "=": left == right}[self.op]


def _pad(parts: Parts, size: int) -> Parts:
    return parts + (0,) * (size - len(parts))


_VERSION = re.compile(r"v?(\d+(?:\.\d+)*)(?:[-._]?(alpha|beta|rc|dev|ea|pre|preview|nightly|a|b)[-._]?\d*(?:\.\d+)*)?"
                      r"(?:\+(?:security-?(\d+)|[0-9a-z.-]+))?", re.I)  # fmt: skip
_TOKEN = re.compile(r"\s*(?:(\|\|)|([<>]=?|==?)?\s*([^\s,<>=|&]+)|,|&&)")
_CLOSED = re.compile(r"\s*([^\s,<>=|]+)\s+-\s+([^\s,<>=|]+)\s*")


def _version(text: str) -> tuple[Parts, bool]:
    match = _VERSION.fullmatch(text)
    if match is None:
        raise Unreadable(text)
    parts = tuple(int(p) for p in match[1].split("."))
    # 1.2.3+security-01 is a fix on top of 1.2.3; any other build of 1.2.3 is 1.2.3
    return (_pad(parts, 3) + (int(match[3]),) if match[3] else parts), match[2] is not None


def parse_range(text: str) -> list[list[Bound]]:
    """Return the range as alternatives of bounds that hold together; ``[[]]`` is every version.

    Advisories are written by hand: commas and spaces both join, and several ranges follow each other
    without a sign between them. Raise ``Unreadable`` rather than guess.
    """
    if text.strip().lower() in ("*", "all", "all versions"):
        return [[]]
    if closed := _CLOSED.fullmatch(text):
        return [[Bound(">=", *_version(closed[1])), Bound("<=", *_version(closed[2]))]]
    groups: list[list[Bound]] = [[]]
    at = 0
    text = text.strip()
    while at < len(text):
        match = _TOKEN.match(text, at)
        if match is None:
            raise Unreadable(text)
        at = match.end()
        if match[1]:
            groups.append([])
        elif match[3]:
            _add(groups, Bound((match[2] or "=").replace("==", "="), *_version(match[3])), text)
    groups = [group for group in groups if group]
    if not groups:
        raise Unreadable(text)
    return groups


def _add(groups: list[list[Bound]], bound: Bound, text: str) -> None:
    """Put the bound into the last alternative, or start the next one where the text clearly does."""
    last = groups[-1]
    if not last:
        last.append(bound)
    elif bound.op == "=" or last[-1].op == "=":
        groups.append([bound])
    elif bound.op.startswith("<"):
        if any(b.op.startswith("<") for b in last):
            raise Unreadable(text)  # "< 9.1, < 8.5" names two release lines, but not where one ends
        last.append(bound)
    else:
        upper = next((b for b in last if b.op.startswith("<")), None)
        if upper is None:
            raise Unreadable(text)
        size = max(len(bound.parts), len(upper.parts))
        if len(last) == 1 and _pad(bound.parts, size) < _pad(upper.parts, size):
            last.append(bound)  # "< 2.0, >= 1.0": one range, upper side first
        else:
            groups.append([bound])


def affected(pin: Parts, text: str, patched: str) -> bool | None:
    """Return whether the pin lies in an advisory's range; ``None`` when that cannot be told.

    The fixed versions count only where the range names no upper end or cannot be read: a clear range wins.
    """
    fixed = _is_patched(pin, patched)
    unsure = False if fixed else None
    try:
        groups = parse_range(text)
    except Unreadable:
        return unsure
    verdict: bool | None = False
    for group in groups:
        held = [bound.holds(pin) for bound in group]
        if False in held:
            continue
        ends = any(b.op != ">" and b.op != ">=" for b in group)
        if None not in held and (ends or fixed is False):
            return True
        verdict = unsure
    return verdict


def _fixed(text: str) -> tuple[list[Parts], bool]:
    """Return the versions an advisory names as fixed, and whether a word with a digit stayed unread."""
    fixed: list[Parts] = []
    unread = False
    for word in re.split(r"[\s,;]+|\band\b", text):
        bare = word.removesuffix(".").strip("()[]`'\"").lstrip(">=^~\u2265")
        try:
            fixed.append(_version(bare[:-1] if bare.endswith((".", "+")) else bare)[0])
        except Unreadable:
            unread = unread or re.search(r"\d", bare) is not None
    return fixed, unread


def fixed_versions(text: str) -> list[Parts]:
    """Return the versions an advisory names as fixed; words such as ``TBD`` or ``7.4.X`` name none."""
    return _fixed(text)[0]


def _is_patched(pin: Parts, text: str) -> bool | None:
    """Return whether the pin is at or above the newest fixed version, or a fixed one of its own x.y line.

    ``None`` when a word such as ``3.x`` could name a fixed version that this tool cannot read.
    """
    fixed, unread = _fixed(text)
    size = max(len(p) for p in [pin, *fixed])
    ours = _pad(pin, size)
    if any(len(p) > 2 and p[:2] == pin[:2] and ours >= _pad(p, size) for p in fixed):
        return True
    if unread:
        return None
    return bool(fixed) and ours >= max(_pad(p, size) for p in fixed)


# --- pins against advisories ----------------------------------------------------------------------


@dataclass(frozen=True)
class Pin:
    """One bundled container; ``parts`` is ``None`` for a pin that is not a full version."""

    app: str
    generation: int
    container: str
    image: str
    tag: str
    repo: str | None
    parts: Parts | None
    old: bool = False  # a generation below the app's newest: kept for the upgrade, never installed anew


@dataclass(frozen=True)
class Hit:
    """An advisory whose range holds the pin."""

    pin: Pin
    advisory: str
    severity: str
    affected: str
    patched: str

    @property
    def red(self) -> bool:
        """Whether the finding asks for work now: it is serious, and there is a version to move to."""
        return self.severity in RED and bool(fixed_versions(self.patched))


@dataclass(frozen=True)
class Accepted:
    """An advisory a maintainer looked at and accepts for one app, up to and including a day."""

    advisory: str
    app: str
    reason: str
    until: date


# why a pin, or a part of its advisories, was not judged
FAILED, NONE, UNKNOWN, UNREAD = "failed", "none", "unknown", "unread"


@dataclass
class Findings:
    """What the advisories say about the pins."""

    hits: list[Hit] = field(default_factory=list)
    accepted: list[tuple[Hit, Accepted]] = field(default_factory=list)
    unchecked: list[tuple[Pin, str, str]] = field(default_factory=list)  # what, one of WHY, why in words
    failed: dict[str, str] = field(default_factory=dict)  # repository without a complete answer, why
    asked: int = 0
    unused: list[Accepted] = field(default_factory=list)
    expired: list[Accepted] = field(default_factory=list)
    old: list[Pin] = field(default_factory=list)
    pins: int = 0
    judged: int = 0

    @property
    def red(self) -> list[Hit]:
        """The findings that turn the run red."""
        return [hit for hit in self.hits if hit.red]

    def not_judged(self, kind: str) -> int:
        """Return the number of pins with an entry of this kind."""
        return len({pin for pin, why, _ in self.unchecked if why == kind})


def source_of(image: str, spec: Any) -> str | None:
    """Return the ``owner/repo`` of the program in the image, or ``None`` when it is not known."""
    if image in SOURCES:
        return SOURCES[image]
    notes = spec.update.notes.repo if spec.update is not None and spec.update.notes is not None else None
    return None if image in NO_SOURCE or (notes or "").startswith("linuxserver/docker-") else notes


def pin_parts(spec: Any) -> Parts | None:
    """Return the numbers of a pinned version, without a build date; ``None`` for a floating or named tag."""
    update = spec.update
    parsed = versions.parse(spec.tag, update.scheme, update.series) if update is not None else None
    if parsed is not None:
        parts = parsed.parts
    else:
        match = re.fullmatch(r"(?:v\d+-)?v?(\d+(?:\.\d+)+)(?:-.*)?", spec.tag)  # v2-2.3.0: release line 2
        if match is None:
            return None
        parts = tuple(int(p) for p in match[1].split("."))
    if security := re.search(r"-security-?(\d+)$", spec.tag):  # an image tag has no "+": 1.2.3-security-01
        return _pad(parts, 3) + (int(security[1]),)
    if getattr(spec, "image", "").startswith(OWN_IMAGES):  # an advisory names the release without that number
        return parts[:3]
    # 12.4.20261026 is release 12.4 built on that day; as a patch number the date would beat every fix
    return parts[:-1] if len(parts) > 2 and parts[-1] >= 20_000_000 else parts


def pins_of(registry: Any) -> list[Pin]:
    """Return every container of every app and generation, in catalog order."""
    out = []
    for app in registry.all():
        generations = registry.generations_of(app.id)
        for generation in generations:
            containers = registry.get_generation(app.id, generation).all_containers
            for key in sorted(containers, key=lambda k: (k != "main", k)):
                spec = containers[key]
                out.append(Pin(app.id, generation, key, spec.image, spec.tag, source_of(spec.image, spec), pin_parts(spec),
                               generation < max(generations)))  # fmt: skip
    return out


def check(pins: list[Pin], advisories: Callable[[str], Any], accepted: list[Accepted], today: date) -> Findings:
    """Compare the pins with the advisories of their repositories; each repository is asked once."""
    valid = [entry for entry in accepted if today <= entry.until]
    current = [pin for pin in pins if not pin.old]
    found = Findings(pins=len(current), old=[pin for pin in pins if pin.old])
    answers: dict[str, list[Any]] = {}
    used: set[Accepted] = set()
    for pin in current:
        if pin.repo is None:
            found.unchecked.append((pin, UNKNOWN, NO_SOURCE.get(pin.image, "no public source repository is known")))
            continue
        if pin.parts is None:
            found.unchecked.append((pin, UNKNOWN, "the pin is not a full version"))
            continue
        if pin.repo not in answers:
            answers[pin.repo], problem = _ask(advisories, pin.repo)
            if problem:
                found.failed[pin.repo] = problem
        items = answers[pin.repo]
        if pin.repo in found.failed:
            found.unchecked.append((pin, FAILED, f"{pin.repo}: {found.failed[pin.repo]}"))
        elif not items:
            found.unchecked.append((pin, NONE, f"{pin.repo}: no published advisories"))
        if not items:
            continue
        found.judged += 1
        for item in items:
            hit, why = _judge(pin, item)
            if why:
                found.unchecked.append((pin, UNREAD, why))
            if hit is None:
                continue
            entry = next((a for a in valid if (a.advisory, a.app) == (hit.advisory, pin.app)), None)
            if entry is None:
                found.hits.append(hit)
            else:
                used.add(entry)
                found.accepted.append((hit, entry))
    found.asked = len(answers)
    unsure = {pin.app for pin, why, _ in found.unchecked if why == FAILED}  # its entries may still be needed
    found.unused = [entry for entry in valid if entry not in used and entry.app not in unsure]
    found.expired = [entry for entry in accepted if entry not in valid]
    return found


def _ask(advisories: Callable[[str], Any], repo: str) -> tuple[list[Any], str]:
    """Return the repository's advisories, and why the answer is not complete (empty when it is)."""
    try:
        items, cut = advisories(repo)
        items = [i for i in items if not (isinstance(i, dict) and i.get("withdrawn_at"))]
    except Exception as exc:  # an API that is down, refuses or answers nonsense, or a repository that is gone
        return [], f"no answer ({_kind(exc)})"
    readable = [i for i in items if isinstance(i, dict) and _GHSA.fullmatch(str(i.get("ghsa_id")))]
    if cut:
        return readable, "the list of advisories was cut short"
    return readable, "an advisory without a readable id" if len(readable) < len(items) else ""


def _kind(exc: Exception) -> str:
    return f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__


def _judge(pin: Pin, item: Any) -> tuple[Hit | None, str]:
    """Return the hit of one advisory on the pin, or why it could not be judged."""
    ghsa = item["ghsa_id"]
    ranges = item.get("vulnerabilities")
    unread: list[str] = []
    hits: list[Hit] = []
    for entry in ranges if isinstance(ranges, list) else []:
        entry = entry if isinstance(entry, dict) else {}
        text, patched = str(entry.get("vulnerable_version_range") or ""), str(entry.get("patched_versions") or "")
        verdict = affected(pin.parts or (), text, patched)
        if verdict:
            severity = item.get("severity")
            hits.append(Hit(pin, ghsa, severity if severity in SEVERITIES else "unknown", text, patched))
        elif verdict is None:
            unread.append(f"{text or 'none given'}, fixed in {patched or 'none given'}")
    if hits:  # one advisory can name several ranges: the one that asks for work counts
        return next((hit for hit in hits if hit.red), hits[0]), ""
    if unread or not ranges:
        return None, f"{ghsa}: the affected range or the fixed version cannot be read ({'; '.join(unread) or 'none given'})"
    return None, ""


def load_accepted(path: Path) -> list[Accepted]:
    """Read the accepted list; raise ``ValueError`` when an entry is incomplete, so a typo is not silent."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = data.pop("accepted", [])
    if data or not isinstance(entries, list):
        raise ValueError("only [[accepted]] entries are allowed")
    out = []
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or set(entry) != {"advisory", "app", "reason", "until"}:
            raise ValueError(f"entry {number} needs exactly advisory, app, reason and until")
        texts = [entry[key] for key in ("advisory", "app", "reason")]
        if not all(isinstance(t, str) and t.strip() for t in texts) or type(entry["until"]) is not date:
            raise ValueError(f"entry {number}: advisory, app and reason are texts, until is a day such as 2026-01-31")
        out.append(Accepted(*texts, entry["until"]))
    return out


# --- pinned tools ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tool:
    """One line of the table of pinned tools."""

    name: str
    pinned: str
    newest: str
    state: str


def tools(installer: str, get: Callable[[str], Any], lock_day: Callable[[], date], today: date) -> list[Tool]:
    """Return uv, the Python line and the lock file; a lookup that fails is a state, never an error."""
    pinned = dict(re.findall(r'^(UV_VERSION|PYTHON_VERSION|PYTHON_FLOOR)="([\d.]+)"', installer, re.M))
    uv, line, floor = (pinned.get(key, "?") for key in ("UV_VERSION", "PYTHON_VERSION", "PYTHON_FLOOR"))
    return [
        _tool("uv", uv, lambda: _uv(uv, get)),
        _tool("Python", f"{line}, at least {floor}", lambda: _python(line, get, today)),
        _tool("requirements.lock", "-", lambda: _lock(lock_day(), today)),
    ]


def _tool(name: str, pinned: str, look: Callable[[], tuple[str, str]]) -> Tool:
    try:
        newest, state = look()
    except Exception as exc:  # one source that is down never hides the other lines
        newest, state = "-", f"not checked ({_kind(exc)})"
    return Tool(name, pinned, newest, state)


def _uv(pinned: str, get: Callable[[str], Any]) -> tuple[str, str]:
    newest = str(get(f"{API}/repos/astral-sh/uv/releases/latest")["tag_name"])
    return newest, "current" if _version(newest)[0] <= _version(pinned)[0] else "newer release"


def _python(line: str, get: Callable[[str], Any], today: date) -> tuple[str, str]:
    refs = get(f"{API}/repos/python/cpython/git/matching-refs/tags/v{line}.")
    patches = [int(m[1]) for ref in refs if (m := re.fullmatch(rf"refs/tags/v{re.escape(line)}\.(\d+)", ref["ref"]))]
    end = str(get(PYTHON_LINES)[line]["end_of_life"])  # a month or a day: 2028-10
    if not re.fullmatch(r"\d{4}-\d\d(-\d\d)?", end):
        raise Unreadable(end)
    over = end[:7] <= today.isoformat()[:7]
    return f"{line}.{max(patches)}", f"out of support since {end}" if over else f"supported until {end}"


def _lock(day: date, today: date) -> tuple[str, str]:
    age = (today - day).days
    return "-", f"{age} days old" + ("; rebuild it before the next release" if age > LOCK_MAX_DAYS else "")


def _lock_day() -> date:
    """Return the day of the last commit to the lock file; a shallow clone would name the wrong one."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, timeout=60).stdout.strip()

    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ShallowClone
    return datetime.fromisoformat(git("log", "-1", "--format=%cI", "--", LOCK)).astimezone(UTC).date()


class ShallowClone(RuntimeError):
    """The clone lacks the history that dates the lock file."""


# --- GitHub ---------------------------------------------------------------------------------------


class _SameHost(urllib.request.HTTPRedirectHandler):
    """Follow a renamed repository, but never carry the token to another host."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urlsplit(newurl)[:2] != urlsplit(req.full_url)[:2]:
            raise urllib.error.HTTPError(req.full_url, code, "redirect to another host", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Web:
    """Bounded JSON lookups over https; only ``api.github.com`` ever gets the token."""

    def __init__(self, token: str | None, opener: Any = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self._token, self._sleep = token, sleep
        self._opener = opener or urllib.request.build_opener(_SameHost)

    def get(self, url: str) -> Any:
        """Return the JSON of one address."""
        return self._page(url)[0]

    def advisories(self, repo: str) -> tuple[list[Any], bool]:
        """Return a repository's published advisories, and whether the list was cut short."""
        url: str | None = f"{API}/repos/{repo}/security-advisories?per_page=100&state=published"
        out: list[Any] = []
        for _ in range(PAGES_MAX):
            items, url = self._page(url)
            if not isinstance(items, list):
                raise Unreadable("not a list")
            out += items
            if url is None:
                return out, False
        return out, True

    def _page(self, url: str) -> tuple[Any, str | None]:
        """Return one page; what a second try can mend (a network error, a 5xx) is tried once more."""
        try:
            return self._public(url)
        except OSError as exc:  # an HTTPError, a URLError and a TimeoutError are OSErrors
            if isinstance(exc, urllib.error.HTTPError) and exc.code < 500:
                raise
        self._sleep(RETRY_AFTER)
        return self._public(url)

    def _public(self, url: str) -> tuple[Any, str | None]:
        try:
            return self._read(url, self._token)
        except urllib.error.HTTPError as exc:
            # a job token is made for its own repository; what is public is readable without one
            if exc.code not in (401, 403) or not self._token or not url.startswith(API + "/"):
                raise
            return self._read(url, None)

    def _read(self, url: str, token: str | None) -> tuple[Any, str | None]:
        if not url.startswith("https://"):
            raise Unreadable(url)
        headers = {"User-Agent": "version-watch", "Accept": "application/json"}
        if token and url.startswith(API + "/"):
            headers["Authorization"] = f"Bearer {token}"
        with self._opener.open(urllib.request.Request(url, headers=headers), timeout=20) as answer:  # noqa: S310
            body = answer.read(ANSWER_MAX + 1)
            link = re.search(r'<([^>]+)>;\s*rel="next"', answer.headers.get("Link") or "")
        if len(body) > ANSWER_MAX:
            raise Unreadable("answer too large")
        following = link[1] if link and link[1].startswith(API + "/") else None
        return json.loads(body), following


# --- output ---------------------------------------------------------------------------------------


def cell(value: Any) -> str:
    """Make a text from outside harmless in a Markdown table."""
    text = re.sub(r"[^\w .,:;()+/<>=*~^&-]", "?", str(value), flags=re.ASCII)
    return html.escape(text[:120] + ("..." if len(text) > 120 else "")).replace("*", "\\*") or "-"


def _table(head: tuple[str, ...], rows: list[tuple[str, ...]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    return [*lines, *("| " + " | ".join(row) + " |" for row in rows), ""]


def _hit_cells(hit: Hit) -> tuple[str, ...]:
    link = f"[{hit.advisory}](https://github.com/{hit.pin.repo}/security/advisories/{hit.advisory})"
    pin = hit.pin
    return (cell(pin.app), str(pin.generation), cell(pin.container), cell(pin.tag), link, cell(hit.severity),
            cell(hit.affected), cell(hit.patched))  # fmt: skip


def _tool_lines(pinned: list[Tool]) -> list[str]:
    rows = [(cell(t.name), cell(t.pinned), cell(t.newest), cell(t.state)) for t in pinned]
    return ["## Pinned tools", "", *_table(("tool", "pinned", "newest", "state"), rows)]


def render_summary(found: Findings, pinned: list[Tool]) -> str:
    """Render the public form: numbers, and never which app or which advisory."""
    def count(hits: list[Hit], severity: str) -> str:
        return str(sum(hit.severity == severity for hit in hits))

    accepted = [hit for hit, _ in found.accepted]
    rows = [(severity, count(found.hits, severity), count(found.red, severity), count(accepted, severity))
            for severity in (*SEVERITIES, "unknown")]  # fmt: skip
    return "\n".join([
        "# Security advisories against the pinned versions", "",
        *_table(("severity", "open", "of these turn the run red", "accepted"), rows),
        *_count_lines(found),
        "The full table: run `python tools/version_watch.py` in a development checkout.", "",
        *_tool_lines(pinned)])  # fmt: skip


def _count_lines(found: Findings) -> list[str]:
    """Return how complete the answer is, as numbers only: this table is public."""
    return _table(("what was compared", "number"), [(what, str(number)) for what, number in (
        ("repositories asked", found.asked),
        ("of these without a complete answer (turns the run red)", len(found.failed)),
        ("pins", found.pins),
        ("pins compared with at least one advisory", found.judged),
        ("pins with an advisory whose range or fixed version cannot be read", found.not_judged(UNREAD)),
        ("pins of a program without published advisories", found.not_judged(NONE)),
        ("pins that cannot be looked up (no public repository, no full version)", found.not_judged(UNKNOWN)),
        ("pins of an old generation, kept for the upgrade and left out", len(found.old)),
        ("accepted entries past their end date", len(found.expired)),
        ("accepted entries no longer needed", len(found.unused)),
    )])  # fmt: skip


def render(found: Findings, pinned: list[Tool]) -> str:
    """Render the full table for a maintainer, what needs work first."""
    head = ("app", "generation", "container", "pin", "advisory", "severity", "affected", "fixed in")
    lines = ["# Security advisories against the pinned versions", ""]
    rank = (*SEVERITIES, "unknown")
    hits = sorted(found.hits, key=lambda h: (rank.index(h.severity), h.pin.app, h.advisory))
    if red := [h for h in hits if h.red]:
        lines += [f"**{len(red)} findings on {len({h.pin for h in red})} pinned versions turn the weekly run red.** Move "
                  "the pin, or accept the advisory with a reason and an end date in `tools/accepted_advisories.toml`.", "",
                  *_table(head, [_hit_cells(h) for h in red])]  # fmt: skip
    else:
        lines += ["Nothing turns the weekly run red.", ""]
    if rest := [h for h in hits if not h.red]:
        lines += ["## Other findings", "", "Medium, low, or without a named fixed version.", "",
                  *_table(head, [_hit_cells(h) for h in rest])]  # fmt: skip
    lines += _count_lines(found)
    if found.failed:
        lines += ["## No complete answer", "", "This turns the weekly run red too: a finding can be missing above.", "",
                  *_table(("repository", "why"), [(cell(repo), cell(why)) for repo, why in found.failed.items()])]  # fmt: skip
    if found.accepted:
        rows = [(*_hit_cells(h), cell(a.reason), a.until.isoformat()) for h, a in found.accepted]
        lines += ["## Accepted", "", *_table((*head, "reason", "until"), rows)]
    for title, entries in (("Accepted, but no longer found: these entries can go", found.unused),
                           ("Accepted up to a day that has passed: open again", found.expired)):  # fmt: skip
        if entries:
            rows = [(cell(a.advisory), cell(a.app), a.until.isoformat()) for a in entries]
            lines += [f"## {title}", "", *_table(("advisory", "app", "until"), rows)]
    lines += _tool_lines(pinned)
    if found.old:
        lines += ["## Old generations, left out", "", *_table(("container", "generation"), [
            (cell(f"{pin.app} ({pin.container}, {pin.tag})"), str(pin.generation)) for pin in found.old])]  # fmt: skip
    if found.unchecked:
        lines += ["## Not checked", "", *_table(("container", "why"), [
            (cell(f"{pin.app} ({pin.container}, {pin.tag})"), cell(why)) for pin, _, why in found.unchecked])]  # fmt: skip
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, registry: Any = None, web: Any = None,
         lock_day: Callable[[], date] = _lock_day, today: date | None = None) -> int:  # fmt: skip
    """Print the findings; exit 1 when one asks for work now, 3 when an answer is missing, 2 when the tool cannot work."""
    parser = argparse.ArgumentParser(description="List pinned versions with a published security advisory.")
    parser.add_argument("--accepted", metavar="FILE", type=Path, default=ACCEPTED, help="the accepted list")
    parser.add_argument("--summary", action="store_true", help="print numbers only, for a place that is public")
    args = parser.parse_args(argv)
    try:
        accepted = load_accepted(args.accepted)
        registry = registry or Registry.load()
    except (ValueError, OSError) as exc:  # a RegistryError and a TOML error are ValueErrors
        print(f"version watch: {exc}", file=sys.stderr)
        return 2
    web = web or Web(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    today = today or datetime.now(UTC).date()
    found = check(pins_of(registry), web.advisories, accepted, today)
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    print((render_summary if args.summary else render)(found, tools(installer, web.get, lock_day, today)))
    if found.red:
        print(f"version watch: {len(found.red)} critical or high findings have a fixed version and are not accepted",
              file=sys.stderr)  # fmt: skip
    if found.failed:
        print(f"version watch: {len(found.failed)} of {found.asked} repositories gave no complete answer", file=sys.stderr)
        return 3
    return 1 if found.red else 0


if __name__ == "__main__":
    raise SystemExit(main())
