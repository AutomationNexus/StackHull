"""``hull routes``: external routes, edge routes to backends that are not StackHull apps (through the local API)."""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from stackhull.cli.client import LocalClient
from stackhull.cli.commands import _common
from stackhull.cli.output import ask, say, say_json, warn

_PATH = "/api/edge/external-routes"
MAX_FILE = 256 * 1024  # the API's limit; checked before the file is read
ACTIONABLE = ("create", "update")


def _line(r: dict[str, Any]) -> str:
    where = r["fqdn"] or f"{r['host']} (pending: set edge.domain)"
    flags = [f"login {r['auth']}", f"tls verify {'on' if r['tls_verify'] else 'off'}",
             "enabled" if r["enabled"] else "disabled", "imported from v1" if r["source"] == "migrate" else "operator"]  # fmt: skip
    line = f"{where} -> {r['backend_url']} [{', '.join(flags)}]"
    if r["conflict"]:
        line += f" NOT SERVED: host is used by {r['conflict']}"
    return line


def _read_file(path: str) -> str | None:
    """Return the file's text, or ``None`` (after saying why) when it is missing, too large or not UTF-8."""
    p = Path(path)
    try:
        size = p.stat().st_size
        if size > MAX_FILE:
            warn(f"{path} is larger than {MAX_FILE // 1024} KiB")
            return None
        with p.open("rb") as f:
            data = f.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            warn(f"{path} is larger than {MAX_FILE // 1024} KiB")
            return None
        return data.decode("utf-8")
    except OSError as exc:
        warn(f"cannot read {path}: {exc.strerror or type(exc).__name__}")
    except UnicodeDecodeError:
        warn(f"{path} is not UTF-8 text")
    return None


def _row(r: dict[str, Any]) -> str:
    login = "no login" if r["no_login"] else "login sso"
    where = r["host"] or r.get("ref") or "-"  # a TCP/UDP router or a row with no host is named by its place in the file
    line = f"  {r['status']:<9} {where} -> {r['backend_url'] or '-'} [{login}"
    line += f", tls verify {'on' if r['tls_verify'] else 'off'}, {'enabled' if r['enabled'] else 'disabled'}]"
    return line + (f" ({r['reason']})" if r["reason"] else "")


def _table(rows: list[dict[str, Any]]) -> None:
    for r in rows:
        say(_row(r))
    n = {s: sum(1 for r in rows if r["status"] == s) for s in ("create", "update", "unchanged", "skip", "conflict")}
    say(", ".join(f"{v} {k}" for k, v in n.items() if v) or "no routes in the file")
    for r in rows:
        if r["no_login"] and r["status"] in ACTIONABLE and r["enabled"]:
            warn(f"{r['host']} would be reachable from the internet without the StackHull login")


def _import(client: LocalClient, a: Any) -> int:
    """Preview a routes file, then (without ``--dry-run``) apply it; exits 1 on a failed row, 2 on nothing to do."""
    text = _read_file(a.file)
    if text is None:
        return 1
    mode = "update" if a.update_existing else "skip"
    pre = client.post(f"{_PATH}/import", {"content": text, "on_existing": mode})
    _table(pre["rows"])
    todo = [r["host"] for r in pre["rows"] if r["status"] in ACTIONABLE]
    if not todo:
        warn("nothing to import")
        return 2
    if a.dry_run:
        return 0
    if not a.yes:
        if not _common.interactive():
            warn("refusing: pass --yes to import without a question")
            return _common.DECLINED
        if not ask(f"Import {len(todo)} route(s)? [y/N] "):
            return _common.DECLINED
    done = client.post(f"{_PATH}/import", {"content": text, "on_existing": mode, "apply": True, "hosts": todo})
    c = done["counts"]
    say(f"imported {c['applied']} route(s), {c['failed']} failed")
    for r in done["rows"]:
        if r["host"] in done["failed"]:
            warn(f"{r['host']}: {r['reason']}")
    return 1 if done["failed"] else 0


