"""Answer what spore-smb asks Mycelium, so its share can be tested without an account."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIZE = 48 * 2**20  # three of the 16 MB parts the share keeps for each file
FILES = {"t0": "movies/Example (2000)/Example (2000).mkv"}
FILES |= {f"m{n}": f"movies/Many/{n}.mkv" for n in range(40)}


class Handler(BaseHTTPRequestHandler):
    """The list, the sizes and the content (ones, so that zeros are a fault) of all files."""

    def answer(self, status: int, length: int, body: bytes = b"") -> None:
        """Send a status, a Content-Length and the body."""
        self.send_response(status)
        self.send_header("Content-Length", str(length))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self) -> None:
        """Give the size of a file."""
        self.answer(200, SIZE)

    def do_GET(self) -> None:
        """Answer the list, a size or a part of a file, and 404 for everything else."""
        if self.path == "/spore-nfs/tree":
            body = json.dumps({"entries": [{"token": t, "path": p} for t, p in FILES.items()]}).encode()
            self.answer(200, len(body), body)
        elif self.path.startswith("/spore-nfs/size/"):
            body = json.dumps({"size": SIZE}).encode()
            self.answer(200, len(body), body)
        elif self.path.startswith("/spore-stream/"):
            start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
            self.answer(206, end - start + 1, b"\1" * (end - start + 1))
        else:
            self.send_error(404)


ThreadingHTTPServer(("127.0.0.1", 8088), Handler).serve_forever()
