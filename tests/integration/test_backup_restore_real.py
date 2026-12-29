"""Back up and restore a real app, update it and go back, and open it behind the proxy, with StackHull's own jobs.

Needs Linux, root, Docker, the internet and a host without StackHull; it is marked ``docker_heavy``, so it runs in
the weekly Docker workflow only. The workflow starts it once per app:

``HULL_RESTORE_APP``
    the bundled app. Its domain is ``example.com``, which only this host resolves, so an app that needs a real one, a
    VPN or a GPU is not for this test.
``HULL_RESTORE_OLD``, ``HULL_RESTORE_NEW``
    the tags the update goes from and to. Empty: the tag in ``app.yml`` (for the old one ``OLD_TAGS`` comes first).
    A tag alone is the main container's; ``3.6.3,gotenberg=8.40.0`` moves a sidecar with it. A new tag above the
    app's ceiling is tried as if pin and ceiling had been raised to it already.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
import threading
import time
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
import yaml
from _app_data import AppData, data_of

from stackhull.api.app import create_app
from stackhull.api.listeners import _bridge_server, bind_socket
from stackhull.apps.registry import Registry
from stackhull.backups import restore, run
from stackhull.core import naming
from stackhull.core.runtime import BootstrapConfig, bridge_endpoint, open_runtime
from stackhull.docker.controller import MANAGED_LABEL, Docker, ProjectName
from stackhull.lifecycle import credentials_verify, hookctx, options, records
from stackhull.lifecycle.health import container_name, probe_once
from stackhull.updates import apply, check, versions

pytestmark = [pytest.mark.linux, pytest.mark.docker, pytest.mark.docker_heavy]

APP = os.environ.get("HULL_RESTORE_APP") or "code-server"
OLD_TAGS = {"code-server": "4.149.1-ls382", "immich": "v3.4.1"}  # the weekly run updates from these to the pin
MARKER = "hull-test"  # beside the folders the app mounts, so only StackHull ever touches it
STRANGER = 1234  # an owner that is neither root nor the media user
TAKES_OVER = {"snappymail"}  # their image gives the whole app folder to its own user, with new folder modes, at every start
JOB_WAIT = 900.0
LIMIT_WAITS = (30, 60, 120)  # seconds before asking a registry again that said: too many requests
# files of an app that need not be there after a restore, because the app makes them new:
MADE_NEW = re.compile(r"-(?:wal|shm|journal)$")  # SQLite's own, beside a database (a backup copies the database whole)


# conftest.py fakes these waits for the unit tests; here they are part of what is tested


@pytest.fixture
def fake_config_wait() -> None:
    """Keep the real wait for an app's first config file."""


@pytest.fixture
def fake_probe_retry() -> None:
    """Keep the real wait between two probes."""


@pytest.fixture
def fake_pull_sleep() -> None:
    """Keep the real wait between two pulls."""


# -- the catalog with the wanted tags


