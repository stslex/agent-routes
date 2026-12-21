"""One explicit child per failed assignment. A confirmation never fans out the route."""

import fcntl
import hmac
import re
import secrets
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import (
    config,
    delegation,
    history,
    identity,
    jobs,
    permissions,
    sandbox,
    workspace,
)

INVALID = "Cannot verify the original assignment. Start a new run with separate approval."
NOTICE = "The original request may already have incurred charges. Retrying consumes additional quota or money."
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError)


def _saved(folder):
    try:
        return history.read_json(folder / "identity.json")
    except (OSError, ValueError):
        return None


def eligibility(run, worker, saved):
    if "managed" in run:
        return "Review this attempt locally and preview a fresh managed node."
    if not run["finished"]:
        return "Wait for all workers in the run to finish."
    if worker["state"] != "failed":
        return f"Only failed workers can be retried. This worker is {worker['state']}."
    if problem := identity.reason(saved):
        return problem + " Start a new run with separate approval."
    if any(saved[key] != run.get(key) for key in ("project", "host", "phase", "route", "competing", "snapshot")):
        return INVALID
    if any(saved[key] != worker.get(key) for key in ("integration", "model", "effort", "review_role", "budget")):
        return INVALID
    return ""


def describe(run, number):
    worker = run["workers"][number - 1]
    folder = history.directory(run["id"], number)
    saved = _saved(folder)
    if problem := eligibility(run, worker, saved):
        return problem
    try:
        receipt = history.read_json(folder / "retry.json")
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return INVALID
    else:
        if isinstance(receipt, dict) and receipt.get("pending"):
            return "Retry creation is pending. Reuse the same confirmation in the original host if interrupted."
        return "A retry was already requested. Check Activity for the separate attempt."
    scope = "filtered snapshot and full review diff" if run["phase"] == "review" else "filtered snapshot"
    diagnostic = f"{worker['error']}\n" if worker.get("provider_diagnostic") and worker.get("error") else ""
    return (
        f"{diagnostic}{worker['name']} · {saved['integration']} · {saved['model']} · {saved['effort']}\n"
        f"{saved['auth']} · {saved['budget']} · recipient {saved['recipient_fingerprint'][:12]}\n"
        f"{scope} · {saved['review_role'] or run['phase']}. {NOTICE}\n"
        f"Return to {run['host']} with the original task, title and paths. Request routes_retry_preview "
        f"for {run['id']} worker {number}. Check the preview and explicitly confirm in that host."
    )


def _parent(run_id, worker, task, host):
    folder = history.directory(run_id, worker)
    run = history.status(run_id)
    if host != run.get("host") or not config.load().host_allowed(run["project"], host):
        raise permissions.PlanError("Use the original host with its current project grant.")
    saved = _saved(folder)
    if problem := eligibility(run, run["workers"][worker - 1], saved):
        raise permissions.PlanError(problem)
    if saved["task_digest"] != permissions.digest(task.model_dump()):
        raise permissions.PlanError("Resupply the exact original goal, title and assigned paths.")
    if str(jobs._root(run["project"])) != run["project"]:
        raise permissions.PlanError(INVALID)
    return run, saved


def _check(run, saved, task, batch, *, prepare=False):
    # Compare against the original scheduling limit in all three stages.
    # Admission still reads the current live limit.
    settings = delegation.restore(config.load(), run, {saved["integration"]})
    project, key = run["project"], saved["integration"]
    route = settings.routes.get(run["route"])
    if not settings.host_allowed(project, run["host"]) or not route or not route.enabled or key not in route.members:
        raise permissions.PlanError("Host access or route membership changed. Request a fresh run.")
    target = settings.targets[key]
    phase = run["phase"]
    spec = {
        "integration": key, "task": task.model_dump(), "target": target.worker_settings(),
        "level": route.level(key, target, phase),
        "review_role": route.role(key) if phase == "review" else None,
    }
    recipients = permissions.assess(settings, project, [spec], prepare=prepare)
    permissions.require(recipients)
    backend = sandbox.backend()
    if hasattr(backend, "preflight"):
        backend.preflight([spec])
    current = identity.record({**run, "timeout": settings.timeout_minutes}, spec, recipients[key],
                              jobs._launch_settings(run, settings), batch)
    if problem := identity.reason(saved, current):
        raise permissions.PlanError(problem + " Request a new run with separate approval.")
    return settings, spec, recipients, current


def _rebuild(run, saved, task):
    with tempfile.TemporaryDirectory() as temp:
        batch = Path(temp).resolve()
        workspace.prepare(batch, Path(run["project"]), run["base"])
        return _check(run, saved, task, batch)


