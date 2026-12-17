"""Small, line-delimited worker snapshots for desktop bars."""

import json
import time

from . import activity, history

MAX_ROWS = 6


def summarize(runs, now: float, *, details=False) -> dict:
    active, recent = [], []
    failed = 0
    for index, run in enumerate(runs):
        for worker in run["workers"]:
            state = worker["state"]
            running = state not in history.DONE
            if index == 0 and state in {"failed", "interrupted"}:
                failed += 1
            if not running and len(recent) >= MAX_ROWS:
                continue
            files = worker.get("files")
            filename = activity.basename(files[0]) if files else ""
            end = (
                now if running else worker.get("finished_at") or worker.get("updated") or run["created"]
            )
            # Allowlist display fields. Do not copy model IDs, paths, prompts or raw errors.
            row = {
                "run": run["id"],
                "worker": worker["worker"],
                "route": run["name"],
                "name": worker["name"],
                "phase": run["phase"],
                "state": state,
                "effort": worker["effort"],
                "tool": worker.get("tool") or "",
                "file": filename,
                "elapsed": max(0, int(end - run["created"])),
            }
            if details:
                row.update(activity.details(run, worker))
            if row["tool"] not in activity.ACTIONS:
                row["tool"] = "tool" if row["tool"] else ""
            (active if running else recent).append(row)
    return {
        "active": len(active),
        "failed": failed,
        "phase": active[0]["phase"] if active else "idle",
        "workers": active + recent[: max(0, MAX_ROWS - len(active))],
    }


def emit(watch: bool, *, details=False):
    """Reuse one process. Idle ticks only stat the runs directory."""
    previous = None
    last_stamp = None
    refresh = 0
    runs = []
    while True:
        try:
            stamp = history.RUNS.stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        if stamp != last_stamp or time.monotonic() >= refresh:
            # Scan on launch or new directory, then once more in case the
            # directory appeared just before its run.json was published.
            runs = [
                r
                for i, r in enumerate(history.recent(limit=None))
                if i < MAX_ROWS or not r["finished"]
            ]
            refresh = time.monotonic() + (1 if stamp != last_stamp else 60)
            last_stamp = stamp
        elif previous["active"]:
            try:
                runs = [history.status(r["id"]) if not r["finished"] else r for r in runs]
            except (FileNotFoundError, ValueError):
                # The history directory can outlive its metadata during cleanup.
                refresh = 0
                continue
        else:
            time.sleep(1)
            continue
        snapshot = summarize(runs, time.time(), details=details)
        if snapshot != previous:
            print(json.dumps(snapshot, separators=(",", ":")), flush=True)
        if not watch:
            return
        previous = snapshot
        time.sleep(1)