def _manifest(app: str) -> dict[str, Any]:
    text = resources.files("stackhull.apps").joinpath(app, "app.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def _specs(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {**doc["containers"], **(doc.get("sidecars") or {})}


def _tags(doc: dict[str, Any], wanted: str) -> dict[str, str]:
    """Return the tag of every container: the pin, or what ``wanted`` asks for."""
    specs = _specs(doc)
    tags = {key: str(spec["tag"]) for key, spec in specs.items()}
    for part in filter(None, wanted.replace(" ", "").split(",")):
        key, _, tag = part.rpartition("=")
        assert (key or "main") in tags, f"{doc['id']} has no container {key!r}"
        tags[key or "main"] = tag
    return tags | {key: tags[spec["follows"]] for key, spec in specs.items() if spec.get("follows")}


OLD = _tags(_manifest(APP), os.environ.get("HULL_RESTORE_OLD") or OLD_TAGS.get(APP, ""))
NEW = _tags(_manifest(APP), os.environ.get("HULL_RESTORE_NEW") or "")


def _pin(doc: dict[str, Any], tags: dict[str, str]) -> None:
    """Pin ``doc`` to ``tags``, as a release that raises pin and ceiling does.

    The series of every container is cut down to its two tags: the update check then offers the new tag and not
    whatever else was published since, for a sidecar neither. Known breaks (``blocks``) stay, so a tag behind one is still refused.
    """
    for key, spec in _specs(doc).items():
        spec["tag"] = tags[key]
        update = spec.get("update")
        if update is None:
            continue
        version = versions.parse(tags[key], update["scheme"], update["series"])
        ceiling = versions.parse_ceiling(str(update.get("ceiling") or ""))
        assert version is not None, f"{tags[key]} is not a release of {doc['id']} {key}"
        if ceiling is not None and not versions.within_ceiling(version, ceiling):
            update["ceiling"] = ".".join(str(n) for n in version.parts[:2])
        update["series"] = f"^(?:{re.escape(OLD[key])}|{re.escape(NEW[key])})$"


def _catalog(root: Path, tags: dict[str, str]) -> Registry:
    """Load the bundled apps from a copy in which the app under test has ``tags``."""
    for folder in resources.files("stackhull.apps").iterdir():
        if not folder.is_dir() or not folder.joinpath("app.yml").is_file():
            continue
        (root / folder.name).mkdir(parents=True)
        for file in folder.iterdir():
            if re.fullmatch(r"app(\.g\d+)?\.yml", file.name):
                (root / folder.name / file.name).write_text(file.read_text(encoding="utf-8"), encoding="utf-8")
    doc = _manifest(APP)
    _pin(doc, tags)
    (root / APP / "app.yml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return Registry.load(root)


# -- the host


class Host:
    """A StackHull of its own on this machine, with the app under test."""

    def __init__(self, tmp: Path, state: Path) -> None:
        self.tmp, self.state, self.config = tmp, state, tmp / "config"
        self.rt: Any = None
        self.api: tuple[Any, threading.Thread] | None = None

    def open(self, name: str, tags: dict[str, str]) -> None:
        """Start StackHull with a catalog that pins ``tags``; one that runs is stopped first, as an update of it does."""
        self.close()
        self.rt = open_runtime(bootstrap=BootstrapConfig(state_dir=self.state),
                               registry=_catalog(self.tmp / f"catalog-{name}", tags))  # fmt: skip
        self.rt.runner.start()

    def close(self) -> None:
        """Stop the API and the job workers and close the database."""
        if self.api is not None:
            server, thread = self.api
            server.should_exit = True
            thread.join(timeout=30)
            self.api = None
        if self.rt is not None:
            self.rt.close()
            self.rt = None

    @property
    def app(self) -> Any:
        """Return the app's manifest."""
        return self.rt.registry.get(APP)

    @property
    def folder(self) -> Path:
        """Return the app's folder."""
        return self.config / self.app.name

    def job(self, job_id: int, *, fails: bool = False) -> str:
        """Wait for a job and all it queued; return its error text. The other outcome fails the test with its log."""
        deadline = time.monotonic() + JOB_WAIT
        while True:
            queue = self.rt.runner.queue_stats()
            if not queue["queued"] and not queue["running"]:
                break
            assert time.monotonic() < deadline, f"the jobs did not end in {JOB_WAIT:.0f} s:\n{self.log(job_id)}"
            time.sleep(0.5)
        done = self.rt.runner.get(job_id)
        assert done.status == ("failed" if fails else "succeeded"), (
            f"{done.kind} is {done.status}: {done.error}\n{self.log(job_id)}")  # fmt: skip
        return done.error or ""

    def log(self, job_id: int) -> str:
        """Return the end of a job's log."""
        return "\n".join(self.rt.runner.read_log(job_id)[0][-80:])

    def serve(self) -> None:
        """Run the API where Traefik asks it about each request, as ``hull serve`` does."""
        endpoint = bridge_endpoint(self.rt)
        assert endpoint is not None
        sock = bind_socket(*endpoint)
        server = _bridge_server(create_app(self.rt), sock)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        self.api = server, thread

    def install(self, exposure: str = "internal") -> AppData:
        """Set the host up and install the app; return its data. On the ``domain`` StackHull starts Traefik first."""
        self.job(self.rt.runner.submit("system.setup", {
            "config_root": str(self.config), "data_root": str(self.tmp / "data"), "v6_mode": "off"}, actor="operator"))  # fmt: skip
        # Some apps need the address they are reached at, so they get one, also where nothing routes it. The ports of
        # the edge are ones that nothing on a hosted runner holds, because an install checks that they are free.
        self.rt.store.update("edge", {"domain": "example.com", "http_port": 10080, "https_port": 10443},
                             actor="operator")  # fmt: skip
        if exposure == "domain":
            self.serve()
        self.job(self.rt.runner.submit("app.install", {
            "app": APP, "with_requires": True, "acknowledge": [APP],
            "choices": {"exposure": exposure, "auth_mode": "app"} if exposure == "domain" else {"exposure": exposure},
        }, app_id=APP, actor="operator"))  # fmt: skip
        self.healthy()
        return data_of(self.rt, self.app)

    def check_updates(self) -> None:
        """Look for new versions, again after a pause while the registry limits this runner's address."""
        for wait in (*LIMIT_WAITS, None):
            self.job(check.run_check(self.rt, APP, actor="operator"))
            rows = self.rt.db.connection().execute(
                "SELECT container, tags_error FROM updates WHERE app_id = ?", (APP,)).fetchall()  # fmt: skip
            limited = [r["container"] for r in rows if r["tags_error"] == "rate_limited"]
            if not limited:
                return
            if wait is not None:
                print(f"{APP}: the registry limits the tag list of {limited}; next try in {wait} s")
                time.sleep(wait)
        pytest.fail(f"{APP}: the registry still limits the tag list of {limited}; start this job again later")

    def healthy(self) -> None:
        """Every container runs, the app's own health probes pass and its stored logins are not refused."""
        deadline, seen = time.monotonic() + 180, None
        while seen is None or not seen.ok:
            assert time.monotonic() < deadline, f"{APP} is not healthy: {seen}"
            if seen is not None:
                time.sleep(2)
            seen = probe_once(self.app, self.rt)
        for name, info in self.containers().items():
            assert info["State"]["Status"] == "running", f"{name} is {info['State']['Status']}"
        self.job(credentials_verify.request(self.rt, APP, actor="operator", manual=True))
        verdicts = {n: (v["verdict"], v["reason"]) for n, v in credentials_verify.last_checks(self.rt.db, APP).items()}
        print(f"{APP}: healthy, logins {verdicts or 'not checked by this app'}")
        # an app that limits sign-ins may refuse to say after several of them; that is no refusal of the login
        assert all(v[0] == "accepted" or v == ("unknown", "rate limited") for v in verdicts.values()), verdicts

    def containers(self) -> dict[str, dict[str, Any]]:
        """Return what Docker says about each container of the app."""
        names = [container_name(APP, key) for key in self.app.all_containers]
        return {name: self.rt.docker.inspect_container(name) or {"State": {"Status": "missing"}} for name in names}

    def started(self) -> dict[str, str]:
        """Return when each container was started."""
        return {name: info["State"]["StartedAt"] for name, info in self.containers().items()}

    def images(self) -> dict[str, str]:
        """Return the image each container runs."""
        return {name: info["Image"] for name, info in self.containers().items()}

    def refs(self) -> dict[str, tuple[str, str]]:
        """Return tag and digest of each container as StackHull has them on record."""
        found = records.active_deployment(self.rt.db, APP).image_refs
        return {key: (ref["tag"], ref["digest"]) for key, ref in found.items()}

    def tags(self) -> dict[str, str]:
        """Return the tag of each container on record."""
        return {key: tag for key, (tag, _) in self.refs().items()}

    def backup(self, *, encrypted: bool) -> tuple[str, Path]:
        """Make a set of the app as ``hull backup run --app`` does; return its id and folder."""
        self.rt.store.update("backups", {"encrypt": encrypted}, actor="operator")
        known = {s["id"] for s in run.list_sets(self.rt)}
        self.job(run.run_backup(self.rt, [APP]))
        (made,) = [s for s in run.list_sets(self.rt) if s["id"] not in known]
        assert made["apps"] == [APP] and made["encrypted"] is encrypted, made
        return made["id"], Path(made["path"])

    def leftovers(self) -> list[str]:
        """Return the working folders of a restore that are still there."""
        return [p.name for p in self.config.iterdir() if p.name.startswith(f".{naming.TAG}-")]


@pytest.fixture
def host(tmp_path, state_dir):
    """Give a StackHull of its own, and take its containers and networks away afterwards."""
    docker = Docker()
    labels = {MANAGED_LABEL: "true"}
    if docker.list_containers(labels):
        pytest.fail("StackHull runs containers on this host; this test needs a host of its own")
    made = Host(tmp_path, state_dir.root)
    try:
        yield made
    finally:
        made.close()
        for stack in state_dir.stacks.iterdir():
            if (stack / "compose.yml").is_file():
                docker.compose_down(ProjectName.for_app(stack.name), stack)
        listed = subprocess.run(
            ["docker", "network", "ls", "--filter", f"label={MANAGED_LABEL}=true", "--format", "{{.Name}}"],
            capture_output=True, text=True, check=True)  # fmt: skip
        for name in listed.stdout.split():
            docker.network_remove(name)


# -- files


def _tree(base: Path, *, content: bool) -> dict[str, tuple[Any, ...]]:
    """Return type, mode and owner of everything below ``base``; with ``content`` also what it holds."""
    out: dict[str, tuple[Any, ...]] = {}
    for root, dirs, files in os.walk(base):
        for name in (*dirs, *files):
            path = Path(root) / name
            try:
                st = path.lstat()
                held = ""
                if content and stat.S_ISLNK(st.st_mode):
                    held = os.readlink(path)
                elif content and stat.S_ISREG(st.st_mode):
                    held = hashlib.sha256(path.read_bytes()).hexdigest()
            except FileNotFoundError:  # the app runs and removed it just now
                continue
            out[path.relative_to(base).as_posix()] = (
                stat.S_IFMT(st.st_mode), oct(st.st_mode & 0o777), st.st_uid, st.st_gid, held)  # fmt: skip
    return out


def _marker(host: Host) -> dict[str, tuple[Any, ...]]:
    return _tree(host.folder / MARKER, content=True)


def _write_marker(host: Host) -> None:
    """Write files of several sizes, modes and owners."""
    base = host.folder / MARKER
    (base / "private").mkdir(parents=True)
    (base / "random.bin").write_bytes(os.urandom(3 << 20))
    (base / "empty").write_bytes(b"")
    (base / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (base / "private" / "key").write_bytes(os.urandom(64))
    (base / "link").symlink_to("private/key")
    media = host.rt.settings.media.puid
    for name, mode, owner in (("random.bin", 0o640, media), ("empty", 0o664, 0), ("run.sh", 0o755, media),
                              ("private/key", 0o600, STRANGER), ("private", 0o700, STRANGER)):  # fmt: skip
        os.chown(base / name, owner, owner)
        os.chmod(base / name, mode)
    os.chown(base / "link", STRANGER, STRANGER, follow_symlinks=False)


def _change_marker(host: Host) -> None:
    """Change, delete and add files, and give one another owner and mode."""
    base = host.folder / MARKER
    with open(base / "random.bin", "r+b") as f:
        f.write(b"changed later")
    (base / "run.sh").unlink()
    (base / "later").write_text("later", encoding="utf-8")
    os.chown(base / "private" / "key", 0, 0)
    os.chmod(base / "private" / "key", 0o644)


def _settled(host: Host) -> dict[str, tuple[Any, ...]]:
    """Return the marker files as every later start of the app must find and leave them: as they were written.

    Only an image in ``TAKES_OVER`` may give them another owner and mode, and only here: it is started once more, and
    from then on contents, owners and modes have to stay the same for it too.
    """
    written = _marker(host)
    if APP not in TAKES_OVER:
        return written
    host.job(host.rt.runner.submit("app.restart", {"app": APP}, app_id=APP, actor="operator"))
    host.healthy()
    now = _marker(host)
    assert {p: (kind, held) for p, (kind, _, _, _, held) in now.items()} \
        == {p: (kind, held) for p, (kind, _, _, _, held) in written.items()}  # fmt: skip
    assert now != written, f"{APP} leaves owners and modes alone now: take it out of TAKES_OVER"
    return now


def _owners(host: Host) -> dict[str, tuple[Any, ...]]:
    return _tree(host.folder, content=False)


def _same_owners(before: dict[str, tuple[Any, ...]], after: dict[str, tuple[Any, ...]],
                 now: dict[str, tuple[Any, ...]], data: AppData, unused: dict[str, int]) -> None:  # fmt: skip
    """Every path that was there ``before`` and ``after`` the backup is there ``now``, with type, mode and owner.

    A path in only one of the two came or went while the backup ran, so the backup may have it or not. A database
    names its table files itself and may replace them, so for those that are gone ``_no_rows_lost`` decides. It also
    removes old logs; it says itself which ones it needs no more, and any other log must be there.
    """
    kept = {p: after[p] for p in before.keys() & after.keys()}
    assert kept
    gone = {p for p in kept.keys() - now.keys() if not MADE_NEW.search(p)}
    tables = {p for p in gone if data.TABLE_FILES is not None and data.TABLE_FILES.search(p)}
    if tables:
        print(f"{APP}: {len(tables)} table files are gone; before the backup {len(tables & unused.keys())} of them "
              f"belonged to no table and held {sum(unused.get(p, 0) for p in tables)} bytes; "
              f"the others: {sorted(tables - unused.keys())[:20]}")  # fmt: skip
    expired = data.expired(gone - tables)
    if expired:
        print(f"{APP}: {len(expired)} logs from before the database's last checkpoint are gone: {sorted(expired)[:20]}")
    missing = sorted(gone - tables - expired)
    assert not missing, f"{len(missing)} of {len(kept)} paths are not there any more: {missing[:60]}"
    changed = {p for p in kept.keys() & now.keys() if now[p] != kept[p]}
    assert {p: now[p] for p in changed} == {p: kept[p] for p in changed}


def _no_rows_lost(before: dict[str, int], data: AppData) -> None:
    """Every table is there with at least the rows it had; the app adds some itself, for example for a sign-in."""
    now = data.rows()
    assert bool(before) == (data.TABLE_FILES is not None)
    assert {t: now.get(t) for t, n in before.items() if now.get(t, -1) < n} == {}
    if before:
        print(f"{APP}: {len(before)} tables, {sum(before.values())} rows, all there; "
              f"more rows now: { {t: (n, now[t]) for t, n in before.items() if now[t] > n} }")  # fmt: skip


# -- damaged sets


def _replace(setdir: Path, content: bytes, *, fix_index: bool) -> None:
    """Put another archive into a set; ``fix_index`` makes the index agree with it, so only reading it can fail."""
    name = f"apps/{APP}.tar.gz"
    (setdir / name).write_bytes(content)
    if fix_index:
        index = json.loads((setdir / "index.json").read_text(encoding="utf-8"))
        (entry,) = [f for f in index["files"] if f["file"] == name]
        entry |= {"sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
        (setdir / "index.json").write_text(json.dumps(index), encoding="utf-8")


def _top_folders(archive: bytes) -> list[str]:
    """Return the folders of the app itself at the top of a plain archive."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        tops = {m.name.split("/")[0] for m in tar if m.isdir() or "/" in m.name}
    return sorted(tops - {MARKER, "."})


def _unstartable(archive: bytes, folders: list[str]) -> bytes:
    """Return the plain archive with a file in place of each of ``folders``, so the app cannot start."""
    out = io.BytesIO()
    with (tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as old,
          tarfile.open(fileobj=out, mode="w:gz", format=tarfile.PAX_FORMAT) as new):  # fmt: skip
        for member in old:
            if not any(member.name == f or member.name.startswith(f"{f}/") for f in folders):
                new.addfile(member, old.extractfile(member) if member.isreg() else None)
        for folder in folders:
            blocker = tarfile.TarInfo(folder)
            blocker.mode = 0o644
            new.addfile(blocker, io.BytesIO())
    return out.getvalue()


# -- the tests


def test_restore_brings_the_old_data_back(host):
    """A restore gives back data, owners and modes; one that fails leaves the app and its later data alone."""
    host.open("new", NEW)
    data = host.install()
    assert host.tags() == NEW
    _write_marker(host)
    settled = _settled(host)
    data.add("known")
    rows, unused = data.rows(), data.unused_files()
    owners_before = _owners(host)
    set_id, setdir = host.backup(encrypted=True)
    old_marker, owners_after = _marker(host), _owners(host)
    assert old_marker == settled
    plain_id, plain_dir = host.backup(encrypted=False)

    _change_marker(host)
    data.add("later")
    later_marker = _settled(host)
    assert later_marker != old_marker

    def refused(which: str, expected: str) -> dict[str, str]:
        """Run a restore that must fail; the app must be as it was. Returns when its containers were started."""
        error = host.job(restore.restore_app(host.rt, which, APP), fails=True)
        assert expected in error, error
        host.healthy()
        assert _marker(host) == later_marker
        assert data.names() == {"known", "later"}
        assert host.leftovers() == []
        return host.started()

    before = host.started()
    archive, index = setdir / "apps" / f"{APP}.tar.gz", setdir / "index.json"
    good, good_index = archive.read_bytes(), index.read_bytes()
    middle = len(good) // 2
    _replace(setdir, good[:middle] + bytes([good[middle] ^ 1]) + good[middle + 1 :], fix_index=False)
    assert refused(set_id, "does not match its sha256") == before, "a damaged archive must not stop the app"
    _replace(setdir, good[:middle], fix_index=True)
    assert refused(set_id, "decryption failed: wrong key, or the archive was changed") == before, "an archive that ends half way must not stop the app"
    archive.write_bytes(good)
    index.write_bytes(good_index)

    plain = (plain_dir / "apps" / f"{APP}.tar.gz").read_bytes()
    mounted = [m.subpath for c in host.app.all_containers.values() for m in c.mounts if m.kind == "config"]
    # Docker cannot mount a file where the app expects a folder. An app that mounts its app folder itself has no such
    # place, so there every folder it keeps in it becomes a file, and the app fails when it starts.
    folders = [f for f in mounted if f is not None] or _top_folders(plain)
    assert folders, f"{APP} has no folder this test could replace"
    left_out = host.app.snapshot.exclude
    whole = [f for f in folders if not any(path == f or path.startswith(f"{f}/") for path in left_out)]
    blocked = whole or folders
    _replace(plain_dir, _unstartable(plain, blocked[:1] if any(mounted) else blocked), fix_index=True)
    if whole:
        assert refused(plain_id, "the previous config was put back") != before, "this one fails after the app was stopped"
    else:  # what a backup leaves out is copied over from the live folder first, and it has no place in this archive
        assert refused(plain_id, "File exists") == before, "an archive without the app's folder must not stop the app"

    host.job(restore.restore_app(host.rt, set_id, APP))
    host.healthy()
    assert _marker(host) == old_marker
    assert data.names() == {"known"}
    _same_owners(owners_before, owners_after, _owners(host), data, unused)
    _no_rows_lost(rows, data)
    assert host.leftovers() == []
    data.add("afterwards")  # the app can still write
    assert data.names() == {"known", "afterwards"}


def test_update_and_the_way_back(host):
    """An update keeps the data; the rollback brings back the old version with the data it had."""
    if OLD == NEW:
        pytest.fail(f"{APP}: the old and the new tag are both {NEW['main']}; name another one")
    host.open("old", OLD)
    data = host.install()
    assert host.tags() == OLD
    _write_marker(host)
    old_marker = _settled(host)
    data.add("known")
    rows, unused = data.rows(), data.unused_files()
    old_refs, old_images = host.refs(), host.images()
    owners_before = _owners(host)

    host.open("new", NEW)
    data = data_of(host.rt, host.app)
    host.check_updates()
    owners_after = _owners(host)  # the update makes its backup right after this
    host.job(apply.apply_update(host.rt, APP, actor="operator", manual=True, allow_major=True))
    assert host.tags() == NEW
    host.healthy()
    assert {name for name, image in host.images().items() if image != old_images[name]} \
        >= {container_name(APP, key) for key in NEW if NEW[key] != OLD[key]}  # fmt: skip
    assert _marker(host) == old_marker
    assert data.names() == {"known"}
    if APP == "bazarr":  # its step after an update names the networks Traefik comes from
        config = yaml.safe_load((host.folder / "config" / "config" / "config.yaml").read_text(encoding="utf-8"))
        nets = hookctx._trusted(hookctx._own_network(host.rt, host.app)[1], host.rt.settings.network)
        print(f"{APP}: trusted_proxy {config['general'].get('trusted_proxy')}")
        assert nets and config["general"].get("trusted_proxy") == list(nets)

    data.add("later")
    assert data.names() == {"known", "later"}
    _change_marker(host)
    host.job(apply.rollback_to_previous(host.rt, APP))
    assert host.refs() == old_refs
    assert host.images() == old_images
    host.healthy()
    assert _marker(host) == old_marker
    assert data.names() == {"known"}
    _same_owners(owners_before, owners_after, _owners(host), data, unused)
    _no_rows_lost(rows, data)


if "domain" in _manifest(APP)["exposure"]["allowed"] and (_manifest(APP).get("auth") or {}).get("default") == "app":

    def test_it_answers_behind_the_proxy(host):
        """On the domain the app answers through StackHull's Traefik, and its own login works there."""
        host.open("new", NEW)
        data = host.install("domain")
        assert host.tags() == NEW
        data.behind_proxy()


if APP == "betterdesk":
    # test-only, pinned by the digest of its index: a Python for the made-up devices in _desk_calls.py
    PYTHON = "docker.io/library/python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e"

    def _calls(host: Host) -> dict[str, bool]:
        """Run the made-up devices, the called one and the caller each in a container; return which calls got through."""
        script = Path(__file__).with_name("_desk_calls.py")
        name = f"hull-test-desk-{os.getpid()}"
        server = container_name(APP, "server")
        network = next(iter(host.containers()[server]["NetworkSettings"]["Networks"]))
        run_it = ["docker", "run", "--rm", "--network", network, "-v", f"{script}:/calls.py:ro"]
        subprocess.run([*run_it, "-d", "--name", name, PYTHON, "python", "/calls.py", "target", server],
                       capture_output=True, check=True, timeout=300)  # fmt: skip
        try:
            deadline = time.monotonic() + 30
            while True:
                said = subprocess.run(["docker", "logs", name], capture_output=True, text=True, timeout=30, check=False)
                if "ready" in said.stdout:
                    break
                assert time.monotonic() < deadline, f"the called device did not register: {said.stdout}{said.stderr}"
                time.sleep(1)
            done = subprocess.run([*run_it, PYTHON, "python", "/calls.py", "caller", server],
                                  capture_output=True, text=True, timeout=120, check=False)  # fmt: skip
            assert done.returncode == 0, done.stdout + done.stderr
            got = json.loads(done.stdout.splitlines()[-1])
            print(f"{APP}: calls that got through: {got}")
            return got
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)

    def test_the_switch_for_shared_addresses_lets_devices_call(host):
        """With it a device can call after its UDP port changed, and so can two devices behind one address."""
        host.open("new", NEW)
        host.install()
        off = _calls(host)
        assert (off["control"], off["first"], off["shared"]) == (False, True, False), off

        saved = options.store(host.rt, host.app, {"settings": {"allow_shared_nat_initiator": True}})
        assert saved["changed"]
        host.job(host.rt.runner.submit("app.redeploy", {"app": APP}, app_id=APP, actor="operator"))
        host.healthy()
        assert _calls(host) == {"control": False, "first": True, "new-port": True, "key": True, "shared": True}
