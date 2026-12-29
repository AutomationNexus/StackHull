"""Run in the image: a refusal by TorBox's file server must not be taken for the size of a film."""

import os
import struct
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SIZE = 50 * 2**20
refusal: int | None = 400  # the status of the 2,250 byte error page, or None while the server answers


class FileServer(BaseHTTPRequestHandler):
    """Refuses the question for the size as long as `refusal` is set, and always gives the content (zeros)."""

    def do_HEAD(self) -> None:
        """Give the size of the film, or of the error page."""
        self.send_response(refusal or 200)
        self.send_header("Content-Length", str(2250 if refusal else SIZE))
        self.end_headers()

    def do_GET(self) -> None:
        """Give the part that was asked for."""
        start, end = map(int, self.headers["Range"].removeprefix("bytes=").split("-"))
        self.send_response(206)
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        self.wfile.write(bytes(end - start + 1))

    def log_message(self, *args: object) -> None:
        """Say nothing."""


server = ThreadingHTTPServer(("127.0.0.1", 0), FileServer)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/film?token=secret"

data = tempfile.mkdtemp()
os.environ["DB_PATH"] = f"{data}/requests.db"
import app  # noqa: E402  (/app/app.py of the image; it opens its database at once)
import mp4_faststart  # noqa: E402

mp4_faststart.init(f"{data}/fsh")
app.catbox.materialize = lambda token: app.catbox._url_cache.setdefault(token, url)  # keeps a link, as the real one does
client = app.app.test_client()


def ask(token: str) -> tuple[int, str | None]:
    """Ask Mycelium for a film the way spore-smb does."""
    answer = client.head(f"/spore-stream/{token}")
    return answer.status_code, answer.headers.get("Content-Length")


def must(true: bool, what: str) -> None:
    """End with an error unless it is true."""
    if not true:
        raise SystemExit(what)


for refusal in (400, 200, 429, 503):  # noqa: B007  (the file server reads it)
    token = f"film{refusal}"
    status, length = ask(token)
    must(status == 502, f"refused with {refusal}: Mycelium answered {status} with the size {length}")
    must(not mp4_faststart.build_and_cache(url, token) and mp4_faststart.load(token) is None, f"{token}: a wrong size is kept")
    busy = refusal in (429, 503)  # the link is still good, and a new one costs calls to TorBox
    must((token in app.catbox._url_cache) == busy, f"{token}: the link is {'dropped' if busy else 'kept'}")
refusal = None
for token in ("film400", "film200", "film429", "film503"):
    must(ask(token) == (200, str(SIZE)), f"{token} does not open at the next try")
# what 0.6.3 may have kept: an error page's size for a film that needs no new header
Path(f"{data}/fsh/old.fsh").write_bytes(struct.pack(">QQQQ", 32, 0, 2250, 32))
must(ask("old") == (200, str(SIZE)), "a wrong size kept by an earlier version is still used")
print("a refused size is an error, and the next try gives the right one")