def _export(client: LocalClient, a: Any) -> int:
    """Write the routes file to stdout, or to ``FILE`` (mode 0600)."""
    with tempfile.TemporaryDirectory() as d:  # a private (0700) directory for the download
        tmp = Path(d) / "routes.yml"
        client.download(f"{_PATH}/export", tmp)
        text = tmp.read_text(encoding="utf-8")
    if not a.file:
        say(text.rstrip("\n"))
        return 0
    try:
        fd = os.open(a.file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(a.file, 0o600)  # an existing file keeps its old mode otherwise
    except OSError as exc:
        warn(f"cannot write {a.file}: {exc.strerror or type(exc).__name__}")
        return 1
    say(f"wrote {a.file}")
    return 0


def routes(client: LocalClient, a: Any) -> int:
    """``hull routes list|add|set|remove|import|export``; ``set`` with nothing to change exits 2."""
    if a.action == "import":
        return _import(client, a)
    if a.action == "export":
        return _export(client, a)
    if a.action == "list":
        rows = client.get(_PATH)
        if a.json:
            say_json(rows)
            return 0
        for r in rows:
            say(_line(r))
        if not rows:
            say("no external routes")
        return 0
    path = f"{_PATH}/{quote(a.host, safe='')}"
    if a.action == "remove":
        client.call("DELETE", path)
        say(f"removed external route {a.host}")
        return 0
    if a.action == "add":
        r = client.post(_PATH, {"host": a.host, "backend_url": a.backend_url, "tls_verify": a.tls_verify,
                                "auth": a.auth})  # fmt: skip
        say(f"added {_line(r)}")
    else:
        body = {k: v for k, v in (("backend_url", a.backend), ("tls_verify", a.tls_verify), ("auth", a.auth),
                                  ("enabled", a.enabled)) if v is not None}  # fmt: skip
        if not body:
            warn("nothing to change: give --enable, --disable, --auth, --backend, --tls-verify or --no-tls-verify")
            return 2
        r = client.put(path, body)
        say(f"updated {_line(r)}")
    if r["auth"] == "none" and r["enabled"] and r["fqdn"]:
        warn(f"{r['fqdn']} is reachable from the internet without the StackHull login")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull routes`` parser and its actions."""
    s = sub.add_parser("routes", help="external routes: edge hostnames for backends that are not StackHull apps")
    act = s.add_subparsers(dest="action", required=True)
    act.add_parser("list", help="the external routes").add_argument("--json", action="store_true")
    add = act.add_parser("add", help="route <host>.<edge.domain> to a backend URL")
    add.add_argument("host", help="one DNS label, served under edge.domain")
    add.add_argument("backend_url", metavar="backend-url", help="http(s)://host[:port] (no path)")
    add.add_argument("--no-tls-verify", dest="tls_verify", action="store_false",
                     help="accept the https backend's certificate without checking it")  # fmt: skip
    add.add_argument("--auth", choices=("sso", "none"), default="sso",
                     help="sso (default): the StackHull login first; none: no StackHull login")  # fmt: skip
    st = act.add_parser("set", help="change an external route")
    st.add_argument("host")
    st.add_argument("--enable", dest="enabled", action="store_const", const=True, help="serve the route")
    st.add_argument("--disable", dest="enabled", action="store_const", const=False, help="stop serving it")
    st.add_argument("--auth", choices=("sso", "none"))
    st.add_argument("--backend", metavar="URL", help="a new backend URL")
    st.add_argument("--tls-verify", dest="tls_verify", action="store_const", const=True,
                    help="check the https backend's certificate")  # fmt: skip
    st.add_argument("--no-tls-verify", dest="tls_verify", action="store_const", const=False,
                    help="accept the https backend's certificate without checking it")  # fmt: skip
    im = act.add_parser("import", help="add routes from a file (StackHull routes file or Traefik dynamic YAML)")
    im.add_argument("file", metavar="FILE")
    im.add_argument("--update-existing", action="store_true", help="change routes that already exist (default: skip them)")
    im.add_argument("--dry-run", action="store_true", help="show what would change and write nothing")
    im.add_argument("--yes", action="store_true", help="do not ask before importing")
    ex = act.add_parser("export", help="write every route as a StackHull routes file")
    ex.add_argument("file", metavar="FILE", nargs="?", help="write here (mode 0600) instead of to stdout")
    rm = act.add_parser("remove", help="remove an external route")
    rm.add_argument("host")


CLIENT_HANDLERS = {"routes": routes}
