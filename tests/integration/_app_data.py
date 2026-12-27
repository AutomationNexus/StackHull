"""Data an app keeps itself, for ``test_backup_restore_real.py``: add a named entry, then list the names.

Each class writes the way a user of that app would (its API, its database), so a restore or a new version that
loses or cannot read the data is seen. An app without a class of its own gets ``Files``.
"""

from __future__ import annotations

import http.client
import io
import json
import re
import socket
import ssl
import time
import zipfile
from http.cookies import Morsel, SimpleCookie
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

from stackhull.lifecycle import edge
from stackhull.lifecycle.health import _address, container_name

PREFIX = "hull-test-"


class AppData:
    """One installed app and the entries the test put into it."""

    # paths a database names and replaces as it likes: what ``rows`` says counts there, not the file name
    TABLE_FILES: re.Pattern[str] | None = None

    def __init__(self, rt: Any, manifest: Any) -> None:
        self.rt, self.m = rt, manifest

    def add(self, name: str) -> None:
        """Store one entry called ``name``."""
        raise NotImplementedError

    def names(self) -> set[str]:
        """Return the names of the test's entries the app has now."""
        raise NotImplementedError

    def rows(self) -> dict[str, int]:
        """Return how many rows each table of the app's database has; needed where ``TABLE_FILES`` is set."""
        return {}

    def unused_files(self) -> dict[str, int]:
        """Return path and size of the table files that belong to no table any more."""
        return {}

    def expired(self, paths: set[str]) -> set[str]:
        """Return those of ``paths`` the app's database has removed because it needs them no more."""
        return set()

    def secret(self, name: str) -> str:
        """Return the value StackHull stored for one of the app's secrets."""
        return self.rt.secrets.get(f"{self.m.id}.{name}").reveal()

    def exec(self, key: str, *argv: str) -> str:
        """Run a command in one of the app's containers and return its output."""
        done = self.rt.docker.exec(container_name(self.m.id, key), list(argv))
        assert done.exit_code == 0, f"{key}: {argv[0]} ended with {done.exit_code}: {done.stderr or done.stdout}"
        return done.stdout

    def http(self, method: str, path: str, body: bytes | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, Any, bytes]:  # fmt: skip
        """Send one request to the main container; the answer is ``(status, headers, body)``."""
        name = container_name(self.m.id, "main")
        address = _address(self.rt, name, self.rt.docker.inspect_container(name))
        assert address, f"{name} has no address"
        conn = http.client.HTTPConnection(address, self.m.containers.main.web_port, timeout=60)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            answer = conn.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            conn.close()

    @property
    def url(self) -> str:
        """Return the address a browser has for the app on the domain."""
        return f"https://{edge.app_fqdn(self.rt, self.m)}:{self.rt.settings.edge.https_port}/"

    def visit(self, url: str, *, form: dict[str, str] | None = None, cookie: str = "") -> tuple[int, Any, bytes]:
        """Open ``url`` through StackHull's Traefik on this host, as a browser whose DNS names this host does.

        Traefik has no certificate for the name here and shows its own, so that is not checked.
        """
        to = urlsplit(url)
        assert to.scheme == "https" and to.hostname and to.port == self.rt.settings.edge.https_port, url
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        conn = http.client.HTTPSConnection(to.hostname, to.port, timeout=60, context=context)
        plain = socket.create_connection(("127.0.0.1", to.port), timeout=60)
        try:
            conn.sock = context.wrap_socket(plain, server_hostname=to.hostname)
            headers = {"Accept": "text/html", **({"Cookie": cookie} if cookie else {})}
            path = (to.path or "/") + (f"?{to.query}" if to.query else "")
            if form is None:
                conn.request("GET", path, headers=headers)
            else:
                headers |= {"Content-Type": "application/x-www-form-urlencoded", "Origin": f"https://{to.netloc}"}
                conn.request("POST", path, body=urlencode(form).encode(), headers=headers)
            answer = conn.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            conn.close()
            plain.close()

    def behind_proxy(self) -> None:
        """The app answers under its name, and a name that no app has gets nothing."""
        deadline = time.monotonic() + 60
        while True:  # Traefik reads a new route within a moment
            status, headers, body = self.visit(self.url)
            if status < 400:
                break
            assert time.monotonic() < deadline, f"{self.url} answers {status}: {body[:300]!r}"
            time.sleep(2)
        to = urlsplit(urljoin(self.url, headers.get("Location") or ""))
        assert to.hostname == urlsplit(self.url).hostname, f"{self.url} sends the browser to {to.hostname}"
        nobody = self.url.replace("https://", "https://no-such-", 1)
        assert self.visit(nobody)[0] == 404