@contextmanager
def _lock(folder):
    with (folder / "retry.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def claim_child(info):
    """Do not start if a replay rolled back or replaced this pending reservation."""
    folder = history.directory(info["parent_run"], info["parent_worker"])
    with _lock(folder):
        path = folder / "retry.json"
        if not path.exists():
            return False
        receipt = history.read_json(path)
        if receipt["child"] != info["id"]:
            return False
        if receipt.get("pending"):
            config.write_json(path, {"child": info["id"]})
        return True


def _existing_child(folder):
    """Reconcile an interrupted reservation while holding the parent worker lock."""
    receipt = folder / "retry.json"
    if not receipt.exists():
        return None
    data = history.read_json(receipt)
    child = data["child"]
    if not re.fullmatch(r"[a-f0-9]{16}", child):
        raise permissions.PlanError(INVALID)
    if not data.get("pending"):
        return child
    # A supervisor must claim the receipt under this same lock before doing
    # any work. A late process cannot claim a rolled-back reservation.
    batch = history.RUNS / child
    if batch.is_symlink() or (batch / "1").is_symlink() or (batch / "running").exists():
        raise permissions.PlanError(INVALID)
    if batch.exists():
        if (batch / "run.json").exists():
            info = history.read_json(batch / "run.json")
            if info.get("parent_run") != folder.parent.name or str(info.get("parent_worker")) != folder.name:
                raise permissions.PlanError(INVALID)
        (batch / "run.json").unlink(missing_ok=True)
        if (batch / "1").is_dir():
            for name in ("spec.json", "status.json"):
                (batch / "1" / name).unlink(missing_ok=True)
            (batch / "1").rmdir()
        batch.rmdir()
    receipt.unlink()
    return None


def preview(run_id, worker, task, *, host="codex"):
    try:
        run, saved = _parent(run_id, worker, task, host)
        folder = history.directory(run_id, worker)
        with _lock(folder):
            if child := _existing_child(folder):
                raise permissions.PlanError(f"Retry already requested. Check attempt {child}.")
            _, _, recipients, _ = _rebuild(run, saved, task)
            preview_id = secrets.token_hex(32)
            config.write_json(folder / "retry-preview.json", {
                "token": permissions.digest(preview_id), "identity": permissions.digest(saved),
                "expires": time.time() + 600,
            })
        previous = run["workers"][worker - 1]
        return {
            "allowed": True, "reason": "", "preview_id": preview_id, "warning": NOTICE,
            "previous_diagnostic": previous.get("error") if previous.get("provider_diagnostic") is True else None,
            "parent_run": run_id, "parent_worker": worker, "name": run["workers"][worker - 1]["name"],
            "recipient_id": saved["recipient_fingerprint"][:12], "quota": "Unknown",
            "network": recipients[saved["integration"]].network,
            "read_scope": "Filtered repository snapshot" + (" and full diff" if run["phase"] == "review" else ""),
            "paths": task.paths,
            **{k: saved[k] for k in ("project", "host", "phase", "integration", "auth", "budget",
                                       "model", "effort", "review_role", "review_policy")},
        }
    except ERRORS as error:
        return {"allowed": False, "reason": str(error) if isinstance(error, permissions.PlanError) else INVALID}


def confirm(run_id, worker, task, preview_id, *, host="codex", confirmed=False):
    if confirmed is not True:
        raise permissions.PlanError("Show the retry preview and obtain explicit confirmation.")
    try:
        run, saved = _parent(run_id, worker, task, host)
        folder = history.directory(run_id, worker)
        with _lock(folder):
            ticket = history.read_json(folder / "retry-preview.json")
            if not hmac.compare_digest(ticket["token"], permissions.digest(preview_id)) or (
                ticket["identity"] != permissions.digest(saved)
            ):
                raise permissions.PlanError("The preview changed. Request a new retry preview.")
            receipt = folder / "retry.json"
            if child := _existing_child(folder):
                return history.status(child)
            if time.time() > ticket["expires"]:
                raise permissions.PlanError("Retry preview expired. Preview the worker again.")
            settings, spec, recipients, _ = _rebuild(run, saved, task)
            child = uuid.uuid4().hex[:16]
            config.write_json(receipt, {"child": child, "pending": True})
            parent = {"parent_run": run_id, "parent_worker": worker, "attempt": run.get("attempt", 1) + 1}
            try:
                return jobs.enqueue(settings, Path(run["project"]), run["route"], run["phase"], [spec],
                                    recipients, permissions.digest(saved), host, run["base"], run["competing"],
                                    run_id=child, parent=parent)
            except ERRORS:
                _existing_child(folder)
                raise
    except permissions.PlanError:
        raise
    except ERRORS:
        raise permissions.PlanError(INVALID) from None


def dispatch(info, stored, batch):
    """Revalidate the supervisor's actual staged copy, never a sibling's task or report."""
    task = jobs.Task.model_validate(stored["task"])
    run, saved = _parent(info["parent_run"], info["parent_worker"], task, info["host"])
    receipt = history.read_json(history.directory(info["parent_run"], info["parent_worker"]) / "retry.json")
    if receipt.get("pending") or receipt["child"] != info["id"] or stored["preview_id"] != permissions.digest(saved):
        raise permissions.PlanError(INVALID)
    if any(info[k] != run[k] for k in ("phase", "project", "base", "route", "competing", "snapshot")):
        raise permissions.PlanError(INVALID)
    settings, spec, recipients, _ = _check(run, saved, task, batch, prepare=True)
    recipient = recipients[spec["integration"]]
    current = identity.record(info, spec, recipient, jobs._launch_settings(info, settings), batch)
    return {**info, "spec": spec, "identity": current, "credentials": recipient.credentials}
