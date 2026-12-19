"""Secret values and their on-disk store: one 0600 file per secret.

This module is named ``secrets`` inside the ``core`` package. ``import secrets``
below resolves to the stdlib under absolute imports; do not "fix" it.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import secrets  # the stdlib module, not this file
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic_core import core_schema

from stackhull.backups.keys import NAME as BACKUP_KEY_NAME
from stackhull.core import redaction
from stackhull.core.atomic import atomic_write
from stackhull.core.db import Database, now_iso
from stackhull.core.paths import StatePaths

log = logging.getLogger(__name__)

KINDS = ("api_key", "password", "token", "registry", "derived")
# Who wrote a value; NULL in the index = written before sources were recorded.
SOURCES = ("generated", "adopted", "harvested", "operator", "rotated", "derived")
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")
_BAD_VALUE_CHARS = ("\0", "\r", "\n")
# the shape exportarr v2.3.0 accepts for an API key (``regex: api-key must be a 20-32 character alphanumeric
# string``); the arrs' own keys are 24 or 32 hex characters.
API_KEY_RE = re.compile(r"[A-Za-z0-9]{20,32}")
# The name prefixes (before the first dot) of the secrets StackHull keeps for itself, never an app's: panel login
# and TOTP (``auth.``), CSRF key (``manager.``), DNS tokens (``cloudflare.``), certificate passphrases (``certs.``),
# registry logins (``registry.``), the backup key (``backups.``), notification channels (``notify.``), the shared
# VPN tunnel (``vpn.``), plus names reserved for core state so a future one is covered too. No app id is one of
# them; an operator action that deletes "an app's secrets" by prefix must refuse these.
SYSTEM_NAMESPACES = frozenset({
    "api", "auth", "backups", "certs", "cloudflare", "core", "daemon", "dns", "docker", "edge", "federation", "hub",
    "hull", "links", "manager", "migrate", "migration", "notify", "observe", "passwords", "registry", "settings",
    "stackhull", "system", "updates", "vpn",
})  # fmt: skip


def generated_value(kind: str, nbytes: int = 32) -> str:
    """Return a fresh value for ``kind``: 32 hex characters for an ``api_key``, else a URL-safe string.

    exportarr v2.3.0 refuses at startup any API key that is not 20-32 alphanumeric, so the 43-character URL-safe
    default would make every Arr's metrics exporter crash-loop.
    """
    if kind == "api_key":
        return secrets.token_hex(16)
    return secrets.token_urlsafe(nbytes)


def api_key_conforms(value: str | None) -> bool:
    """Return whether ``value`` is one exportarr accepts: 20-32 letters or digits, nothing else."""
    return isinstance(value, str) and API_KEY_RE.fullmatch(value) is not None


class SecretNotFound(KeyError):
    """No secret has this name."""


class InvalidSecret(ValueError):
    """A secret name, kind or value is not acceptable (never includes the value)."""


class Secret:
    """A secret value; ``reveal()`` is the only way to the plaintext."""

    __slots__ = ("_name", "_value")
    __hash__ = None  # type: ignore[assignment]  # unhashable on purpose

    def __init__(self, name: str, value: str) -> None:
        self._name = name
        self._value = value

    @property
    def name(self) -> str:
        """The secret's name (not sensitive)."""
        return self._name

    def reveal(self) -> str:
        """Return the plaintext value."""
        return self._value

    def __repr__(self) -> str:
        """Show the name and a masked value."""
        return f"Secret(name={self._name!r}, value='{redaction.MASK}')"

    def __str__(self) -> str:
        """Mask the value."""
        return redaction.MASK

    def __format__(self, spec: str) -> str:
        """Mask the value in f-strings and format()."""
        return redaction.MASK

    def __eq__(self, other: object) -> bool:
        """Compare values in constant time."""
        if not isinstance(other, Secret):
            return NotImplemented
        return hmac.compare_digest(self._value.encode(), other._value.encode())

    def __reduce__(self) -> Any:
        """Refuse pickling so a secret cannot reach job params."""
        raise TypeError("Secret cannot be pickled")

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
        """Validate as a ``Secret`` instance and serialize as the mask."""
        mask = core_schema.plain_serializer_function_ser_schema(
            lambda _s: redaction.MASK, return_schema=core_schema.str_schema()
        )
        return core_schema.is_instance_schema(cls, serialization=mask)


