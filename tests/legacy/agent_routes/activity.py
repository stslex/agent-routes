"""Local, opt-in display fields. Never expose the task prompt or raw tool inputs."""

import json
import re
from collections import Counter, defaultdict, deque
from functools import lru_cache
from pathlib import Path

from . import history

PHASE = {"implement": "Implementation", "investigate": "Investigation", "review": "Review"}
ACTIONS = {"read", "edit", "write", "move", "delete", "execute", "think", "search", "fetch", "mcp"}
STATES = {"completed", "failed", "pending", "in_progress", "running", "cancelled"}


REDACT = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:password|api[_-]?key|token|secret)\s*[:=]\s*\S+|(?:gh[pousr]_|sk-|AIza)[\w-]{15,})"
)
ALIASES = {
    "done": "completed",
    "error": "failed",
    "denied": "failed",
    "rejected": "failed",
    "canceled": "cancelled",
}


def clean(value, cap):
    # Redact first so truncation cannot hide a credential from the pattern.
    text = "".join(c for c in str(value) if c in "\n\t" or c.isprintable())
    return REDACT.sub("[redacted]", text)[:cap]


def tool_status(raw):
    if not isinstance(raw, str):
        return ""
    state = ALIASES.get(raw, raw)
    return state if state in STATES else ""


def basename(path):
    name = Path(str(path or "").replace("\\", "/")).name
    name = " ".join(clean(name, 255).split())
    return "" if name in {".", ".."} else name


def short_label(value):
    value = str(value or "")
    if not value.isprintable() or REDACT.search(value):
        return ""
    text = " ".join(value.split())
    if re.search(
        r"(?i)(?:bearer\s|(?:api[_-]?key|password|secret|token)\s*[:=]|https?://|[/\\]|\bsk-|\bgh[pousr]_|\bAIza)",
        text,
    ):
        return ""
    return text[:80]


def identity(run, worker):
    project = "No files" if run.get("source") == "prompt" else basename(run.get("project"))
    fallback = f"{PHASE.get(run['phase'], 'Task')} · {run['id'][:6]}"
    return {"project": project, "task": short_label(worker.get("task")) or fallback}


class _Log:
    """Incrementally read a shared run log. Each worker keeps its own bounded tail."""

    def __init__(self, count):
        self.count = count
        self.offset = 0
        self.stamp = None
        self.steps = defaultdict(lambda: deque(maxlen=100))
        self.totals = Counter()

    def update(self, path, stamp):
        if self.stamp == stamp:
            return
        size, _ = stamp
        if self.stamp and size <= self.stamp[0]:
            self.offset = 0
            self.steps.clear()
            self.totals.clear()
        with path.open("rb") as stream:
            stream.seek(self.offset)
            while stream.tell() < size:
                line = stream.readline(min(65536, size - stream.tell()))
                if not line.endswith(b"\n"):
                    if len(line) == 65536:
                        # Larger than any tool event. Skip corrupt data without
                        # allocating an unbounded line or stalling future reads.
                        self.offset = stream.tell()
                        continue
                    break  # Retry a partial final write on the next append.
                self.offset = stream.tell()
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict) and event.get("event") == "tool":
                    self.record(event)
        self.stamp = stamp

    def record(self, event):
        number = event.get("worker")
        when = event.get("time")
        if type(number) is not int or number < 1 or (self.count is not None and number > self.count):
            return
        if type(when) not in (int, float) or not 0 <= when < 253402300800:
            return
        files = event.get("files")
        name = files[0] if isinstance(files, list) and files else ""
        tool = event.get("tool")
        self.steps[number].appendleft(
            {
                "time": when,
                "tool": tool if isinstance(tool, str) and tool in ACTIONS else "tool",
                "state": tool_status(event.get("status")),
                "file": basename(name) if isinstance(name, str) else "",
            }
        )
        self.totals[number] += 1


@lru_cache(maxsize=32)
def _log(path, device, inode, count):
    return _Log(count)


def event_window(run, number, limit=100, *, count=None):
    path = history.RUNS / run / "events.jsonl"
    try:
        entry = path.stat()
        log = _log(path, entry.st_dev, entry.st_ino, count)
        log.update(path, (entry.st_size, entry.st_mtime_ns))
    except OSError:
        return [], 0
    return list(log.steps[number])[:limit], log.totals[number]


def display_order(row, created=None):
    """Keep running work visible, then show waiting batches oldest first."""
    if row["state"] == "queued":
        return (1, row["started"] if created is None else created)
    return (2 if row["state"] in history.DONE else 0, 0)


def elapsed(run, worker, end):
    if worker.get("never_started"):
        return 0
    return max(0, int(end - worker.get("started_at", run["created"])))


def details(run, worker, *, include_steps=True):
    usage = worker.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    used, size = usage.get("used"), usage.get("size")
    if type(used) is not int or type(size) is not int or not (0 <= used and 0 < size):
        used, size = 0, 0
    return {
        **identity(run, worker),
        "toolStatus": tool_status(worker.get("tool_status")),
        "used": used,
        "size": size,
        "started": worker.get("started_at", run["created"]),
        "steps": event_window(run["id"], worker["worker"], 5, count=run.get("count"))[0] if include_steps else [],
    }
