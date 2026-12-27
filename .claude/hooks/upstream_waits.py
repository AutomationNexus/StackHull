"""Tell a session when something StackHull waits for in another project has moved.

``upstream-waits.json`` lists the open requests with the state a maintainer last looked at.
``end`` runs when a session ends: it asks GitHub and saves the answers, because nobody sees the
output of a hook at that point. ``start`` compares the saved answers with the list and prints what
moved; it asks GitHub itself for an entry without an answer from the last 24 hours. A failed
request never replaces an answer, and is reported as "not checked", never as "nothing new".
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

WAITS = Path(__file__).resolve().parent / "upstream-waits.json"
SAVED = Path.home() / ".cache" / "stackhull-dev" / "upstream-waits.json"  # not the shared temp folder
MAX_AGE = 24 * 3600
DEADLINE = 8  # seconds for all requests together; the hook itself is stopped after 15
_TAG = re.compile(r"[A-Za-z0-9._+-]{1,40}")


def fetch(path: str) -> dict:
    """Read one public GitHub API path."""
    request = urllib.request.Request(  # noqa: S310 - fixed https address
        f"https://api.github.com/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "upstream-waits"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 - fixed https address
        return json.load(response)


def key(wait: dict) -> str:
    """Return the name of one entry."""
    return f"{wait['repo']}#{wait['issue']}"


def ask(waits: list[dict], get=fetch, deadline: float = DEADLINE) -> dict[str, dict]:
    """Ask GitHub about all entries at once; an entry without a full answer is left out."""
    answers: dict[str, dict] = {}

    def one(wait: dict) -> None:
        try:
            issue = get(f"repos/{wait['repo']}/issues/{wait['issue']}")
            tag = str(get(f"repos/{wait['repo']}/releases/latest")["tag_name"])
            answers[key(wait)] = {
                "closed": issue["state"] == "closed",
                "comments": int(issue["comments"]),
                "release": tag if _TAG.fullmatch(tag) else "with an unusual name",
                "at": time.time(),
            }
        except Exception:  # noqa: S110, BLE001 - no answer is shown as "not checked"
            pass

    threads = [threading.Thread(target=one, args=(wait,), daemon=True) for wait in waits]
    end = time.monotonic() + deadline
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    return dict(answers)


def load(path: Path) -> dict[str, dict]:
    """Return the saved answers that are well formed and not too old."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return {
            name: {"closed": bool(a["closed"]), "comments": int(a["comments"]), "release": str(a["release"]), "at": a["at"]}
            for name, a in saved.items()
            if 0 <= time.time() - a["at"] < MAX_AGE
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def save(path: Path, answers: dict[str, dict]) -> None:
    """Save the answers; a folder that cannot be written only means asking again."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(answers), encoding="utf-8")
    except OSError:
        pass


def news(waits: list[dict], answers: dict[str, dict]) -> list[str]:
    """Return one line for each entry that moved or has no answer."""
    lines = []
    for wait in waits:
        answer = answers.get(key(wait))
        if answer is None:
            lines.append(f"{key(wait)}: not checked, GitHub did not answer.")
            continue
        moved = []
        if answer["closed"]:
            moved.append("the request is closed")
        if answer["comments"] > wait["comments"]:
            moved.append(f"{answer['comments'] - wait['comments']} new comment(s)")
        if answer["release"] != wait["release"]:
            moved.append(f"release {answer['release']} is out (last looked at: {wait['release']})")
        if moved:
            lines.append(f"{key(wait)}: {'; '.join(moved)}. Waiting for: {wait['waiting_for']} Then: {wait['then']}")
    return lines


def main(mode: str) -> int:
    """Run the hook."""
    waits = json.loads(WAITS.read_text(encoding="utf-8"))
    answers = load(SAVED)
    todo = [wait for wait in waits if mode == "end" or key(wait) not in answers]
    if todo:
        answers |= ask(todo)
        save(SAVED, answers)
    if mode == "start" and (lines := news(waits, answers)):
        print("Upstream news to tell the maintainer (.claude/hooks/upstream-waits.json):")
        print("\n".join(f"- {line}" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "start"))
