"""Data an app keeps itself, for ``test_backup_restore_real.py``: add a named entry, then list the names.

Each class writes the way a user of that app would (its API, its database), so a restore or a new version that
loses or cannot read the data is seen. An app without a class of its own gets ``Files``.
"""

from __future__ import annotations

import http.client
import io
import json
import time
import zipfile
from typing import Any
from urllib.parse import urlencode

from stackhull.lifecycle.health import _address, container_name

PREFIX = "hull-test-"


class AppData:
    """One installed app and the entries the test put into it."""

    def __init__(self, rt: Any, manifest: Any) -> None:
        self.rt, self.m = rt, manifest

    def add(self, name: str) -> None:
        """Store one entry called ``name``."""
        raise NotImplementedError

    def names(self) -> set[str]:
        """Return the names of the test's entries the app has now."""
        raise NotImplementedError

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


class Files(AppData):
    """Files in the first config folder of the main container, written and read inside it."""

    @property
    def folder(self) -> str:
        """Return the mount target the files go to."""
        return next(m.target for m in self.m.containers.main.mounts if m.kind == "config")

    def add(self, name: str) -> None:
        """Write a file that holds its own name."""
        self.exec("main", "sh", "-c", 'printf %s "$1" > "$0/$1"', self.folder, PREFIX + name)

    def names(self) -> set[str]:
        """Return the names the files hold."""
        out = self.exec("main", "sh", "-c", f'for f in "$0"/{PREFIX}*; do [ -f "$f" ] && cat "$f" && echo; done; true',
                        self.folder)  # fmt: skip
        return {line.removeprefix(PREFIX) for line in out.split()}


class Immich(AppData):
    """Rows in the Postgres container."""

    def sql(self, text: str) -> str:
        """Run one statement as the app's own database user."""
        return self.exec("database", "psql", "-U", "immich", "-d", "immich", "-v", "ON_ERROR_STOP=1", "-qtAc", text)

    def add(self, name: str) -> None:
        """Insert one row."""
        self.sql("CREATE TABLE IF NOT EXISTS hull_test (name text PRIMARY KEY)")
        self.sql(f"INSERT INTO hull_test VALUES ('{name}')")

    def names(self) -> set[str]:
        """Return the rows, and prove that the app's own tables are there."""
        assert int(self.sql('SELECT count(*) FROM "user"')) == 1  # the admin StackHull made at install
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
                raise AssertionError(f"{filename} was not taken in: {[t for t in tasks if 'mail' not in str(t)[:200]]}")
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
    "immich": Immich, "vaultwarden": Vaultwarden, "sabnzbd": Sabnzbd, "paperless": Paperless,
}  # fmt: skip


def data_of(rt: Any, manifest: Any) -> AppData:
    """Return the data class for an app."""
    return KINDS.get(manifest.id, Files)(rt, manifest)
