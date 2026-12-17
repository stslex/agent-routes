"""Read the local job store without loading providers, MCP or Qt."""

import fcntl
import json
import os
import re
import time
from pathlib import Path

STATE = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "agent-routes"
RUNS = STATE / "runs"
DONE = {"done", "cancelled", "failed", "interrupted"}


def read_json(path):
    return json.loads(path.read_bytes())


def directory(run_id, number=None):
    if not re.fullmatch(r"[a-f0-9]{16}", run_id) or not (RUNS / run_id / "run.json").is_file():
        raise ValueError("Unknown run. Call routes_status.")
    root = RUNS / run_id
    if number is not None:
        if type(number) is not int or not (root / str(number) / "status.json").is_file():
            raise ValueError("Unknown worker")
        root /= str(number)
    return root


def status(run_id):
    batch = directory(run_id)
    info = read_json(batch / "run.json")
    jobs = [read_json(batch / str(i) / "status.json") for i in range(1, info["count"] + 1)]
    if any(w["state"] not in DONE for w in jobs) and time.time() - info["created"] > 10:
        # Only the worker creates and owns the exclusive lock. Readers must
        # neither create the file nor exclude one another during a probe.
        try:
            with (batch / "running").open("rb") as f:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            alive = True
        except FileNotFoundError:
            alive = False
        else:
            alive = False
        if not alive:
            for w in jobs:
                if w["state"] not in DONE:
                    w["state"] = "interrupted"
    info["workers"] = jobs
    info["finished"] = all(w["state"] in DONE for w in jobs)
    info["completed"] = sum(w["state"] == "done" for w in jobs)
    return info


def recent(limit=25):
    if not RUNS.exists():
        return []
    entries = []
    for path in RUNS.glob("*/run.json"):
        try:
            entries.append((path.stat().st_mtime_ns, path.parent.name))
        except FileNotFoundError:
            continue
    runs = []
    for _, run_id in sorted(entries, reverse=True):
        if limit is not None and len(runs) >= limit:
            break
        try:
            runs.append(status(run_id))
        except (FileNotFoundError, ValueError):
            # History can be pruned while the desktop scans it. An explicit
            # status(run_id) still reports a missing run to its caller.
            continue
    return runs
