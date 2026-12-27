"""Tell a session when something StackHull waits for in another project has moved.

``upstream-waits.json`` lists the open requests. ``end`` runs when a session ends: it asks
GitHub and saves the answer, because nobody sees the output of a hook at that point. ``start``
runs when a session starts and prints the saved answer, or asks first when there is none.
A failed request is reported as "not checked", never as "nothing new".
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAITS = HERE / "upstream-waits.json"
MAX_AGE = 24 * 3600


def saved_path(waits: Path = WAITS) -> Path:
    """Return the file outside the repository that keeps the last answer of this clone."""
    name = hashlib.sha256(str(waits).encode()).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"stackhull-upstream-waits-{name}.json"


def fetch(path: str) -> dict:
    """Read one public GitHub API path."""
    request = urllib.request.Request(  # noqa: S310 - fixed https address
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "upstream-waits"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - fixed https address
        return json.load(response)


def check(waits: list[dict], get=fetch) -> list[str]:
    """Return one line for each wait that moved or could not be checked."""
    lines = []
    for wait in waits:
        name = f"{wait['repo']}#{wait['issue']}"
        news = []
        try:
            issue = get(f"repos/{wait['repo']}/issues/{wait['issue']}")
            if issue["state"] == "closed":
                news.append(f"the request is closed ({issue.get('state_reason') or 'no reason given'})")
            elif issue["comments"]:
                news.append(f"the request is open and has {issue['comments']} comment(s)")
            tag = get(f"repos/{wait['repo']}/releases/latest")["tag_name"]
            if tag != wait["release"]:
                news.append(f"release {tag} is out (last looked at: {wait['release']})")
        except (OSError, ValueError, KeyError) as exc:
            news.append(f"not checked ({type(exc).__name__})")
        if news:
            lines.append(f"{name}: {'; '.join(news)}. Waiting for: {wait['waiting_for']} Then: {wait['then']}")
    return lines


def main(mode: str) -> int:
    """Run the hook; it never fails a session."""
    saved = saved_path()
    lines = None
    if mode == "start":
        try:
            if time.time() - saved.stat().st_mtime < MAX_AGE:
                lines = json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lines = None
    if lines is None:
        lines = check(json.loads(WAITS.read_text(encoding="utf-8")))
        saved.write_text(json.dumps(lines), encoding="utf-8")
    if mode == "start" and lines:
        print("Upstream news to tell the maintainer (.claude/hooks/upstream-waits.json):")
        print("\n".join(f"- {line}" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "start"))