class Files(AppData):
    """Files in the first config folder of the main container, written and read inside it."""

    @property
    def folder(self) -> str:
        """Return the mount target the files go to."""
        return next(m.target for m in self.m.containers.main.mounts if m.kind == "config")

    def add(self, name: str) -> None:
        """Write a file that holds its own name, with the owner of the folder, as a file of the app itself has it.

        The command runs as root in some images, and those of linuxserver.io give such a file to the app's user at
        the next start; its owner would then differ after a rollback.
        """
        self.exec("main", "sh", "-c", 'printf %s "$1" > "$0/$1" && chown "$(stat -c %u:%g "$0")" "$0/$1"',
                  self.folder, PREFIX + name)  # fmt: skip

    def names(self) -> set[str]:
        """Return the names the files hold."""
        out = self.exec("main", "sh", "-c", f'for f in "$0"/{PREFIX}*; do [ -f "$f" ] && cat "$f" && echo; done; true',
                        self.folder)  # fmt: skip
        return {line.removeprefix(PREFIX) for line in out.split()}


class CodeServer(Files):
    """Files, and the login page as a browser uses it behind the proxy."""

    COOKIE = "code-server-session"

    def login(self, password: str) -> tuple[int, Morsel[str] | None, str]:
        """Send the login form; return the status, the session cookie if one is set, and the page."""
        page = urljoin(self.url, "login")
        status, headers, body = self.visit(page, form={"password": password, "base": ".", "href": page})
        cookies: SimpleCookie = SimpleCookie()
        for line in headers.get_all("Set-Cookie") or []:
            cookies.load(line)
        return status, cookies.get(self.COOKIE), body.decode(errors="replace")

    def landing(self, cookie: str) -> tuple[int, str]:
        """Open the app with a cookie and follow where it sends the browser; return the last status and path."""
        url = self.url
        for _ in range(5):
            status, headers, _ = self.visit(url, cookie=cookie)
            if not 300 <= status < 400:
                return status, urlsplit(url).path
            url = urljoin(url, headers["Location"])
        raise AssertionError(f"{self.url} sends the browser in a circle, last to {url}")

    def behind_proxy(self) -> None:
        """A wrong password gives no session; the right one gives a cookie that opens the editor."""
        super().behind_proxy()
        assert self.landing("") == (200, "/login")
        status, cookie, page = self.login("not-" + self.secret("password"))
        assert (status, cookie) == (200, None) and "incorrect password" in page.lower(), f"{status}: {page[:300]}"
        assert self.landing(f"{self.COOKIE}=made-up") == (200, "/login")

        status, cookie, page = self.login(self.secret("password"))
        assert 300 <= status < 400 and cookie is not None, f"the login answered {status}: {page[:300]}"
        # a browser keeps the cookie for this host only, sends it over https only and hides it from scripts
        assert cookie["domain"] in ("", urlsplit(self.url).hostname) and cookie["path"] == "/"
        assert cookie["secure"] and cookie["httponly"]
        assert self.landing(f"{self.COOKIE}={cookie.coded_value}") == (200, "/")


