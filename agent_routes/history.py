"""Read the local job store without loading providers, MCP or Qt."""

import fcntl
import json
import re
import time
from pathlib import Path

from . import discovery

STATE = discovery.state_home(Path.home()) / "agent-routes"
RUNS = STATE / "runs"
DONE = {"done", "cancelled", "failed", "interrupted"}
# A list can skip a pruned or malformed entry. Direct status lookups still fail.
_UNREADABLE_RUN = (FileNotFoundError, ValueError, KeyError, TypeError)
_RUN_ID = re.compile(r"[a-f0-9]{16}")


def read_json(path):
    return json.loads(path.read_bytes())


def directory(run_id, number=None):
    if not _RUN_ID.fullmatch(run_id) or not (RUNS / run_id / "run.json").is_file():
        raise ValueError("Unknown run. Call routes_status.")
    root = RUNS / run_id
    if number is not None:
        if type(number) is not int or not (root / str(number) / "status.json").is_file():
            raise ValueError("Unknown worker")
        root /= str(number)
    return root


def mark_partial_tokens(worker):
    tokens = worker.get("tokens")
    if isinstance(tokens, dict) and worker["state"] in ("failed", "cancelled", "interrupted"):
        tokens["partial"] = True


def supervisor_alive(batch):
    # Only the supervisor creates and owns the exclusive lock. Readers must
    # neither create the file nor exclude one another during a probe.
    try:
        with (batch / "running").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def status(run_id):
    batch = directory(run_id)
    info = read_json(batch / "run.json")
    paths = [batch / str(i) / "status.json" for i in range(1, info["count"] + 1)]
    jobs = [read_json(path) for path in paths]
    if (any(w["state"] not in DONE for w in jobs) and time.time() - info["created"] > 10
            and not supervisor_alive(batch)):
        # The supervisor may have published final states and released the lock
        # between our first read and the probe. Only mark remaining work lost.
        jobs = [read_json(path) for path in paths]
        for w in jobs:
            if w["state"] not in DONE:
                w["state"] = "interrupted"
                mark_partial_tokens(w)
    info["workers"] = jobs
    info["finished"] = all(w["state"] in DONE for w in jobs)
    info["completed"] = sum(w["state"] == "done" for w in jobs)
    info["queued"] = sum(w["state"] == "queued" for w in jobs)
    if info.get("phase") == "review":
        if "diff_bytes" in info:
            for worker in jobs:
                worker["diff_bytes"] = info["diff_bytes"]
        info["review_incomplete"] = info["finished"] and info["completed"] < info["count"]
    return info


def _entries():
    entries, pending = [], []
    try:
        folders = list(RUNS.iterdir())
    except FileNotFoundError:
        return [], []
    for folder in folders:
        if not _RUN_ID.fullmatch(folder.name):
            continue
        path = folder / "run.json"
        try:
            entries.append((path.stat().st_mtime_ns, folder.name))
        except FileNotFoundError:
            # Publication inside a batch doesn't change the parent RUNS stamp.
            pending.append(path)
        except NotADirectoryError:
            continue
    return sorted(entries, reverse=True), pending


def scan():
    """Unordered accounting scan. Preserve gaps that recent activity can skip."""
    try:
        folders = list(RUNS.iterdir())
    except FileNotFoundError:
        return
    for folder in folders:
        if not _RUN_ID.fullmatch(folder.name):
            continue
        try:
            run = status(folder.name)
            if run["id"] != folder.name or any(
                worker["worker"] != i for i, worker in enumerate(run["workers"], 1)
            ):
                raise ValueError("Inconsistent history identifiers")
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            yield None
        else:
            yield run


def recent(limit=25, *, include=None):
    entries, _ = _entries()
    runs = []
    for _, run_id in entries:
        if limit is not None and len(runs) >= limit:
            break
        try:
            run = status(run_id)
            if include is None or include(run):
                runs.append(run)
        except _UNREADABLE_RUN:
            continue
    return runs


class ActivityRuns:
    """One polling consumer's view of recent runs and all older active runs."""

    def __init__(self, limit=25, refresh_seconds=10):
        self.limit = limit
        self.refresh_seconds = refresh_seconds
        self._runs = []
        self._finished = set()
        self._active = {}
        self._pending = []
        self._stamp = None
        self._refresh_at = 0

    def invalidate(self):
        self._refresh_at = 0

    def _scan(self):
        entries, pending = _entries()
        runs, finished, active = [], set(), {}
        for mtime, key in entries:
            # Remember only the identity of archived runs. Reload the recent
            # window even when finished, as skill decisions can change it.
            if len(runs) >= self.limit and (mtime, key) in self._finished:
                finished.add((mtime, key))
                continue
            try:
                run = status(key)
            except _UNREADABLE_RUN:
                continue
            if not run["finished"]:
                active[key] = mtime
            elif all(w["state"] != "interrupted" for w in run["workers"]):
                # Interruption is inferred from a missing lock and may be transient.
                finished.add((mtime, key))
            if len(runs) < self.limit or not run["finished"]:
                runs.append(run)
        self._finished, self._active, self._pending = finished, active, pending
        return runs

    def _poll(self):
        # The supervisor can exit without updating a file. Always probe live
        # runs, and re-sort if snapshot publication changed their run.json.
        updates = {}
        for key, mtime in self._active.items():
            updates[key] = status(key)
            if (RUNS / key / "run.json").stat().st_mtime_ns != mtime:
                return None
        for key, run in updates.items():
            if run["finished"]:
                del self._active[key]
        runs = (updates.get(r["id"], r) for r in self._runs)
        return [r for i, r in enumerate(runs) if i < self.limit or not r["finished"]]

    def read(self):
        """Reuse the same read-only list on idle ticks. Publish a new list on every scan."""
        try:
            entry = RUNS.stat()
            stamp = (entry.st_ino, entry.st_mtime_ns, entry.st_nlink)
        except FileNotFoundError:
            stamp = None
        now = time.monotonic()
        scan = stamp != self._stamp or now >= self._refresh_at
        if not scan and not any(p.is_file() for p in self._pending):
            if not self._active:
                return self._runs
            try:
                updated = self._poll()
            except _UNREADABLE_RUN:
                # A batch may have been pruned mid-read. Refill the recent window.
                updated = None
            if updated is not None:
                self._runs = updated
                return updated

        self._runs = self._scan()
        self._stamp = stamp
        self._refresh_at = now + self.refresh_seconds
        return self._runs
