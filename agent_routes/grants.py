"""Desktop-only project access. A preview is scoped to one open panel."""

import os
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from . import config, discovery, permissions, workspace

HOSTS = get_args(discovery.HostId)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    roots: list[str] = Field(min_length=1)
    hosts: list[discovery.HostId]
    workers: list[config.Slug]
    mode: Literal["grant", "revoke"]
    include_restricted: bool = False
    allow_unverified: bool = False
    group: Literal["", "work", "personal"] = ""
    save_as: Literal["", "work", "personal"] = ""


def _identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


def _repository(path):
    try:
        if (
            not path.is_absolute()
            or path.resolve(strict=True) != path
            or not (path / ".git").exists()
            or not str(path).isprintable()
            or str(path).strip() != str(path)
        ):
            raise ValueError
        raw = workspace.git(path, "rev-parse", "--show-toplevel", "--absolute-git-dir")
        top, gitdir = os.fsdecode(raw).splitlines()
        if Path(top).resolve(strict=True) != path:
            raise ValueError
        return _identity(path), _identity(Path(gitdir))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(
            f"Check the exact Git root or deselect it · {str(path)!r}"
        ) from exc


def scan(folder):
    """Discover nested working trees without following directory links or reading code."""
    if not Path(folder).is_absolute():
        raise ValueError("Choose an absolute folder.")
    base = Path(folder).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("Choose a folder.")
    found = set()
    skipped = []

    def denied(exc):
        skipped.append(exc.filename)

    for name, dirs, files in os.walk(base, onerror=denied):
        if ".git" in dirs or ".git" in files:
            try:
                _repository(Path(name))
            except ValueError:
                skipped.append(name)
            else:
                found.add(name)
        dirs[:] = [d for d in dirs if d != ".git" and not (Path(name) / d).is_symlink()]
    return {"roots": sorted(found), "skipped": len(skipped)}


def _problem(target, item):
    if item.issue:
        return item.issue
    if not item.fingerprint:
        return "Cannot pin this account."
    if not discovery.which("opencode" if target.kind == "zai" else target.kind):
        return "Client not installed."
    return ""


def _policy(settings, root, recipients, legacy):
    if root not in settings.projects:
        return config.ProjectPolicy()
    if root in settings.policies:
        return settings.policies[root].model_copy(deep=True)
    return config.ProjectPolicy(
        hosts=[h for h in HOSTS if settings.host_allowed(root, h)],
        workers={
            k: item.fingerprint
            for k, item in recipients.items()
            if k in legacy and item.fingerprint
            and not item.issue
            and not permissions.denial(settings, root, k.partition("@")[0], item, target=legacy[k])
        },
    )


def _names(values):
    return ", ".join(sorted(values)) or "none"


def _access(policy, recipients, problems):
    workers = []
    for key, pin in sorted(policy.workers.items()):
        if key not in recipients:
            workers.append(f"{key} (removed)")
        elif recipients[key].fingerprint != pin:
            workers.append(f"{key} (stale pin)")
        else:
            workers.append(key + (" (blocked)" if problems[key] else ""))
    return f"hosts · {_names(policy.hosts)}  /  workers · {_names(workers)}"


@dataclass
class Plan:
    after: config.Settings
    roots: dict
    recipients: dict
    summary: str
    changed: int