@dataclass(frozen=True)
class SecretMeta:
    """An index row: everything about a secret except its value."""

    name: str
    kind: str
    owner_app: str | None
    created_at: str
    rotated_at: str | None
    source: str | None = None  # SOURCES, or None (unrecorded)
    in_use: bool | None = None  # known live (True), known not (False), unknown (None)
    verified_at: str | None = None  # the last accepted/rejected login check of this value


@dataclass(frozen=True)
class VerifyReport:
    """Mismatches between ``secrets/`` and ``secrets_index`` (for ``hull doctor``)."""

    orphan_files: list[str]
    missing_files: list[str]
    interrupted_deletes: list[str] = field(default_factory=list)  # names with a moved-aside file left by a crash

    @property
    def ok(self) -> bool:
        """True when files and index agree and no delete was left unfinished."""
        return not (self.orphan_files or self.missing_files or self.interrupted_deletes)


_COLUMNS = "name, kind, owner_app, created_at, rotated_at, source, in_use, verified_at"


def _flag(in_use: bool | None) -> int | None:
    return None if in_use is None else int(bool(in_use))


def _meta(row: Any) -> SecretMeta:
    name, kind, owner, created, rotated, source, in_use, verified = tuple(row)
    return SecretMeta(name, kind, owner, created, rotated, source, None if in_use is None else bool(in_use),
                      verified)


# A file a delete moved aside: ".<name>.del-<16 hex>" (see SecretStore._bury).
_BURIED_RE = re.compile(r"^\.(.+)\.del-[0-9a-f]{16}$")

# Serialises writes and deletes between threads of this process. Take it outside any db.transaction(): a holder
# waiting on the database while another thread waits here stalls for busy_timeout. Between processes, every file
# change happens inside a BEGIN IMMEDIATE transaction, so the database's write lock orders them.
_WRITE_LOCK = threading.RLock()


def _new_write_id() -> str:
    """Return a random, value-free identity for one write (its stamp)."""
    return secrets.token_hex(16)


def _register(name: str, value: str) -> None:
    if not redaction.register_secret_value(value):
        log.warning(
            "secret %s is shorter than %d characters; it is not scrubbed from logs",
            name,
            redaction.MIN_VALUE_LEN,
        )


