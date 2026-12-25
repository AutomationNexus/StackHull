#!/usr/bin/python3
"""StackHull: write this Proxmox node's vzdump backup status for Alloy's textfile collector.

Installed as /usr/local/sbin/hull-backup-metrics and run by hull-backup-metrics.timer, as root (pvesh needs it).
It reads the cluster's backup jobs, this node's guests (templates left out), the backups on the jobs' storages and the recent vzdump
tasks, and writes (atomically) one .prom file:

  hull_backup_last_success_timestamp_seconds{vmid,storage}  newest backup of the guest on that storage
  hull_backup_last_result{vmid}                             1: the newest vzdump run of the guest succeeded, 0: failed
  hull_backup_job_covered{vmid}                             1: an enabled job backs the guest up, 0: none does
  hull_backup_expected_interval_seconds{vmid}               the longest gap between two runs of its jobs' schedules

An alert fires when a guest's newest backup is older than its expected interval plus a margin, so a weekly job is
not reported as late after a day. A schedule this script cannot read (a date part such as ``*-*-01 02:00``) sets no
expected interval for its guests: a guarded guess would either page early or never.
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile

TEXTFILE_DIR = "@TEXTFILE_DIR@"
OUT = "hull_backup.prom"
TASK_LIMIT = 200
DAY = 86400
WEEK = 7 * DAY
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_KEYWORDS = {"minutely": 60, "hourly": 3600, "daily": DAY, "weekly": WEEK, "monthly": 31 * DAY,
             "quarterly": 92 * DAY, "semiannually": 184 * DAY, "yearly": 366 * DAY, "annually": 366 * DAY}
_FINISHED = re.compile(r"Finished Backup of VM (\d+)")
_FAILED = re.compile(r"Backup of VM (\d+) failed")


def pvesh(path, **params):
    """Return ``pvesh get`` of ``path`` as JSON."""
    cmd = ["pvesh", "get", path, "--output-format", "json"]
    for key, value in params.items():
        cmd += [f"--{key}", str(value)]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120).stdout
    return json.loads(out or "null")


def _expand(spec, top):
    """Return the set of values a calendar field (``*``, ``a,b``, ``a..b``, ``a/s``, ``*/s``) selects in 0..top-1."""
    picked = set()
    for part in spec.split(","):
        base, _, step = part.partition("/")
        step = int(step) if step else 1
        if base in ("*", ""):
            start, end = 0, top - 1
        elif ".." in base:
            a, b = base.split("..", 1)
            start, end = int(a), int(b)
        else:
            start = int(base)
            end = top - 1 if step > 1 or "/" in part else start
        picked.update(range(start, end + 1, max(step, 1)))
    return {v for v in picked if 0 <= v < top}


def _days(spec):
    picked = set()
    for part in spec.split(","):
        if ".." in part:
            a, b = (_DAYS.index(x[:3]) for x in part.split("..", 1))
            picked.update(range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)])
        else:
            picked.add(_DAYS.index(part[:3]))
    return picked


def _max_gap(values, cycle):
    ordered = sorted(values)
    if not ordered:
        return cycle
    gaps = [b - a for a, b in zip(ordered, ordered[1:], strict=False)] + [ordered[0] + cycle - ordered[-1]]
    return max(gaps)


def interval(schedule):
    """Return the longest gap, in seconds, between two runs of a PVE calendar-event schedule; ``None`` if unreadable."""
    text = (schedule or "").strip().lower()
    if text in _KEYWORDS:
        return _KEYWORDS[text]
    try:
        tokens = text.split()
        days = set(range(7))
        if tokens and tokens[0][:3] in _DAYS:
            days = _days(tokens.pop(0))
        clock = tokens[-1] if tokens else "00:00"
        if "-" in clock or len(tokens) > 1:
            return None  # a date part (monthly on a day, a fixed date): not read here
        hour = clock.split(":", 1)[0] if ":" in clock else clock
        hours = _expand(hour, 24)
        if len(days) == 7:
            return _max_gap(hours, 24) * 3600
        return _max_gap(days, 7) * DAY
    except (ValueError, IndexError):
        return None


def _ids(text):
    return {int(v) for v in re.split(r"[,\s]+", str(text or "")) if v.isdigit()}


def main():
    """Write the textfile; return the exit status."""
    node = socket.gethostname().split(".", 1)[0]
    # a template never runs and never changes, so it needs no backup job and none is reported as missing
    guests = {int(g["vmid"]): g for g in pvesh("/cluster/resources", type="vm")
              if g.get("node") == node and not int(g.get("template") or 0)}  # fmt: skip
    covered, gap, storages = {}, {}, set()
    for job in pvesh("/cluster/backup") or []:
        if not int(job.get("enabled", 1)) or (job.get("node") and job["node"] != node):
            continue
        if int(job.get("all", 0)):
            members = set(guests) - _ids(job.get("exclude"))
        elif job.get("pool"):
            members = {v for v, g in guests.items() if g.get("pool") == job["pool"]}
        else:
            members = _ids(job.get("vmid")) & set(guests)
        # older jobs keep ``dow`` and ``starttime`` instead of a calendar-event ``schedule``
        every = interval(job.get("schedule") or f"{job.get('dow', '')} {job.get('starttime', '')}".strip())
        if job.get("storage"):
            storages.add(job["storage"])
        for vmid in members:
            covered[vmid] = 1
            if every is not None:  # an unreadable schedule says nothing about how late a backup is
                gap[vmid] = min(gap.get(vmid, every), every)
    try:
        for item in pvesh("/cluster/backup-info/not-backed-up") or []:
            if int(item["vmid"]) in guests:
                covered.setdefault(int(item["vmid"]), 0)
    except (subprocess.SubprocessError, KeyError, ValueError):
        pass
    last = {}
    for storage in sorted(storages):
        try:
            content = pvesh(f"/nodes/{node}/storage/{storage}/content", content="backup") or []
        except subprocess.SubprocessError:
            continue
        for vol in content:
            vmid = int(vol.get("vmid") or 0)
            if vmid in guests:
                key = (vmid, storage)
                last[key] = max(last.get(key, 0), int(vol.get("ctime") or 0))
    result = {}
    for task in pvesh(f"/nodes/{node}/tasks", typefilter="vzdump", limit=TASK_LIMIT) or []:
        if "endtime" not in task:
            continue  # still running
        ok = task.get("status") == "OK"
        if str(task.get("id") or "").isdigit():
            result.setdefault(int(task["id"]), int(ok))
            continue
        try:
            lines = pvesh(f"/nodes/{node}/tasks/{task['upid']}/log", limit=5000) or []
        except subprocess.SubprocessError:
            continue
        for line in lines:
            text = str(line.get("t", ""))
            if (m := _FINISHED.search(text)):
                result.setdefault(int(m.group(1)), 1)
            elif (m := _FAILED.search(text)):
                result.setdefault(int(m.group(1)), 0)
    out = ["# HELP hull_backup_last_success_timestamp_seconds Newest backup of the guest on the storage.",
           "# TYPE hull_backup_last_success_timestamp_seconds gauge"]
    out += [f'hull_backup_last_success_timestamp_seconds{{vmid="{v}",storage="{s}"}} {t}'
            for (v, s), t in sorted(last.items())]
    out += ["# HELP hull_backup_last_result 1 when the newest vzdump run of the guest succeeded.",
            "# TYPE hull_backup_last_result gauge"]
    out += [f'hull_backup_last_result{{vmid="{v}"}} {r}' for v, r in sorted(result.items()) if v in guests]
    out += ["# HELP hull_backup_job_covered 1 when an enabled backup job covers the guest.",
            "# TYPE hull_backup_job_covered gauge"]
    out += [f'hull_backup_job_covered{{vmid="{v}"}} {covered.get(v, 0)}' for v in sorted(guests)]
    out += ["# HELP hull_backup_expected_interval_seconds Longest gap between two runs of the guest's jobs.",
            "# TYPE hull_backup_expected_interval_seconds gauge"]
    out += [f'hull_backup_expected_interval_seconds{{vmid="{v}"}} {g}' for v, g in sorted(gap.items())]
    os.makedirs(TEXTFILE_DIR, mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=TEXTFILE_DIR, prefix=".hull_backup.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write("\n".join(out) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(TEXTFILE_DIR, OUT))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        print(f"hull-backup-metrics: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
