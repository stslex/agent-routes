"""One private journal and stable kernel lock per canonical project across all hosts."""

import fcntl
import re
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from . import config, history, permissions

Error = permissions.PlanError
ACTIVE = {"reserved", "queued", "running", "ready", "unknown"}


def folder(project):
    return history.RUNS.parent / "coordination-v1" / permissions.digest(project)


def load(project):
    path = folder(project) / "journal.json"
    return history.read_json(path) if path.exists() else {"attempts": [], "receipts": {}}


def locked(project):
    return locked_digest(permissions.digest(project))


@contextmanager
def locked_digest(key):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("Invalid project key.")
    root = history.RUNS.parent / "coordination-v1" / key
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(project, journal):
    config.write_json(folder(project) / "journal.json", journal)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def intersects(paths, other):
    for first in paths:
        for second in other:
            a, b = Path(normalize(first)), Path(normalize(second))
            if a.is_relative_to(b) or b.is_relative_to(a):
                return True
    return False


def logical(outcome):
    words = re.findall(r"\w+", normalize(outcome))
    if not words:
        raise Error("Describe the expected result in words.")
    return permissions.digest(words), sorted({permissions.digest(w) for w in words if len(w) > 2})


def update(row, state, *, at=None):
    row.update(state=state, updated=time.time() if at is None else at)
    row["events"].append([state, row["updated"]])


def reconcile(journal):
    for row in journal["attempts"]:
        if row["owner"] != "route" or row["state"] not in ("queued", "running", "reserved"):
            continue
        try:
            run = history.status(row["handle"])
        except (ValueError, FileNotFoundError):
            if time.time() - row["created"] > 10:
                update(row, "unknown", at=row["created"] + 10)
            continue
        if run.get("managed", {}).get("generation") != row["generation"]:
            update(row, "unknown", at=row["updated"])
        elif run["finished"]:
            workers = run["workers"]
            if any(w["state"] == "interrupted" or w.get("uncertain") for w in workers):
                state = "unknown"
            elif all(w["state"] == "done" for w in workers):
                state = "ready"
            elif any(w.get("stale") for w in workers):
                state = "stale"
            elif all(w["state"] == "cancelled" for w in workers):
                state = "cancelled"
            else:
                state = "failed"
            # Read-only projections may reconcile before the journal is saved.
            # Use the group event, never the reader's clock, in acceptance proofs.
            finished = max(w.get("finished_at") or w["updated"] for w in workers)
            update(row, state, at=finished)
        elif row["state"] == "queued" and any(w["state"] != "queued" for w in run["workers"]):
            started = min(
                w.get("started_at") or w["updated"] for w in run["workers"] if w["state"] != "queued"
            )
            update(row, "running", at=started)


def lookup(journal, handle, generation):
    for row in journal["attempts"]:
        if row["handle"] == handle and row["generation"] == generation:
            return row
    raise Error("Unknown reservation or generation.")


@contextmanager
def ordinary(project):
    # Share the publication lock even on first opt-in. No ownership decisions
    # are made about the contents of ordinary prompts.
    with locked(project):
        journal = load(project)
        reconcile(journal)
        if any(row["state"] in ACTIVE for row in journal["attempts"]):
            raise Error("Managed work is active here. Finish or resolve it before ordinary start or retry.")
        yield


class Duplicate(Error):
    def __init__(self, row):
        self.row = row
        super().__init__("Duplicate result or overlapping writes. Join " + row["handle"])


def check(project, journal, node, key, words, version, *, renew=False, goal=None):
    for run in history.scan():
        if run and run.get("checkout", run["project"]) == project and "managed" not in run and not run["finished"]:
            raise Error("Wait for the existing ordinary run to finish.")
    previous = None
    same_task = None
    for row in journal["attempts"]:
        same = (node.workflow_id, node.task_id) == (row["workflow"], row["task"])
        # A library template fixes the outcome text. A freshly authorized
        # manual run can request a different goal on the very same tree.
        # Keep active reservations, retries and identical goals protected.
        if (goal and row.get("goal_digest") and row["goal_digest"] != goal
                and row["workflow"] != node.workflow_id and row["state"] == "accepted"):
            continue
        if same and row["logical"] != key:
            raise Error("Task ID already describes a different result.")
        if same:
            same_task = row
        if same or row["logical"] == key:
            previous = row
        if row["state"] in ACTIVE:
            if row["logical"] == key or intersects(node.writes, row["writes"]):
                raise Duplicate(row)
            other = set(row["words"])
            if words and len(other & set(words)) >= 0.7 * len(other | set(words)) and not node.separation:
                raise Error("Possible duplicate. Join " + row["handle"] + " or explain separation.")
        elif not same and row["state"] == "accepted" and row["logical"] == key and row["inputs"] == version:
            raise Error("Already accepted. Reuse " + row["handle"])
    # An earlier acceptance must not hide a newer reservation or point a
    # concurrent start at a superseded generation.
    if same_task and same_task["state"] == "accepted" and not renew:
        raise Error("Already accepted. Reuse " + same_task["handle"])
    previous = same_task or previous
    if previous and previous["state"] != "accepted" and not previous.get("retry_approved"):
        raise Error("Review the last attempt locally and approve a retry before previewing again.")
    return (previous["generation"] + 1) if previous else 1


@contextmanager
def capacity(project, group, limits):
    """Nonblocking kernel slots. A waiter holds neither lock between polls."""
    from contextlib import ExitStack

    root = folder(project)
    with ExitStack() as stack:
        # Identical local group IDs share subscription slots even across repositories.
        for directory, name, count in (
            (root, "project", limits.parallel),
            (root.parent, "group-" + group, limits.groups[group]),
        ):
            for i in range(count):
                lock = (directory / f"{name}.{i}").open("a")
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    lock.close()
                else:
                    stack.enter_context(lock)
                    break
            else:
                yield False
                return
        yield True


def resolve(project, handle, generation, action):
    """Local only. Never infer provider cancellation from timeout or lock loss."""
    with locked(project):
        journal = load(project)
        reconcile(journal)
        row = lookup(journal, handle, generation)
        if action == "release" and row["state"] in ("unknown", "ready", "reserved"):
            if row["owner"] == "route" and history.supervisor_alive(history.RUNS / handle):
                raise Error("Wait for the supervisor to exit.")
            update(row, "rejected")
        elif action == "retry" and row["state"] in ("rejected", "failed", "cancelled", "stale"):
            row["retry_approved"] = True
        else:
            raise Error("Resolve unknown outcomes first. Active workers must stop before release.")
        save(project, journal)
        return {"state": row["state"], "retry_approved": bool(row.get("retry_approved"))}