class SecretStore:
    """Secret files under ``secrets/`` plus the value-free ``secrets_index``."""

    def __init__(self, paths: StatePaths, db: Database) -> None:
        self._dir = paths.secrets
        self._db = db

    def _path(self, name: str) -> Path:
        if not _NAME_RE.match(name) or ".." in name:
            raise InvalidSecret(f"invalid secret name {name!r}")
        path = self._dir / name
        if path.resolve().parent != self._dir.resolve():  # second check after the regex
            raise InvalidSecret(f"secret name {name!r} escapes the secrets directory")
        return path

    def set(
        self, name: str, value: str, *, kind: str, owner_app: str | None = None,
        source: str = "operator", in_use: bool | None = True,
    ) -> str:  # fmt: skip
        """Write the secret file, then upsert its index row (``rotated_at`` on update); return the write's stamp.

        ``source`` and ``in_use`` say who wrote the value and whether it is known to be the
        app's live credential; the default is an operator-entered value the app was given. The stamp (see
        ``stamp``) is a random id stored with this write only, so it names this write even when another one follows.
        """
        path = self._path(name)
        if kind not in KINDS:
            raise InvalidSecret(f"secret {name!r}: kind must be one of {', '.join(KINDS)}")
        if source not in SOURCES:
            raise InvalidSecret(f"secret {name!r}: source must be one of {', '.join(SOURCES)}")
        if not isinstance(value, str) or not value:
            raise InvalidSecret(f"secret {name!r}: value must be a non-empty string")
        if any(c in value for c in _BAD_VALUE_CHARS):
            raise InvalidSecret(f"secret {name!r}: value must not contain NUL, CR or LF")
        _register(name, value)
        with _WRITE_LOCK:
            return self._write(path, name, value, kind, owner_app, source, in_use)

    def _write(self, path: Path, name: str, value: str, kind: str, owner_app: str | None, source: str,
               in_use: bool | None) -> str:  # fmt: skip
        write_id = _new_write_id()
        written: list[bytes | None] = []  # the value the file held before this write, once it was replaced

        def undo() -> None:  # the row did not commit: restore the old value on a rotation, else remove
            if written:
                if written[0] is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, written[0])

        # The file changes under the database write lock (see _WRITE_LOCK); undo also covers a failed COMMIT.
        with self._db.transaction(undo=undo) as conn:
            try:
                previous = path.read_bytes()
            except FileNotFoundError:
                previous = None
            atomic_write(path, value.encode("utf-8"))
            written.append(previous)
            now = now_iso()
            try:
                conn.execute(
                    "INSERT INTO secrets_index(name, kind, owner_app, created_at, source, in_use, write_id) "
                    "VALUES (?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                    "kind=excluded.kind, owner_app=excluded.owner_app, rotated_at=?, "
                    "source=excluded.source, in_use=excluded.in_use, verified_at=NULL, write_id=excluded.write_id",
                    (name, kind, owner_app, now, source, _flag(in_use), write_id, now),
                )
            except BaseException:  # undo now: a caller of a nested call may catch this and still commit
                undo()
                written.clear()
                raise
        return write_id

    def get(self, name: str) -> Secret:
        """Read a secret, tightening a file that is wider than 0600."""
        path = self._path(name)
        try:
            raw = path.read_bytes()
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            raise SecretNotFound(name) from None
        if os.name == "posix" and mode != 0o600:
            log.warning("secret %s had mode %o; tightening to 0600", name, mode)
            os.chmod(path, 0o600)
        value = raw.decode("utf-8")
        _register(name, value)
        return Secret(name, value)

    def exists(self, name: str) -> bool:
        """Return whether the secret file exists."""
        return self._path(name).is_file()

    def stamp(self, name: str) -> str | None:
        """Return the value-free identity of the stored write (what ``set`` returned), or None when there is none.

        Every ``set`` stores a new random id, so a later write of the same name gets a new stamp. It says nothing
        about the value, not even its length, and is safe to keep in job params.
        """
        path = self._path(name)
        row = self._db.connection().execute("SELECT write_id FROM secrets_index WHERE name=?", (name,)).fetchone()
        if row is None or row[0] is None or not path.is_file():
            return None
        return str(row[0])

    def delete(self, name: str, *, stamp: str | None = None) -> bool:
        """Remove the index row first, then the file; return whether anything existed.

        With ``stamp`` (what ``set`` returned), only that write is removed: a value written since (another request
        storing the same name, in this or another process) is kept and False is returned. The check, the row and
        the file change in one database transaction, so no ``set`` from any process lands between them. The file
        is first moved aside under a dot name; it is removed once the COMMIT succeeded and put back if it failed.
        """
        path = self._path(name)
        buried: list[Path] = []

        def undo() -> None:
            for tomb in buried:
                os.replace(tomb, path)

        def drop() -> None:
            for tomb in buried:
                tomb.unlink(missing_ok=True)

        with _WRITE_LOCK, self._db.transaction(undo=undo, after_commit=drop) as conn:
            if stamp is not None:
                if not conn.execute("DELETE FROM secrets_index WHERE name=? AND write_id=?", (name, stamp)).rowcount:
                    return False
                self._bury(path, buried)
                return True
            gone = conn.execute("DELETE FROM secrets_index WHERE name=?", (name,)).rowcount
            existed = self._bury(path, buried)
        return bool(gone or existed)

    def _buried(self) -> dict[str, list[Path]]:
        """Map each secret name to the moved-aside files deletes left behind (see ``_bury``), newest first.

        A file whose name is not a valid secret name is left out: it is not one of ours to restore or report.
        ``os.replace`` keeps the original write's mtime, so newest first means the last value written first.
        """
        found: dict[str, list[Path]] = {}
        for p in self._dir.iterdir():
            m = _BURIED_RE.match(p.name)
            if not (m and p.is_file()):
                continue
            try:
                self._path(m.group(1))
            except InvalidSecret:
                continue
            found.setdefault(m.group(1), []).append(p)
        for tombs in found.values():
            tombs.sort(key=lambda t: (t.stat().st_mtime_ns, t.name), reverse=True)
        return found

    def recover_interrupted_deletes(self) -> list[str]:
        """Finish deletes a crash cut off between moving the file aside and removing it; return the names.

        The index row decides: a row still there means the delete never committed, so the newest copy goes back
        (unless a newer file took its place); no row means it committed. Every other copy is removed. Startup calls
        this before the job workers start, so nothing can see the secret as missing and generate a new one first.
        One file that cannot be moved is logged and skipped; the rest are still finished.
        """
        done: list[str] = []
        with _WRITE_LOCK, self._db.transaction() as conn:
            for name, tombs in sorted(self._buried().items()):
                path = self._path(name)
                row = conn.execute("SELECT 1 FROM secrets_index WHERE name=?", (name,)).fetchone()
                try:
                    if row is not None and not path.exists():
                        os.replace(tombs[0], path)
                        tombs = tombs[1:]
                        log.info("secret %s: an interrupted delete never committed; the file is back", name)
                    for tomb in tombs:
                        tomb.unlink(missing_ok=True)
                        log.info("secret %s: removed a copy an interrupted delete left behind", name)
                except OSError as exc:
                    log.warning("secret %s: could not finish an interrupted delete: %s", name, exc.strerror)
                    continue
                done.append(name)
        return done

    def _bury(self, path: Path, buried: list[Path]) -> bool:
        """Move a secret file aside to a dot name (``verify`` reports one a crash left); return whether there was one."""
        tomb = path.with_name(f".{path.name}.del-{secrets.token_hex(8)}")
        try:
            os.replace(path, tomb)
        except FileNotFoundError:
            return False
        buried.append(tomb)
        return True

    def generate(
        self, name: str, *, kind: str, owner_app: str | None = None, nbytes: int = 32
    ) -> Secret:
        """Create a random secret and store it (``generated``; in use: unknown until applied).

        An ``api_key`` gets ``generated_value``'s 32 hex characters (exportarr refuses any other shape); every other
        kind keeps the URL-safe form.
        """
        value = generated_value(kind, nbytes)
        self.set(name, value, kind=kind, owner_app=owner_app, source="generated", in_use=None)
        return Secret(name, value)

    def mark(self, name: str, in_use: bool, *, only_unknown_generated: bool = False) -> bool:
        """Record whether ``name`` is the app's live value; True when a row changed.

        ``only_unknown_generated`` limits the change to a value nobody has confirmed yet: a generated one
        (source ``generated``, in_use unknown) or a legacy unrecorded one never touched since it was
        first written (source NULL, rotated_at NULL, in_use unknown). A "kept" verdict never downgrades
        an adopted, harvested, operator-entered, rotated or already confirmed value.
        """
        sql = "UPDATE secrets_index SET in_use=? WHERE name=?"
        if only_unknown_generated:
            sql += (" AND in_use IS NULL AND (source='generated'"
                    " OR (source IS NULL AND rotated_at IS NULL))")
        with self._db.transaction() as conn:
            return bool(conn.execute(sql, (_flag(in_use), name)).rowcount)

    def verified(self, name: str, in_use: bool, *, if_rotated_at: Any = ...) -> bool:
        """Record a login check with the stored value: authoritative both ways, stamps ``verified_at``.

        Unlike ``mark``, a rejected login downgrades any source: the running app said no. ``if_rotated_at``
        (the ``rotated_at`` read before the check) skips the update when the value changed meanwhile.
        True when a row changed.
        """
        sql, args = "UPDATE secrets_index SET in_use=?, verified_at=? WHERE name=?", [_flag(in_use), now_iso(), name]
        if if_rotated_at is not ...:
            sql, args = sql + " AND rotated_at IS ?", [*args, if_rotated_at]
        with self._db.transaction() as conn:
            return bool(conn.execute(sql, args).rowcount)

    def meta(self, name: str) -> SecretMeta | None:
        """Return the index row of ``name``, or None."""
        row = self._db.connection().execute(f"SELECT {_COLUMNS} FROM secrets_index WHERE name=?", (name,)).fetchone()  # nosec B608 - fixed column list
        return _meta(row) if row else None

    def list(self) -> list[SecretMeta]:
        """Index rows (names and metadata only), sorted by name."""
        rows = self._db.connection().execute(f"SELECT {_COLUMNS} FROM secrets_index ORDER BY name")  # nosec B608 - fixed column list
        return [_meta(r) for r in rows]

    # Manager-owned files in ``secrets/`` that never get an index row: the backup key
    # is never a secret-store value. Its absence is not reported either (no admin yet, no key).
    NON_INDEX_FILES = frozenset({BACKUP_KEY_NAME})

    def verify(self) -> VerifyReport:
        """Report orphan files, rows without a file and names with a copy an interrupted delete left behind.

        Orphans are files without an index row; ``NON_INDEX_FILES`` are excepted from both of the first two lists.
        """
        files = {p.name for p in self._dir.iterdir() if p.is_file() and not p.name.startswith(".")}
        indexed = {m.name for m in self.list()}
        return VerifyReport(sorted(files - indexed - self.NON_INDEX_FILES), sorted(indexed - files),
                            sorted(self._buried()))  # fmt: skip