def _plan(settings, pick):
    # Migration must never turn a temporary global override into saved grants.
    after = settings.model_copy(deep=True)
    settings = settings.saved_grants()
    roots = {}
    for value in sorted(set(pick.roots)):
        path = Path(value)
        if str(path) != value:
            raise ValueError("Select canonical Git roots.")
        roots[value] = _repository(path)
    if len(set(roots.values())) != len(roots):
        raise ValueError("The selection contains aliases of the same Git root.")
    grant = pick.mode == "grant"
    hosts, workers = set(pick.hosts), set(pick.workers)
    if not (hosts or workers):
        raise ValueError("Choose at least one host or worker.")
    if not workers <= settings.targets.keys():
        raise ValueError("An integration was removed. Select the destinations again.")
    # Preserve only previously allowed, saved destinations during legacy migration.
    # A model found in some other project's grants must never become a new grant.
    targets = settings.targets.copy()
    for route in settings.routes.values():
        for key, model in route.member_models.items():
            variant = settings.targets[key].with_model(model)
            targets[variant.grant_id(key)] = variant
    legacy = targets.copy()
    for root in roots.keys() & settings.policies.keys():
        for pin in settings.policies[root].workers:
            key, _, model = pin.partition("@")
            if model and key in settings.targets:
                try:
                    targets[pin] = settings.targets[key].with_model(model)
                except ValueError:
                    continue
    items = {k: permissions.workflow_recipient(k.partition("@")[0], t) for k, t in targets.items()}
    problems = {k: _problem(targets[k], item) for k, item in items.items()}
    if pick.group:
        saved = settings.grant_groups.get(pick.group)
        if (
            not saved
            or set(saved.hosts) != hosts
            or saved.workers.keys() != workers
            or any(saved.workers[k] != items[k].fingerprint for k in workers)
        ):
            raise ValueError(
                "Saved destinations changed. Select them manually and review again."
            )
    lines = [
        f"{pick.mode.capitalize()} request · hosts · {_names(hosts)}  /  workers · {_names(workers)}",
        (
            "Workers can read the entire filtered snapshot including uncommitted changes and "
            "non-ignored untracked files. Hosts can receive results and read permitted history."
        ),
        (
            "No runs start here. MCP installation, host approvals, organization rules and paid "
            "retries remain separate. Existing runs continue. Remaining quotas are unknown."
        ),
    ]
    groups = {
        name
        for name, preset in settings.grant_groups.items()
        if workers.intersection(preset.workers)
    }
    if len(groups) > 1:
        lines.append("Warning · Both Work and Personal destinations selected.")
    elif len(workers) > 1 or len(hosts) > 1:
        lines.append(
            "Check for mixed work and personal accounts. Account ownership is unknown."
        )
    allowed = {}
    lines.append("")
    for key, item in sorted(items.items()):
        target = targets[key]
        verified = item.auth == "ChatGPT login" and bool(item.fingerprint)
        issue = problems[key]
        if grant and not verified and not pick.allow_unverified and not issue:
            issue = "Requires explicit permission for unverified accounts."
        if grant and key in workers and not issue:
            allowed[key] = item.fingerprint
        label = (
            "account ID pinned" if verified else "account unverified · destination only"
        )
        detail = [
            key,
            target.model,
            item.destination or "Unknown destination",
            item.auth,
            label,
            f"budget {item.budget}",
        ]
        if target.google_login:
            detail.append("Verified workflows only")
        if item.network:
            detail.append(item.local_network)
        if target.kind == "hermes":
            detail.append(f"profile {target.profile}")
        if key in workers:
            detail.append("SKIP · " + issue if grant and issue else pick.mode)
        elif problems[key]:
            detail.append("blocked · " + problems[key])
        lines.append(" · ".join(detail))

    if grant and workers - allowed.keys():
        lines.insert(1, "Skipped workers · " + _names(workers - allowed.keys()))
    if after.allow_all:
        lines.append("Allow all is on. These saved rules apply to ordinary routes when you turn it off.")
    if pick.save_as:
        if not grant or workers != allowed.keys():
            raise ValueError(
                "Only a grant with all selected destinations available can be saved."
            )
        after.grant_groups[pick.save_as] = config.ProjectPolicy(
            hosts=sorted(hosts), workers=allowed
        )
        lines.append(
            f"Save or replace local {pick.save_as.title()} preset · hosts and worker pins only."
        )
    changed = 0
    for root in roots:
        existing = root in settings.projects
        strict = root in settings.policies
        before = _policy(settings, root, items, legacy)
        label = "restricted" if strict else "legacy" if existing else "new"
        lines.extend(
            ["", f"{root} · {label}", "Before · " + _access(before, items, problems)]
        )
        unresolved = {
            key
            for key, item in items.items()
            if key in legacy and existing
            and not strict
            and key not in before.workers
            and not permissions.denial(settings, root, key.partition("@")[0], item, target=legacy[key])
        }
        if unresolved:
            lines.append("Legacy access without a usable pin · " + _names(unresolved))
        if grant and strict and not pick.include_restricted:
            lines.append("Skipped · keep existing restrictions.")
            continue
        if not grant and not existing:
            lines.append("Skipped · unregistered.")
            continue
        policy = before.model_copy(deep=True)
        if grant:
            if not (hosts or allowed):
                lines.append("Skipped · no available destinations.")
                continue
            policy.hosts.extend(sorted(hosts.difference(policy.hosts)))
            for key, pin in allowed.items():
                if policy.workers.setdefault(key, pin) != pin:
                    lines.append(
                        f"Skipped · {key} has a different pin. Revoke it first."
                    )
        else:
            policy.hosts = [h for h in policy.hosts if h not in hosts]
            for pin in list(policy.workers):
                if pin.partition("@")[0] in workers:
                    del policy.workers[pin]
        # A legacy grant can still be active without a pinnable recipient.
        # Don't migrate a root on a no-op, including when a worker was skipped.
        if (
            existing
            and policy == before
            and (grant or not workers.intersection(k.partition("@")[0] for k in unresolved))
        ):
            lines.append("Unchanged · current rules still apply.")
            continue
        if existing and not strict:
            lines.append(
                "Legacy switches replaced · implicit Codex host and ordinary Hermes, "
                "shared Antigravity switch and OpenAI access become explicit. "
                "Unresolved and future workers lose implicit access."
            )
            if unresolved:
                lines.append("Cannot preserve · " + _names(unresolved))
        lines.append("After · " + _access(policy, items, problems))
        # Inactive switches are restored only if the owner turns off strict mode.
        after.projects.setdefault(root, False)
        after.policies[root] = policy
        changed += 1
    summary = f"{changed} of {len(roots)} projects will change\n" + "\n".join(lines)
    return Plan(after, roots, items, summary, changed)


@dataclass
class Batch:
    token: str
    before: config.Settings
    selection: Selection
    plan: Plan


class Session:
    def __init__(self):
        self.pending = self.last = None

    def preview(self, settings, selection):
        self.pending = None
        if config.load() != settings:
            raise ValueError("Settings changed. Reload the panel.")
        pick = Selection.model_validate(selection)
        plan = _plan(settings, pick)
        token = secrets.token_hex(16) if settings != plan.after else ""
        self.pending = Batch(token, settings.model_copy(deep=True), pick, plan)
        return {"summary": plan.summary, "changed": plan.changed, "token": token}

    def commit(self, settings, token, *, undo=False):
        batch = self.last if undo else self.pending
        if not batch or not token or batch.token != token:
            raise ValueError("Expired preview. Review the selection again.")
        expected = batch.plan.after if undo else batch.before
        with config._catalog_lock():
            if (
                settings != expected
                or config.load() != expected
                or _plan(batch.before, batch.selection) != batch.plan
            ):
                raise ValueError(
                    "Settings, repositories or destinations changed. Review again."
                )
            updated = batch.before if undo else batch.plan.after
            config.save(updated)
        self.pending = None
        self.last = None if undo else batch
        return updated.model_copy(deep=True)
