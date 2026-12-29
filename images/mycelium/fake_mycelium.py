"""Answer the two questions spore-smb asks Mycelium for a listing, so its share can be tested without an account."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

FILE = "movies/Example (2000)/Example (2000).mkv"


class Handler(BaseHTTPRequestHandler):
    """One film: the list, and its size."""

    def do_GET(self) -> None:
        """Answer the list or the size, and 404 for everything else."""
        if self.path == "/spore-nfs/tree":
            answer = {"entries": [{"token": "t0", "path": FILE}]}
        elif self.path == "/spore-nfs/size/t0":
            answer = {"size": 1_000_000}
        else:
            self.send_error(404)
            return
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


HTTPServer(("127.0.0.1", 8088), Handler).serve_forever()