class Immich(AppData):
    """Rows in the Postgres container."""

    TABLE_FILES = re.compile(r"^postgres/base/\d+/\d+(?:_(?:fsm|vm|init))?(?:\.\d+)?$")
    LOG_FILES = re.compile(r"^postgres/pg_wal/[0-9A-F]{24}$")
    # about 600 KB for each row, so that it does not fit into the table's own pages
    FILLER = "(SELECT string_agg(md5(i || name), '') FROM generate_series(1, 20000) i)"

    def sql(self, text: str) -> str:
        """Run one statement as the app's own database user."""
        return self.exec("database", "psql", "-U", "immich", "-d", "immich", "-v", "ON_ERROR_STOP=1", "-qtAc", text)

    def rows(self) -> dict[str, int]:
        """Count the rows of every table, and prove that each file the database names is there."""
        lost = self.sql("SELECT oid::regclass FROM pg_class WHERE pg_relation_filenode(oid) IS NOT NULL "
                        "AND (pg_stat_file(pg_relation_filepath(oid), true)).size IS NULL")  # fmt: skip
        assert not lost, f"the database has no file for {lost.split()}"
        count = "query_to_xml(format('SELECT count(*) AS n FROM %I.%I', schemaname, tablename), false, true, '')"
        out = self.sql(f"SELECT schemaname || '.' || tablename || '=' || (xpath('/row/n/text()', {count}))[1]::text "
                       "FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')")  # fmt: skip
        return {table: int(n) for table, _, n in (line.rpartition("=") for line in out.splitlines())}

    def unused_files(self) -> dict[str, int]:
        """Return the files of dropped tables; Postgres empties them at once and removes them at a checkpoint."""
        folder = "'base/' || (SELECT oid FROM pg_database WHERE datname = current_database())"
        out = self.sql(f"SELECT {folder} || '/' || f || '=' || (pg_stat_file({folder} || '/' || f, true)).size "
                       f"FROM pg_ls_dir({folder}) f WHERE f ~ '^[0-9]+$' AND f NOT IN (SELECT "
                       "pg_relation_filenode(oid)::text FROM pg_class WHERE pg_relation_filenode(oid) IS NOT NULL)")  # fmt: skip
        return {f"postgres/{path}": int(size) for path, _, size in (line.rpartition("=") for line in out.splitlines())}

    def expired(self, paths: set[str]) -> set[str]:
        """Return the write-ahead logs from before the last checkpoint: what they held is in the table files."""
        oldest = "postgres/pg_wal/" + self.sql("SELECT pg_walfile_name(redo_lsn) FROM pg_control_checkpoint()").strip()
        assert self.LOG_FILES.search(oldest), oldest
        return {p for p in paths if self.LOG_FILES.search(p) and p < oldest}

    def add(self, name: str) -> None:
        """Insert one row."""
        self.sql("CREATE TABLE IF NOT EXISTS hull_test (name text PRIMARY KEY, filler text)")
        self.sql(f"INSERT INTO hull_test SELECT name, {self.FILLER} FROM (VALUES ('{name}')) v(name)")

    def names(self) -> set[str]:
        """Return the rows, and prove that the app's own tables are there."""
        assert int(self.sql('SELECT count(*) FROM "user"')) == 1  # the admin StackHull made at install
        damaged = self.sql(f"SELECT name FROM hull_test WHERE filler IS DISTINCT FROM {self.FILLER}")
        assert not damaged, f"not what was written: {damaged.split()}"
        return set(self.sql("SELECT name FROM hull_test").split())


class Vaultwarden(AppData):
    """Users invited on the admin page."""

    cookie = ""

    def admin(self, method: str, path: str, body: bytes | None = None) -> bytes:
        """Send an admin request; sign in only when needed, since Vaultwarden limits the sign-ins."""
        for _ in range(2):
            status, _, data = self.http(method, path, body, {"Cookie": self.cookie, "Content-Type": "application/json"})
            if status == 200:
                return data
            status, headers, _ = self.http("POST", "/admin", urlencode({"token": self.secret("admin_token")}).encode(),
                                           {"Content-Type": "application/x-www-form-urlencoded"})  # fmt: skip
            self.cookie = (headers.get("Set-Cookie") or "").split(";")[0]
            assert self.cookie.startswith("VW_ADMIN="), f"the admin sign-in answered {status}"
        raise AssertionError(f"{method} {path} is refused after an admin sign-in")

    def add(self, name: str) -> None:
        """Invite one user."""
        self.admin("POST", "/admin/invite", json.dumps({"email": f"{PREFIX}{name}@example.com"}).encode())

    def names(self) -> set[str]:
        """Return the invited users."""
        mails = [u["email"] for u in json.loads(self.admin("GET", "/admin/users"))]
        return {m.removeprefix(PREFIX).removesuffix("@example.com") for m in mails if m.startswith(PREFIX)}


class Sabnzbd(AppData):
    """Categories, which SABnzbd writes to its ini file."""

    def api(self, **query: str) -> Any:
        """Call the API with the key StackHull holds."""
        query |= {"output": "json", "apikey": self.secret("api_key")}
        status, _, data = self.http("GET", "/api?" + urlencode(query))
        assert status == 200, f"the API answered {status}"
        return json.loads(data)

    def add(self, name: str) -> None:
        """Make one category."""
        self.api(mode="set_config", section="categories", keyword=PREFIX + name, name=PREFIX + name)

    def names(self) -> set[str]:
        """Return the categories."""
        return {c.removeprefix(PREFIX) for c in self.api(mode="get_cats")["categories"] if c.startswith(PREFIX)}


