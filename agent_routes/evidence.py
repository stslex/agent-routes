"""Private, consent-scoped evidence next to the ownership journal. No worker entry point."""

import fcntl
import hashlib
import os
import subprocess
import time
import uuid
from collections import Counter
from pathlib import Path

from pydantic import Field, TypeAdapter

from . import config, history, ownership, test_reports
from .permissions import digest


class Verification(config.Schema):
    workflow: config.Slug
    check: config.Slug
    variant: config.Slug = "default"
    environment: str = Field(min_length=1, max_length=100)
    inputs: list[str] = Field(default_factory=list, max_length=64)
    env: list[str] = Field(default_factory=list, max_length=64)
    junit: list[str] = Field(default_factory=list, max_length=64)
    ctrf: list[str] = Field(default_factory=list, max_length=64)
    request_id: config.Slug | None = None


def path(project, workflow, consent):
    TypeAdapter(config.Slug).validate_python(workflow)
    return ownership.folder(project) / ("delivery-" + digest([workflow, consent]) + ".json")


def load(project, workflow, consent):
    location = path(project, workflow, consent)
    if not location.exists():
        return {"version": 1, "workflow": workflow, "revisions": [], "checks": [], "decisions": []}
    db = history.read_json(location)
    if db["version"] != 1 or db["workflow"] != workflow:
        raise ValueError("Unsupported evidence ledger.")
    return db


def save(project, consent, db):
    config.write_json(path(project, db["workflow"], consent), db)


def criteria(db):
    return db["revisions"][-1]["criteria"] if db["revisions"] else {}


def requires_review(db, row):
    """A required criterion can reference a review as a result or as evidence."""
    return bool(row["reviews"]) and any(
        c["required"]
        and not c.get("removed")
        and (
            row["task"] in c["tasks"]
            or row["owner"] == "route" and row["task"] in c["reviews"] and row["reviews"] in c["tasks"]
        )
        for c in criteria(db).values()
    )


def extra(project, files, env):
    return {
        "files": {
            p: hashlib.sha256(test_reports.read(project, p, 16 * 1024**2)).hexdigest()
            for p in files
        },
        "environment": digest(
            {k: os.environ.get(k) for k in set(env) | {"JAVA_HOME", "ANDROID_HOME"}}
        ),
    }


def execute(project, spec, argv, *, imported=False, host=None):
    """Publish a pending attempt first. A crash or lost response cannot resurrect a green run."""
    from . import coordination, workspace

    if not imported and not argv:
        raise ValueError("Supply the local command after --.")
    paths = [("junit", p) for p in spec.junit] + [("ctrf", p) for p in spec.ctrf]
    if imported and not paths:
        raise ValueError("Choose a local report.")
    request = digest([spec.model_dump(), argv, imported])
    key = spec.request_id or uuid.uuid4().hex
    with ownership.locked(project):
        host = host or coordination.local_host(project, spec.workflow)
        _, policy, consent, graph = coordination._access(project, host, spec.workflow)
        db = load(project, spec.workflow, consent)
        for previous in db["checks"]:
            if previous["id"] == key:
                if previous["request"] != request:
                    raise ValueError("Check request ID already used.")
                return previous
        row = {
            "id": key,
            "request": request,
            "command_digest": digest(argv),
            "name": spec.check,
            "variant": spec.variant,
            "environment": spec.environment,
            "inputs": spec.inputs,
            "env": spec.env,
            "source": "import" if imported else "host_command",
            "actor": "local",
            "started": time.time(),
            "state": "pending",
            "exit_code": None,
            "tests": {},
            "artifacts": [],
            "criteria": {},
            "attempts": [],
            "graph": graph.revision if graph else None,
        }
        for k, c in criteria(db).items():
            if any((v["name"], v["variant"]) == (spec.check, spec.variant) for v in c["checks"]):
                row["criteria"][k] = c["version"]
        tasks = {task for k in row["criteria"] for task in criteria(db)[k]["tasks"]}
        for r in ownership.load(project)["attempts"]:
            if (
                r["workflow"] == spec.workflow
                and r["consent"] == consent
                and coordination.matches_host(r, host)
                and r["task"] in tasks
                and r["state"] in ("ready", "accepted")
            ):
                row["attempts"].append({k: r[k] for k in ("task", "handle", "generation")})
        db["checks"].append(row)
        save(project, consent, db)
    lock = None
    try:
        # Distinct from the short project publication lock. Concurrent report writers
        # could otherwise both claim the same artifact.
        if paths:
            lock = (ownership.folder(project) / "host-reports.lock").open("a")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        row["tree"] = workspace.inputs(Path(project), source=policy._source)
        row["external"] = extra(project, spec.inputs, spec.env)
        before = {} if imported else test_reports.collect(project, paths)[0]
        if not imported:
            row["exit_code"] = subprocess.run(
                argv,
                cwd=project,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            ).returncode
        row["after"] = workspace.inputs(Path(project), source=policy._source)
        row["external_after"] = extra(project, spec.inputs, spec.env)
        if imported:
            row["state"] = "unverified"
        elif row["exit_code"]:
            row["state"] = "failed" if row["exit_code"] > 0 else "interrupted"
        elif row["tree"] != row["after"] or row["external"] != row["external_after"]:
            row["state"] = "inputs_changed"
        else:
            row["state"] = "passed"
        if paths:
            try:
                _, cases, artifacts = test_reports.collect(project, paths, before)
                row.update(
                    report_version=2,
                    tests=cases,
                    artifacts=artifacts,
                    counts=dict(Counter(cases.values())),
                )
                if row["state"] == "passed" and any(v != "passed" for v in cases.values()):
                    row["state"] = (
                        "failed" if {"failed", "error"} & set(cases.values()) else "incomplete"
                    )
            except (OSError, ValueError) as exc:
                row["report_error"] = (
                    "ambiguous_reports"
                    if isinstance(exc, test_reports.AmbiguousReports)
                    else "missing_or_invalid"
                )
                if row["state"] == "passed":
                    row["state"] = "invalid_report"
    except BlockingIOError:
        row["state"] = "report_writer_busy"
    except KeyboardInterrupt:
        row["state"] = "interrupted"
    except (OSError, ValueError, subprocess.TimeoutExpired):
        row["state"] = "invalid_inputs_or_command"
    finally:
        if lock:
            lock.close()
    row["finished"] = time.time()
    with ownership.locked(project):
        db = load(project, spec.workflow, consent)
        index = next(i for i, v in enumerate(db["checks"]) if v["id"] == key)
        try:
            if coordination.access(project, host, spec.workflow)[2] != consent:
                raise ValueError("Expired consent.")
        except (ValueError, OSError):
            db["checks"][index]["state"] = "access_changed"
            save(project, consent, db)
            raise ValueError("Access changed during verification.") from None
        db["checks"][index] = row
        save(project, consent, db)
    return row
