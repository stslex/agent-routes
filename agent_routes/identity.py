"""Versioned worker inputs for checking whether a launch can be reproduced."""

import re
from pathlib import Path

from . import clients, workspace
from .history import read_json
from .permissions import digest

VERSION = 1

_LABELS = {
    "project": "project",
    "host": "host",
    "phase": "phase",
    "route": "route",
    "competing": "competing scope",
    "integration": "assigned integration",
    "auth": "authentication",
    "budget": "budget source",
    "recipient_fingerprint": "recipient",
    "model": "model",
    "effort": "effort",
    "review_role": "review role",
    "review_policy": "review policy",
    "review_mode": "review mode",
    "settings_digest": "route settings or project grants",
    "task_digest": "task or assigned paths",
    "snapshot": "filtered snapshot",
    "source_sha256": "worker file bytes or permissions",
    "base_tree": "review base tree",
    "diff_sha256": "filtered review diff",
}
_NULLABLE = {"review_role", "base_tree", "diff_sha256"}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TREE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def target_inputs(target):
    """Include process-level restrictions in preview and retry comparisons."""
    if target["kind"] == "hermes" and not clients.hermes_profile_skills():
        return {**target, "profile_skills": False}
    return target


def record(info, spec, recipient, settings, batch: Path) -> dict:
    """Build an identity from canonical run info, a validated worker and its prepared batch."""
    project = info["project"]  # The launch resolves the project before storing run.json.
    route = settings.routes[info["route"]]
    policy = settings.policy_for(project)
    if settings.allow_all:
        grants = {"allow_all": settings.allow_all_session, "source": info.get("source", "git")}
    elif policy is None:
        grants = {
            "agy": settings.projects.get(project),
            "access": sorted(set(settings.access.get(project, ()))),
        }
    else:
        grants = {"hosts": sorted(set(policy.hosts)), "workers": policy.workers}
    settings_digest = digest({
        "route": route.model_dump(exclude={"public_instructions"}),
        "target": target_inputs(spec["target"]),
        "grants": grants,
        "timeout": info["timeout"],
    })
    try:
        prepared = read_json(batch / workspace.PREPARED_INPUTS)
    except FileNotFoundError:
        prepared = {}
    return {
        "version": VERSION,
        "project": project,
        "host": info["host"],
        "phase": info["phase"],
        "route": info["route"],
        "competing": info["competing"],
        "integration": spec["integration"],
        "auth": recipient.auth_mode,
        "budget": recipient.budget,
        "recipient_fingerprint": recipient.fingerprint,
        "model": spec["target"]["model"],
        "effort": spec["level"],
        "review_role": spec["review_role"],
        "review_policy": route.review_policy,
        "review_mode": route.review_mode,
        "settings_digest": settings_digest,
        "task_digest": digest(spec["task"]),
        "snapshot": prepared.get("snapshot"),
        "source_sha256": prepared.get("source_sha256"),
        "base_tree": prepared.get("base_tree"),
        "diff_sha256": prepared.get("diff_sha256"),
    }


def _valid_hex(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _problem(value):
    if value is None or (isinstance(value, dict) and "version" not in value):
        return "missing or from a legacy run"
    if not isinstance(value, dict):
        return "incomplete"
    if type(value["version"]) is not int or value["version"] != VERSION:
        return "an unsupported version"
    if not _LABELS.keys() <= value.keys() or type(value["competing"]) is not bool:
        return "incomplete"
    for field in _LABELS.keys() - _NULLABLE - {"competing", "project"}:
        if not isinstance(value[field], str) or not value[field].strip():
            return "incomplete"
    project = value["project"]
    if not isinstance(project, str) or (project and not Path(project).is_absolute()) or value["phase"] not in (
        "implement", "investigate", "review"
    ):
        return "incomplete"
    if not _TREE.fullmatch(value["snapshot"]) or any(
        not _SHA256.fullmatch(value[field])
        for field in ("recipient_fingerprint", "settings_digest", "task_digest", "source_sha256")
    ):
        return "incomplete"
    if value["phase"] == "review":
        role = value["review_role"]
        if role is not None and (not isinstance(role, str) or not role.strip()):
            return "incomplete"
        if not project:
            return "" if value["base_tree"] is value["diff_sha256"] is None else "incomplete"
        if not _valid_hex(_TREE, value["base_tree"]) or not _valid_hex(_SHA256, value["diff_sha256"]):
            return "incomplete"
    elif any(value[field] is not None for field in _NULLABLE):
        return "incomplete"
    return ""


def reason(saved, current=None) -> str:
    """Validate a saved identity and optionally compare it with freshly prepared inputs."""
    if isinstance(saved, dict) and saved.get("auth") in (
        "Antigravity Google login", "Antigravity sign-in (system keyring)"
    ):
        return "The active Antigravity account cannot be verified for a retry."
    if problem := _problem(saved):
        return f"Saved worker identity is {problem}."
    if current is None:
        return ""
    if problem := _problem(current):
        return f"Current worker identity is {problem}."
    changes = [label for field, label in _LABELS.items() if saved[field] != current[field]]
    return f"Worker identity changed ({', '.join(changes)})." if changes else ""