_DOCX = {
    "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType='
    '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
    "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>',
    "word/document.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r>'
    "<w:t>TEXT</w:t></w:r></w:p></w:body></w:document>",
}


class Paperless(AppData):
    """Documents that need the sidecars: Tika reads both, Gotenberg turns the Word file (LibreOffice) and the mail
    (Chromium) into a PDF."""

    def api(self, method: str, path: str, body: bytes | None = None, kind: str = "application/json") -> bytes:
        """Call the API as the admin StackHull made."""
        import stackhull.links.verify as verify

        headers = {"Host": "localhost:8000", "Accept": "application/json", "Content-Type": kind}
        status, _, data = self.http(method, path, body, headers | verify.basic("admin", self.secret("admin_password")))
        assert status == 200, f"{method} {path} answered {status}: {data[:300]!r}"
        return data

    def upload(self, title: str, filename: str, content: bytes) -> None:
        """Post one file and wait until Paperless has taken it in."""
        edge = "hull-test-boundary"
        body = (f'--{edge}\r\nContent-Disposition: form-data; name="title"\r\n\r\n{title}\r\n'
                f'--{edge}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n").encode() + content + f"\r\n--{edge}--\r\n".encode()  # fmt: skip
        self.api("POST", "/api/documents/post_document/", body, f"multipart/form-data; boundary={edge}")
        deadline = time.monotonic() + 240
        while title not in self.documents():
            if time.monotonic() > deadline:
                tasks = json.loads(self.api("GET", "/api/tasks/"))
                tasks = tasks["results"] if isinstance(tasks, dict) else tasks  # 3.6 answers in pages
                converter = "\n".join(self.rt.docker.logs(container_name(self.m.id, "gotenberg"), tail=40))
                raise AssertionError(f"{filename} was not taken in: {[t for t in tasks if 'mail' not in str(t)[:200]]}"
                                     f"\nGotenberg says:\n{converter}")  # fmt: skip
            time.sleep(3)

    def documents(self) -> dict[str, dict[str, Any]]:
        """Return the documents by title."""
        return {d["title"]: d for d in json.loads(self.api("GET", "/api/documents/?page_size=100"))["results"]}

    def add(self, name: str) -> None:
        """Upload a Word file and a mail that hold the name."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for path, text in _DOCX.items():
                z.writestr(path, text.replace("TEXT", f"Word text {name}"))
        self.upload(f"{PREFIX}{name}.word", f"{name}.docx", buf.getvalue())
        mail = (f"From: a@example.com\r\nTo: b@example.com\r\nSubject: Mail {name}\r\nMIME-Version: 1.0\r\n"
                "Date: Mon, 01 Jun 2026 10:00:00 +0000\r\nMessage-ID: <" + name + "@example.com>\r\n"
                f"Content-Type: text/html; charset=utf-8\r\n\r\n<html><body><p>Mail text {name}</p></body></html>\r\n")  # fmt: skip
        self.upload(f"{PREFIX}{name}.mail", f"{name}.eml", mail.encode())

    def names(self) -> set[str]:
        """Return the names whose two documents are there, each with its text and a PDF that opens."""
        found: dict[str, set[str]] = {}
        for title, doc in self.documents().items():
            name, _, kind = title.removeprefix(PREFIX).rpartition(".")
            assert f"{kind} text {name}" in doc["content"].lower(), f"{title} has the text {doc['content']!r}"
            assert self.api("GET", f"/api/documents/{doc['id']}/download/").startswith(b"%PDF")
            found.setdefault(name, set()).add(kind)
        assert all(kinds == {"word", "mail"} for kinds in found.values()), found
        return set(found)


KINDS: dict[str, type[AppData]] = {
    "code-server": CodeServer, "immich": Immich, "vaultwarden": Vaultwarden, "sabnzbd": Sabnzbd,
    "paperless": Paperless,
}  # fmt: skip


def data_of(rt: Any, manifest: Any) -> AppData:
    """Return the data class for an app."""
    return KINDS.get(manifest.id, Files)(rt, manifest)
