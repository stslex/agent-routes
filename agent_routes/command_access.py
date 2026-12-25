"""Explicit, local consent for one installed command across project roots."""

import os
import re
import uuid
from pathlib import Path

from . import config, history, ownership, workflows, workspace
from . import coordination as co
from .permissions import PlanError, digest

PREFIX = "@workflow:"
SCOPE = (
    "Only this installed command, on explicit request in any project. Project restrictions "
    "still apply. Workers read the full filtered tree, including local edits and non-ignored "
    "untracked files. Patch paths limit accepted changes. Without a Git base, review covers all included files."
)
OFF = "Managed coordination is off for this host and project."
STALE = "Workflow or recipients changed. Review command permissions again."


def path(name):
    if not isinstance(name, str) or not re.fullmatch(config.SLUG, name):
        raise PlanError("Choose an installed workflow.")
    return config.CONFIG.parent / "command-access-v1" / (name + ".json")


def block_path(project):
    key = digest(str(workspace._location(Path(project))))
    return config.CONFIG.parent / "command-access-v1" / "blocked" / (key + ".json")


def read(name):
    try:
        return co.SavedPolicy.model_validate(history.read_json(path(name)))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise PlanError("Invalid command permissions. Review this workflow again.") from exc


def _seal(settings, name, policy, *, labels=None, resolved=None):
    if policy.mode != "commands" or policy.recipes:
        raise PlanError("Any project requires an installed command without project recipes.")
    key, graph = workflows.installed(name)
    if set(policy.targets) != {k for n in graph.nodes for k in n.alternatives}:
        raise PlanError("Select exactly the integrations used by this workflow.")
    scoped = policy.model_copy(update={"graph": name, "library": key})
    stamp = co.seal(settings, None, scoped, graph=graph, labels=labels, resolved=resolved)
    return digest([SCOPE, stamp]), scoped, graph


def inspect(name, policy, current):
    labels = {}
    stamp, _, graph = _seal(config.load(), name, policy, labels=labels)
    return {
        "project": "$workflow-" + name,
        "current": current.policy.model_dump() if current else None,
        "proposed": policy.model_dump(),
        "scope": SCOPE,
        "stamp": digest([stamp, current.model_dump() if current else None]),
        "revision": graph.revision,
        "recipients": labels,
        "text": "$workflow-" + name + "\n" + SCOPE,
    }, stamp


def status(settings, name, current):
    if not current:
        return "off"
    if current.paused:
        return "paused"
    try:
        if _seal(settings, name, current.policy)[0] == current.stamp:
            return "commands"
    except (OSError, ValueError) as exc:
        return str(exc)
    return STALE


def manage(name, action, data):
    """Only invoked by the local settings editor. Never create a project grant."""
    with config._catalog_lock():
        if action == "revoke":
            path(name).unlink(missing_ok=True)
            return {"action": action}
        current = read(name)
        if action in ("pause", "resume"):
            if not current:
                raise PlanError("No approval for this command.")
            if action == "resume" and _seal(config.load(), name, current.policy)[0] != current.stamp:
                raise PlanError("Renew consent after changes.")
            current.paused = action == "pause"
            config.write_json(path(name), current.model_dump())
            return {"action": action}
        if action not in ("review-policy", "confirm-policy"):
            raise PlanError("Choose a project for this action.")
        policy = co.Policy.model_validate(data["policy"])
        receipt, stamp = inspect(name, policy, current)
        if action == "review-policy":
            return receipt
        if data.get("stamp") != receipt["stamp"]:
            raise PlanError("Settings changed. Review the policy again.")
        token = current.consent if current and current.stamp == stamp else uuid.uuid4().hex
        saved = co.SavedPolicy(policy=policy, stamp=stamp, consent=token, paused=False)
        config.write_json(path(name), saved.model_dump())
        return {"approved": policy.mode, "host": policy.host, "scope": SCOPE}


def _run(project, workflow):
    run = ownership.load(project).get("commands", {}).get(workflow)
    if not run:
        raise PlanError("Select an installed command with routes_workflow and use its returned workflow_id.")
    return run


def run_host(project, workflow):
    saved = read(_run(project, workflow)["command"])
    if not saved:
        raise PlanError(OFF)
    return saved.policy.host


def _root(settings, project, host):
    if os.path.lexists(co.path(project)) or os.path.lexists(block_path(project)):
        raise PlanError(OFF)
    if project in settings.projects and not settings.host_allowed(project, host):
        raise PlanError(OFF)
    root = Path(project)
    if not root.is_absolute() or str(root) != project:
        raise PlanError("Choose an existing absolute folder.")
    try:
        source = workspace.command_source(project)
        # Compare case and Unicode aliases on macOS, where different strings
        # may refer to a registered root. A child cannot escape those grants.
        location = workspace._location(root)
        if any(key != project and location.is_relative_to(workspace._location(Path(key)))
               for key in settings.projects):
            raise PlanError("Select the registered project root.")
        for parent in root.parents:
            if os.path.lexists(co.path(str(parent))) or os.path.lexists(block_path(str(parent))):
                raise PlanError("Select the registered project root.")
        stat = root.stat()
        return [source, stat.st_dev, stat.st_ino]
    except (OSError, ValueError) as exc:
        raise PlanError(str(exc)) from exc


def resolve(project, host, workflow, command, resolved, approved):
    """Intersect the signed-off command with the actual directory on every use."""
    settings = config.load().saved_grants()
    run = _run(project, workflow) if workflow else None
    name = run["command"] if run else command
    saved = read(name)
    if not saved or saved.policy.host != host:
        raise PlanError(OFF)
    if saved.paused:
        raise PlanError("Command paused. Resume it under Any project.")
    root = _root(settings, project, host)
    pins = {}
    stamp, policy, graph = _seal(settings, name, saved.policy, resolved=pins)
    if stamp != saved.stamp:
        raise PlanError(STALE)
    if project not in settings.projects:
        # This copy never enters the catalog. Only the exact approved identities
        # can pass the regular project checks, including during queue wakeup.
        grant = config.ProjectPolicy(hosts=[host], workers=pins)
        settings = settings.model_copy(update={
            "projects": {project: False}, "policies": {project: grant}, "access": {},
        })
    actual = {}
    local = co.seal(settings, project, policy, graph=graph, resolved=actual, approved=approved)
    if not actual.items() <= pins.items():
        raise PlanError("Recipient outside the approved workflow.")
    consent = digest([saved.model_dump(), root, local])
    if run and (run.get("consent") != consent or run.get("key") != policy.library
                or run.get("revision") != graph.revision):
        raise PlanError("This run belongs to a different workflow, revision or consent. Check Runs.")
    if resolved is not None:
        resolved.update(actual)
    policy._source = root[0]
    return settings, policy, consent, graph


def available(project, host):
    names = []
    for name in workflows.read().items:
        if not path(name).is_file():
            continue
        try:
            resolve(project, host, None, name, None, None)
        except (ValueError, OSError):
            continue
        names.append(name)
    if not names:
        raise PlanError(OFF)
    return {"version": 1, "host": host, "host_capabilities": co.host_capabilities(host),
            "mode": "commands", "workflows": names, "destinations": [], "scope": SCOPE}
