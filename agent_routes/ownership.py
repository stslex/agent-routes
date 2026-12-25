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


def matches_host(record, host) -> bool:
    """Legacy host-less records bind only to Codex; explicit records must match."""
    if "host" in record:
        return record["host"] == host
    return host == "codex"


def folder(project):
    return history.RUNS.parent / "coordination-v1" / permissions.digest(project)


def load(project):
    path = folder(project) / "journal.json"
    return history.read_json(path) if path.exists() else {"attempts": [], "receipts": {}}


@contextmanager
def locked(project, *, expected_host=None):
    with locked_digest(permissions.digest(project)):
        if expected_host is not None:
            from . import coordination

            coordination.require_host(project, expected_host)
        yield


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
        managed = run.get("managed")
        if not isinstance(managed, dict) or managed.get("generation") != row["generation"]:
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


def check(project, journal, node, key, words, version, *, renew=False, goal=None, consent=None, host=None):
    for run in history.scan():
        if run and run.get("checkout", run["project"]) == project and "managed" not in run and not run["finished"]:
            raise Error("Wait for the existing ordinary run to finish.")
    previous = None
    same_task = None
    same_gen = 0
    logical_gen = 0
    # Generated command IDs change with consent. A prior acceptance cannot
    # be reused by the new run. Manual IDs still protect identical goals.
    command = journal.get("commands", {}).get(node.workflow_id, {})
    scoped_run = consent is not None and command.get("consent") == consent
    for row in journal["attempts"]:
        same = (node.workflow_id, node.task_id) == (row["workflow"], row["task"])
        # A library template fixes the outcome text. A freshly authorized
        # manual run can request a different goal on the very same tree.
        # Keep active reservations, retries and identical goals protected.
        if (goal and row.get("goal_digest") and row["goal_digest"] != goal
                and row["workflow"] != node.workflow_id and row["state"] == "accepted"):
            continue
        row_host = row.get("host", "codex")
        same_host = host is None or matches_host(row, host)
        same_consent = consent is None or row.get("consent") == consent
        if row["state"] in ACTIVE:
            other = set(row["words"])
            near = bool(
                words
                and len(other & set(words)) >= 0.7 * len(other | set(words))
                and not node.separation
            )
            if not same_host:
                if same or row["logical"] == key or intersects(node.writes, row["writes"]) or near:
                    raise Error(
                        f"Active reservation {row['handle']} (attempt {row['generation']}) belongs to previous host "
                        f"{row_host}. Reconcile and release it locally with coordinate release."
                    )
            else:
                if same and row["logical"] != key:
                    raise Error("Task ID already describes a different result.")
                if row["logical"] == key or intersects(node.writes, row["writes"]):
                    raise Duplicate(row)
                if near:
                    raise Error("Possible duplicate. Join " + row["handle"] + " or explain separation.")
        if not same_host or (
            row["state"] not in ACTIVE and not same_consent
            and (row["state"] != "accepted" or same or scoped_run)
        ):
            if same:
                same_gen = max(same_gen, row["generation"])
            elif row["logical"] == key:
                logical_gen = max(logical_gen, row["generation"])
            continue
        if same and row["logical"] != key:
            raise Error("Task ID already describes a different result.")
        if same:
            same_task = row
            same_gen = max(same_gen, row["generation"])
        if same or row["logical"] == key:
            previous = row
            if row["logical"] == key:
                logical_gen = max(logical_gen, row["generation"])
        if row["state"] not in ACTIVE and not same and row["state"] == "accepted" and row["logical"] == key and row["inputs"] == version:
            raise Error("Already accepted. Reuse " + row["handle"])
    # An earlier acceptance must not hide a newer reservation or point a
    # concurrent start at a superseded generation.
    if same_task and same_task["state"] == "accepted" and not renew:
        raise Error("Already accepted. Reuse " + same_task["handle"])
    previous = same_task or previous
    if previous and previous["state"] != "accepted":
        retry_ok = bool(previous.get("retry_approved")) and (
            consent is None or previous.get("consent") == consent
        )
        if not retry_ok:
            raise Error("Review the last attempt locally and approve a retry before previewing again.")
    return (same_gen + 1) if same_gen else ((logical_gen + 1) if logical_gen else 1)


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


def resolve(project, handle, generation, action, *, expected_host=None):
    """Local only. Never infer provider cancellation from timeout or lock loss."""
    with locked(project, expected_host=expected_host):
        journal = load(project)
        reconcile(journal)
        row = lookup(journal, handle, generation)
        if action == "release" and row["state"] in ("unknown", "ready", "reserved"):
            if row["owner"] == "route" and history.supervisor_alive(history.RUNS / handle):
                raise Error("Wait for the supervisor to exit.")
            update(row, "rejected")
        elif action == "retry" and row["state"] in ("rejected", "failed", "cancelled", "stale"):
            from . import coordination

            try:
                saved, policy = coordination.read_policy(project)
            except FileNotFoundError:
                _, policy, saved_consent = coordination.access(
                    project, expected_host or row.get("host", "codex"), row["workflow"]
                )
            else:
                saved_consent = permissions.digest({**saved, "paused": False})
            if row["consent"] != saved_consent or not matches_host(row, policy.host):
                raise Error("Cannot approve retry for an attempt from a previous host or consent.")
            row["retry_approved"] = True
        else:
            raise Error("Resolve unknown outcomes first. Active workers must stop before release.")
        save(project, journal)
        return {"state": row["state"], "retry_approved": bool(row.get("retry_approved"))}
