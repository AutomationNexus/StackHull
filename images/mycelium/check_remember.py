"""Run in the image: a size TorBox's file server gave once answers the next questions, for that release only."""

import os
import struct
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SIZE = 50 * 2**20
refusal = 0  # the status of an error page, or 0 while the server answers
size = SIZE


class FileServer(BaseHTTPRequestHandler):
    """Gives the size of the film, or refuses as long as `refusal` is set."""

    def do_HEAD(self) -> None:
        """Give the size of the film, or of the error page."""
        self.send_response(refusal or 200)
        self.send_header("Content-Length", str(2250 if refusal else size))
        self.end_headers()

    def log_message(self, *args: object) -> None:
        """Say nothing."""


server = ThreadingHTTPServer(("127.0.0.1", 0), FileServer)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/film"

data = tempfile.mkdtemp()
os.environ["DB_PATH"] = f"{data}/requests.db"
import app  # noqa: E402  (/app/app.py of the image; it opens its database at once)
import mp4_faststart  # noqa: E402

fsh = Path(data, "fsh")
mp4_faststart.init(fsh)
mp4_faststart.build_and_cache = lambda cdn_url, token: False  # nothing asks in the background
links: list[str] = []  # the titles a link was fetched for
app.catbox.materialize = lambda token: links.append(token) or url
client = app.app.test_client()


def ask(token: str, **headers: str) -> tuple[int, str | None, bool]:
    """Ask for a film as after a restart; the last value tells if a link was fetched for it."""
    app._spore_cold_sizes.clear()
    app._spore_alive_cache.clear()
    links.clear()
    answer = client.head(f"/spore-stream/{token}", headers=headers)
    return answer.status_code, answer.headers.get("Content-Length"), bool(links)


def must(got: object, wanted: object, what: str) -> None:
    """End with an error unless both are the same."""
    if got != wanted:
        raise SystemExit(f"{what}: {got}, not {wanted}")


for token in ("mp4", "mkv"):
    app.db.insert_virtual_item(token, "A" * 40, "magnet:?xt=x", token, "movie")
app.db.save_spore_tracks("mkv", {"preferred_audio_idx": 0})
fsh.joinpath("mkv.fsh").write_bytes(struct.pack(">QQQQ", 0, 0, SIZE, 0))  # what Mycelium keeps for a film that is no MP4

refusal = 400
must(ask("mp4")[0], 502, "a refusal")
must(list(fsh.glob("*.size")), [], "a refused size is kept")
refusal = 0
must(ask("mp4"), (200, str(SIZE), True), "the first question")
must(ask("mkv")[::2], (302, True), "the first question for an MKV")
refusal = 503
for token in ("mp4", "mkv"):
    must(ask(token), (200, str(SIZE), False), f"the second question for {token}")
refusal = 0
must(ask("mp4", Range="bytes=0-9")[2], True, "a question for a part gets a link")
links.clear()
client.get("/spore-stream/mkv", headers={"Range": "bytes=0-9"})
must(links, ["mkv"], "reading a film gets a link")

size = SIZE + 1  # the release changes while the link is fetched, so the size can't be tied to one of them
fsh.joinpath("mp4.size").unlink()


def swap(token: str) -> str:
    """Fetch a link and take another release for the title."""
    app.db.update_virtual_item_upgrade(token, "c" * 40, "magnet:?xt=z", None, None)
    return url


plain, app.catbox.materialize = app.catbox.materialize, swap
must(ask("mp4")[:2], (200, str(SIZE + 1)), "a release that changes meanwhile")
must(fsh.joinpath("mp4.size").exists(), False, "its size is kept")
app.catbox.materialize = plain
must(ask("mp4"), (200, str(SIZE + 1), True), "the question after it")

size = SIZE + 2  # another release of the film
app.db.update_virtual_item_upgrade("mp4", "b" * 40, "magnet:?xt=y", None, None)
must(ask("mp4"), (200, str(SIZE + 2), True), "the first question after the release changed")
must(ask("mp4"), (200, str(SIZE + 2), False), "the second question after the release changed")

old = time.time() - 8 * 86400
os.utime(fsh / "mp4.size", (old, old))
must(ask("mp4")[2], True, "a size of last week is asked for again")
fsh.joinpath("mp4.size").write_text("damaged")
must(ask("mp4"), (200, str(SIZE + 2), True), "a damaged file")
must(list(fsh.glob("*.tmp")), [], "a half-written file is left")
print("a size is asked for once, and again for another release")
