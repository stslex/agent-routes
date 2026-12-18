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
                "elapsed": activity.elapsed(run, worker, end),
            }
            if details:
                row.update(activity.details(run, worker))
            if row["tool"] not in activity.ACTIONS:
                row["tool"] = "tool" if row["tool"] else ""
            if running:
                # Keep the ordering key out of the public, minimal feed.
                active.append((activity.display_order(worker, run["created"]), row))
            else:
                recent.append(row)
    active = [row for _, row in sorted(active, key=lambda pair: pair[0])]
    return {
        "active": len(active),
        "failed": failed,
        "phase": active[0]["phase"] if active else "idle",
        "workers": active + recent[: max(0, MAX_ROWS - len(active))],
    }


def emit(watch: bool, *, details=False):
    """Reuse one process. Idle ticks only stat the runs directory."""
    reader = history.ActivityRuns(limit=MAX_ROWS, refresh_seconds=60)
    previous = None
    last_runs = None
    while True:
        runs = reader.read()
        # A new snapshot can include log changes even when statuses compare equal.
        if runs is not last_runs:
            last_runs = runs
            snapshot = summarize(runs, time.time(), details=details)
            if snapshot != previous:
                print(json.dumps(snapshot, separators=(",", ":")), flush=True)
            previous = snapshot
        if not watch:
            return
        time.sleep(1)
