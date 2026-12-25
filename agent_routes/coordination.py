"""Opt-in Coordination v1. Only local management can create or change consent."""

import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field, PrivateAttr, model_serializer, model_validator

from . import (
    advice,
    clients,
    command_access,
    config,
    delegation,
    discovery,
    evidence,
    history,
    hosts,
    identity,
    jobs,
    models,
    ownership,
    permissions,
    process,
    quota,
    recipes,
    reviews,
    sandbox,
    workflows,
    workspace,
)
from .permissions import PlanError as Error
from .permissions import digest

SCOPE = (
    "Entire filtered tree including dirty and non-ignored untracked files. Review adds "
    "the full filtered diff. Reads are advisory. Writes constrain accepted patches only."
)
Owner = Literal["self", "native", "route"]
HOST_CAPABILITIES: dict[discovery.HostId, dict[str, bool]] = {
    "codex": {"mcp": True, "skills": True, "auto_instructions": True, "hooks": True, "native": True},
    "agy": {"mcp": True, "skills": True, "auto_instructions": False, "hooks": False, "native": False},
    "opencode": {"mcp": True, "skills": True, "auto_instructions": False, "hooks": False, "native": False},
    "zcode": {"mcp": True, "skills": True, "auto_instructions": False, "hooks": False, "native": False},
}


def host_capabilities(host: discovery.HostId) -> dict[str, bool]:
    return dict(HOST_CAPABILITIES[host])


matches_host = ownership.matches_host


class Node(config.Schema):
    version: Literal[1] = 1
    workflow_id: config.Slug
    task_id: config.Slug
    outcome: str = Field(min_length=3, max_length=200)
    acceptance: str = Field(min_length=3, max_length=500)
    reason: Literal["coupled", "context", "specialist", "parallel", "independent", "required", "cost"]
    owner: Owner
    requires: list[config.Slug] = Field(default_factory=list)
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    reviews: config.Slug | None = None
    models: dict[config.Slug, config.ModelID] = Field(default_factory=dict)
    review_models: dict[config.Slug, config.ModelID] = Field(default_factory=dict)
    effort: config.Level | None = None
    review_efforts: dict[config.Slug, config.Level] = Field(default_factory=dict)
    separation: str = Field(default="", max_length=160)
    recipe: config.Slug | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        row = handler(self)
        for key in ("models", "review_models"):
            if not row.get(key):
                row.pop(key, None)
        return row

    @model_validator(mode="after")
    def validate_node(self):
        if self.task_id in self.requires or self.reviews and self.reviews not in self.requires:
            raise Error("Review an accepted dependency. Self dependencies are invalid.")
        if self.owner != "route" and (
            self.effort or self.review_efforts or self.models or self.review_models or self.recipe
        ):
            raise Error("Choose effort, models and recipes only for a route.")
        if self.owner == "native" and self.writes:
            raise Error("Native investigations are read-only.")
        if any(not workspace.safe(p) for p in self.reads + self.writes):
            raise Error("Use safe repository-relative paths.")
        return self


class Binding(config.Schema):
    group: config.Slug
    model: config.ModelID | None = None
    phases: list[config.Phase] = Field(min_length=1)
    preference: int = Field(default=0, ge=0, le=100)
    mode: Literal["inherit", "fixed", "choose"] = "inherit"
    levels: list[config.Level] = Field(default_factory=list)
    profile_skills: bool = Field(default=False, strict=True)
    keyring_account: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        row = handler(self)
        if self.model is None:
            row.pop("model", None)
        # Preserve the consent digest of policies without either opt-in.
        if not self.profile_skills:
            row.pop("profile_skills", None)
        if not self.keyring_account:
            row.pop("keyring_account", None)
        return row

    @model_validator(mode="after")
    def validate_mode(self):
        if (
            self.mode == "fixed"
            and len(self.levels) != 1
            or self.mode == "choose"
            and not self.levels
            or self.mode == "inherit"
            and self.levels
        ):
            raise Error("Fixed needs one level, choose needs a list, inherit needs none.")
        return self


class Policy(config.Schema):
    # Resolved from the live root, never accepted from a policy or MCP payload.
    _source: str | None = PrivateAttr(default=None)
    version: Literal[1]
    host: discovery.HostId
    mode: Literal["manual", "auto", "commands"]
    workflow: config.Slug | None = None
    native: Literal["hybrid", "managed"] = "managed"
    routes: list[config.Slug]
    targets: dict[config.Slug, Binding]
    groups: dict[config.Slug, config.Parallelism]
    parallel: config.Parallelism = 2
    calls: config.Parallelism = 4
    graph: config.Slug | None = None
    recipes: list[config.Slug] = Field(default_factory=list)
    library: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        row = handler(self)
        if self.library is None:
            row.pop("library", None)  # Keep existing v1 consent digests valid.
        return row

    @model_validator(mode="after")
    def check(self):
        if self.mode == "commands" and (self.graph or self.workflow):
            raise Error("Installed commands use the current task, without a fixed template or run ID.")
        if (self.mode == "manual") != bool(self.workflow):
            raise Error("Manual consent needs exactly one workflow ID. Automatic consent uses none.")
        if self.library and not self.graph:
            raise Error("Choose a saved workflow.")
        if any(b.group not in self.groups for b in self.targets.values()):
            raise Error("Set a concurrency limit for each budget group.")
        if self.native == "hybrid" and not HOST_CAPABILITIES[self.host]["native"]:
            raise Error("Hybrid native subagents are currently supported only for Codex. Use Managed only.")
        return self


class SavedPolicy(config.Schema):
    model_config = ConfigDict(str_strip_whitespace=False)
    policy: Policy
    stamp: str = Field(pattern=r"^[a-f0-9]{64}$")
    consent: str = Field(pattern=r"^[a-f0-9]{32}$")
    paused: bool = Field(strict=True)


def path(project):
    return config.CONFIG.parent / "coordination-v1" / (digest(project) + ".json")


def read_policy(project) -> tuple[dict, Policy]:
    """Validate the entire record, keeping the original v1 fields for consent digests."""
    try:
        raw = history.read_json(path(project))
        return raw, SavedPolicy.model_validate(raw).policy
    except (ValueError, RecursionError, PermissionError) as exc:
        raise Error("Saved coordination policy is invalid. Review and approve locally.") from exc


def local_host(project, workflow=None) -> discovery.HostId:
    """Local CLI/desktop management only. Never accept an MCP-supplied host here."""
    try:
        return read_policy(project)[1].host
    except FileNotFoundError as exc:
        if workflow:
            return command_access.run_host(project, workflow)
        raise Error("Coordination is off for this project.") from exc


def require_host(project, expected_host):
    """Local operations also work without a policy, but must respect an explicit selector."""
    if expected_host and path(project).exists() and local_host(project) != expected_host:
        raise Error("Project policy approves a different coordinating host.")


def effective(settings, policy, route, step=None, chosen=None):
    """Node and policy pins always take precedence over a host decision."""
    overrides = dict(chosen or {})
    overrides.update({k: b.model for k, b in policy.targets.items() if b.model})
    if step:
        overrides.update(step.models)
    return settings.for_route(route, overrides)


def _delegated(settings, policy, route, step, key):
    binding = policy.targets.get(key)
    return (binding and not binding.model and not (step and key in step.models)
            and route.delegates(key, settings.targets[key]))


def _bind_models(settings, project, policy, name, step, keys, chosen):
    route = settings.routes[name]
    dynamic = [k for k in keys if _delegated(settings, policy, route, step, k)]
    if set(dynamic) != chosen.keys():
        raise Error(f"Choose models only for delegated members {dynamic} from routes_capabilities.")
    available = delegation.options(settings, project, dynamic, workflow=True)
    efforts = {}
    for key in dynamic:
        if chosen[key] not in available[key]:
            raise Error(f"Choose an approved model for {key} from routes_capabilities.")
        efforts[key] = available[key][chosen[key]]
    return effective(settings, policy, name, step, chosen), efforts


def destinations(settings, policy, graph, project, phase=None):
    """Enumerate every eligible model separately for local consent and quota checks."""
    eligible = {}
    for name in policy.routes:
        route = settings.routes[name]
        for step in graph.nodes if graph else [None]:
            if step and (phase and step.phase != phase or not step.alternatives):
                continue
            if step and step.phase == "review" and not step.reviewers(route):
                continue
            scoped = effective(settings, policy, name, step)
            for key in route.members:
                binding = policy.targets.get(key)
                if not binding or phase and phase not in binding.phases:
                    continue
                if step and key not in step.alternatives:
                    continue
                if not _delegated(settings, policy, route, step, key):
                    yield name, key, scoped, step, None
                    continue
                if key not in eligible:
                    eligible.update(delegation.options(settings, project, [key], workflow=True))
                if not eligible[key]:
                    raise Error(f"{key} · Refresh the model list and check access in Projects.")
                for model, levels in eligible[key].items():
                    yield name, key, effective(settings, policy, name, step, {key: model}), step, levels


def _template(project, policy):
    if not policy.graph:
        return None
    if policy.library:
        return workflows.resolve(policy.graph, policy.library)
    try:
        return process.load(project)
    except FileNotFoundError as exc:
        raise Error("The project template is missing. Review the project policy in Workflows.") from exc


def seal(settings, project, policy, *, resolved=None, labels=None, graph=None, approved=None):
    settings = settings.saved_grants()
    # None is reserved for inspecting one installed command locally. Execution
    # always computes an additional seal for the actual directory and its grants.
    if project is None:
        if not graph or not policy.library or policy.mode != "commands":
            raise Error("Choose an installed workflow.")
    elif not settings.host_allowed(project, policy.host) or str(Path(project).resolve()) != project:
        host_label = hosts.BY_ID[policy.host].name.split(" · ")[0]
        raise Error(f"Choose a registered canonical root and grant {host_label} access.")
    routes = {}
    for key in policy.routes:
        route = settings.routes.get(key)
        if not route or not route.enabled:
            raise Error("Choose enabled routes.")
        routes[key] = route.model_dump(exclude={"public_instructions"})
    revision = None
    if policy.graph:
        graph = graph or _template(project, policy)
        graph.check(settings, policy)
        revision = graph.revision
    pins = {}
    for key in policy.targets:
        if key not in settings.targets or not any(key in settings.routes[r].members for r in routes):
            raise Error("Choose a saved integration in an approved route.")
    choices = {}
    for _, key, scoped, _, levels in destinations(settings, policy, graph, project):
        target = scoped.targets[key]
        pin = target.grant_id(key)
        if levels is not None:
            choices[pin] = levels
        if not target.model:
            raise Error(f"{key} · {permissions.UNBOUND}")
        if pin in pins:
            continue
        item = permissions.workflow_recipient(key, target)
        binding = policy.targets[key]
        if binding.profile_skills:
            try:
                clients.workflow_skills(target)
            except ValueError as exc:
                raise Error(f"{pin} · {exc}") from exc
        if permissions.system_login(target):
            if not binding.keyring_account:
                raise Error(f"{pin} · Verify the Antigravity account in workflow policy before approval.")
        elif binding.keyring_account:
            raise Error(f"{pin} · Account verification requires Antigravity system sign-in.")
        reason = item.issue or (project is not None and permissions.denial(scoped, project, key, item))
        if not item.fingerprint or reason:
            reason = reason or "Unverified account. Coordination requires a verifiable recipient."
            raise Error(f"{pin} · Could not verify the recipient or project grant. · {reason}")
        if item.budget == "ChatGPT account" and policy.targets[key].group != "chatgpt":
            raise Error("Codex and Hermes with Codex login must share group chatgpt.")
        if approved is not None:
            approved[key] = item
        if resolved is not None:
            resolved[pin] = item.fingerprint
        if labels is not None:
            labels[pin] = permissions.label(target, item)
            if binding.profile_skills:
                labels[pin] += " · Read-only profile skills"
            if binding.keyring_account:
                labels[pin] += " · Account checked before launch · " + binding.keyring_account[:12]
        pins[pin] = [item.fingerprint, target.model_dump()]
    for pin, levels in choices.items():
        pins[pin].append(levels)
        if labels is not None:
            labels[pin] += " · Host chooses model"
    access = None
    if project is not None:
        grant = settings.policies.get(project)
        access = grant.model_dump() if grant else [settings.projects[project], settings.access.get(project)]
    return digest(
        [policy.model_dump(), project, routes, pins, access, settings.timeout_minutes, SCOPE, revision]
    )


def approve(project, policy, *, expected=None):
    with ownership.locked(project):
        stamp = seal(config.load(), project, policy)
        if expected is not None and stamp != expected:
            raise Error("The project or policy changed. Inspect again before approval.")
        try:
            saved, current = read_policy(project)
        except (FileNotFoundError, Error):
            consent = uuid.uuid4().hex
        else:
            unchanged = current == policy and saved["stamp"] == stamp
            consent = saved["consent"] if unchanged else uuid.uuid4().hex
        config.write_json(
            path(project),
            {"policy": policy.model_dump(), "stamp": stamp, "consent": consent, "paused": False},
        )
    return {"approved": policy.mode, "host": policy.host, "scope": SCOPE}


def _command(settings, policy, project, name, pins):
    key, graph = workflows.installed(name)
    scoped = policy.model_copy(update={"graph": name, "library": key})
    graph.check(settings, scoped)
    # A model override in an installed command must never extend the approved
    # destination set. The normal preview and dispatch checks still reverify it.
    for _, member, selected, _, _ in destinations(settings, scoped, graph, project):
        target = selected.targets[member]
        if target.grant_id(member) not in pins:
            raise Error(f"{member} · {target.model} · Model is outside the approved models. Check the project policy.")
    return scoped, graph


def _run_command(settings, policy, project, run, consent, pins, *, cache=None):
    """Resolve the installed revision before exposing or changing a run."""
    if not run or run["consent"] != consent:
        raise Error("Select an installed command with routes_workflow and use its returned workflow_id.")
    name = run["command"]
    if cache is None:
        cache = {}
    if name not in cache:
        cache[name] = _command(settings, policy, project, name, pins)
    scoped, graph = cache[name]
    if run["key"] != scoped.library or run["revision"] != graph.revision:
        raise Error("This workflow changed. Start a new task with the installed command.")
    return scoped, graph


def _access(project, host, workflow=None, *, resolved=None, approved=None, command=None):
    if host not in hosts.BY_ID:
        raise Error("Managed coordination is off for this host and project.")
    try:
        data, policy = read_policy(project)
    except FileNotFoundError as exc:
        if os.path.lexists(path(project)) or not (workflow or command):
            raise Error("Managed coordination is off for this host and project.") from exc
        return command_access.resolve(project, host, workflow, command, resolved, approved)
    except (OSError, Error) as exc:
        raise Error("Managed coordination is off for this host and project.") from exc
    if host != policy.host:
        raise Error("Managed coordination is off for this host and project.")
    if data["paused"]:
        raise Error("Coordination paused. Resume it in the project policy.")
    if workflow and policy.workflow and workflow != policy.workflow:
        raise Error("Outside the approved workflow. Use the run ID from routes_workflow.")
    settings = config.load().saved_grants()
    graph = _template(project, policy)
    pins = resolved if resolved is not None else {}
    if data["stamp"] != seal(settings, project, policy, resolved=pins, graph=graph, approved=approved):
        raise Error("Policy, route, recipient or grants changed. Renew local consent.")
    consent = digest(data)
    if workflow and policy.mode == "commands":
        run = ownership.load(project).get("commands", {}).get(workflow)
        policy, graph = _run_command(settings, policy, project, run, consent, pins)
    return settings, policy, consent, graph


def access(project, host, workflow=None):
    return _access(project, host, workflow)[:3]


def options(key, target, binding, default, host_levels=None):
    row, freshness, availability = models.evidence(key, target)
    if not discovery.which("opencode" if target.kind == "zai" else target.kind):
        availability = "unavailable"
    levels = [v for v in row.get("levels", []) if v in models.LEVELS or v == "default"]
    if target.kind == "codex" or target.codex_login:
        levels = [v for v in levels if v != "max"]
    allowed = [v for v in binding.levels if v in levels]
    if host_levels is not None:
        if binding.mode == "inherit":
            # Adapter limits alone are not evidence of supported reasoning levels.
            # "default" asks the provider to decide and sends no reasoning parameter.
            allowed = [v for v in host_levels if v in levels or v == "default"]
            default = None
        else:
            allowed = [v for v in allowed if v in host_levels]
    return {
        **_access_flags(binding),
        **({"host_choice": True} if host_levels is not None else {}),
        "integration": key,
        "client": target.kind,
        "model": target.model,
        "source": row.get("source", "pinned"),
        "freshness": freshness,
        "availability": availability,
        "supported": levels,
        "selectable": allowed,
        "default": default,
        "mode": binding.mode,
        "roles": binding.phases,
        "group": binding.group,
        "preference": binding.preference,
        "configured": binding.levels[0] if binding.mode == "fixed" else default,
    }


def capabilities(project, host, phase, command=None):
    if command is None and not os.path.lexists(path(project)):
        return command_access.available(project, host)
    approved, pins = {}, {}
    settings, policy, consent, graph = _access(
        project, host, approved=approved, command=command, resolved=pins
    )
    if command is not None and policy.mode == "commands" and not graph:
        policy, graph = _command(settings, policy, project, command, pins)
    if command is not None and (not policy.library or policy.graph != command):
        raise Error("This policy does not allow that workflow.")
    rows = []
    permitted = {}
    for name, key, scoped, step, levels in destinations(settings, policy, graph, project, phase):
        route = settings.routes[name]
        target = scoped.targets[key]
        permitted[key] = approved[key]
        row = options(key, target, policy.targets[key], route.level(key, target, phase), levels)
        if step:
            row["task"] = step.id
            if step.host_paths:
                row["host_paths"] = True
            if step.effort != "inherit":
                row["selectable"] = [v for v in row["selectable"] if v in step.levels]
        rows.append(
            {
                **row,
                "route": name,
                "limit": route.limit,
                "group_limit": policy.groups[row["group"]],
                "scope": "patch" if phase == "implement" else "read",
                "review_policy": route.review_policy,
                "role": route.role(key),
            }
        )
    active = ownership.load(project)
    ownership.reconcile(active)
    for row in rows:
        row["active"] = sum(
            w["group"] == row["group"]
            for a in active["attempts"]
            if a["state"] in ("queued", "running", "unknown")
            for w in a["workers"]
        )
        row["accepted"] = sum(
            w["integration"] == row["integration"]
            for a in active["attempts"]
            if a["state"] == "accepted" and a["consent"] == consent and matches_host(a, host)
            for w in a["workers"]
        )
    return {
        "version": 1,
        "host": policy.host,
        "host_capabilities": host_capabilities(policy.host),
        "graph": policy.graph,
        "recipes": policy.recipes,
        "mode": policy.mode,
        "workflow": policy.workflow,
        "native": policy.native,
        "enforcement": "host instruction",
        "parallel": policy.parallel,
        "calls": policy.calls,
        "quota": quota.summary(permitted),
        "scope": command_access.SCOPE if policy._source else SCOPE,
        "destinations": rows,
    }


def _access_flags(binding):
    flags = {}
    if binding.profile_skills:
        flags["profile_skills"] = True
    if binding.keyring_account:
        flags["account_check"] = "before_launch"
    return flags


def assignment(settings, policy, route, key, phase, requested, host_levels=None):
    binding = policy.targets.get(key)
    if not binding or phase not in binding.phases:
        raise Error("Recipient or phase outside policy. Check the full mandatory review.")
    target = settings.targets[key]
    default = route.level(key, target, phase)
    row = options(key, target, binding, default, host_levels)
    if row["availability"] == "unavailable":
        raise Error(f"{key} client unavailable.")
    if row["availability"] == "absent":
        raise Error(f"{key} is missing from the refreshed catalog.")
    if binding.mode == "choose" or (host_levels is not None and binding.mode == "inherit"):
        if requested not in row["selectable"]:
            raise Error(f"{key} requires a verified level from {row['selectable']}.")
        level = requested
    else:
        if requested is not None:
            raise Error(f"{key} has {binding.mode} effort. Omit the override.")
        level = binding.levels[0] if binding.mode == "fixed" else default
    if host_levels is not None and level not in host_levels:
        raise Error(f"{key} needs an allowed effort for this model.")
    if row["supported"] and level not in row["supported"]:
        raise Error(f"{key} supports {row['supported']}.")
    target.check_effort({phase: level})
    return {
        **_access_flags(binding),
        "integration": key,
        "group": binding.group,
        "requested": requested or binding.mode,
        "computed": level,
        "sent": "unknown",
        "confirmed": "unknown",
        "model": target.model,
        "role": route.role(key) if phase == "review" else None,
    }


def evaluate(project, host, node, route, phase, tasks, base, competing, members, *, prepare=False, journal=None):
    pins = {}
    settings, policy, consent, graph = _access(project, host, node.workflow_id, resolved=pins)

    def verify_pins(scoped, recipients):
        permissions.require(recipients)
        for key, recipient in recipients.items():
            if recipient.fingerprint != pins.get(scoped.targets[key].grant_id(key)):
                raise Error("Prepared recipient changed. Review access locally.")

    if len(tasks) != 1 or competing or tasks[0].paths != node.writes:
        raise Error("One task per result. Match writes to paths. Competing is disabled.")
    if node.owner == "native" and (policy.native != "hybrid" or not HOST_CAPABILITIES[policy.host]["native"]):
        raise Error("Only self and route are allowed.")
    if phase == "implement" and not node.writes:
        raise Error("Choose concrete patch paths before preview. Set node.writes and task.paths to the same list.")
    if (phase == "implement") != bool(node.writes) or (phase == "review") != bool(node.reviews):
        raise Error("Implement needs writes. Review needs a reference to the accepted result.")
    if node.recipe and node.recipe not in policy.recipes:
        raise Error("Recipe outside the local policy.")
    specs, recipients, workers, follow = [], {}, [], []
    selected_quota = {}
    choices = {}
    review = None
    if node.owner == "route":
        if route not in policy.routes:
            raise Error("Route outside policy.")
        selected = settings.routes[route]
        raw = settings
        step = next((s for s in graph.nodes if s.id == node.task_id), None) if graph else None
        if phase == "review":
            if members is not None:
                raise Error("Managed reviews require the full approved team. Omit members.")
            keys = step.reviewers(selected) if step else selected.members
            if not keys:
                raise Error("Choose a route matching the approved review team.")
        else:
            if not members or len(members) != 1:
                raise Error("Choose exactly one allowed integration per result.")
            keys = members
        if not set(keys) <= set(selected.members):
            raise Error("Select an approved member.")
        settings, host_levels = _bind_models(raw, project, policy, route, step, keys, node.models)
        if node.review_models and (phase != "implement" or selected.review_policy != "always"):
            raise Error("Supply review_models only when reserving a mandatory review.")
        if node.review_efforts and (
            phase == "investigate"
            or phase == "implement"
            and selected.review_policy != "always"
            or not set(node.review_efforts) <= set(keys if phase == "review" else selected.members)
            or phase == "review"
            and node.effort
        ):
            raise Error("Specify review efforts only for the approved team and only once.")
        workers = [
            assignment(
                settings,
                policy,
                selected,
                key,
                phase,
                node.review_efforts.get(key, node.effort) if phase == "review" else node.effort,
                host_levels.get(key),
            )
            for key in keys
        ]
        if phase == "implement" and selected.review_policy == "always":
            if graph:
                review = graph.required_review(node.task_id, selected.members)
            review_settings, review_levels = _bind_models(
                raw, project, policy, route, review, selected.members, node.review_models
            )
            follow = [
                assignment(review_settings, policy, selected, k, "review", node.review_efforts.get(k),
                           review_levels.get(k))
                for k in selected.members
            ]
            follow_recipients = permissions.assess(
                review_settings,
                project,
                [{"integration": w["integration"], "level": w["computed"]} for w in follow],
                workflow=True,
            )
            verify_pins(review_settings, follow_recipients)
            selected_quota.update(follow_recipients)
        for key in keys:
            binding = policy.targets[key]
            if binding.mode == "choose" or (binding.mode == "inherit" and key in host_levels):
                item = options(key, settings.targets[key], binding, None, host_levels.get(key))
                levels = [
                    v for v in models.LEVELS if v in item["selectable"]
                    and (not step or step.effort == "inherit" or v in step.levels)
                ]
                if levels:
                    choices[key] = levels
        specs, _ = jobs._assign(
            settings, project, route, phase, tasks, False, members=keys, prepare=False
        )
        for spec, worker in zip(specs, workers, strict=True):
            if node.recipe:
                worker["recipe"], spec["recipe_text"] = recipes.selected(
                    project, node.recipe, spec["target"]["kind"], phase
                )
            spec.update(
                level=worker["computed"],
                decision=worker,
                brief={"outcome": node.outcome, "acceptance": node.acceptance, "reads": node.reads},
            )
        recipients = permissions.assess(settings, project, specs, prepare=prepare, workflow=True)
        verify_pins(settings, recipients)
        if prepare:
            for key, recipient in recipients.items():
                if account := policy.targets[key].keyring_account:
                    recipient.credentials = account
        selected_quota.update(recipients)
        backend = sandbox.backend()
        if prepare and hasattr(backend, "preflight"):
            backend.preflight(specs)
    elif members is not None or route != "coordinator":
        raise Error("Use route coordinator without members for self or native.")
    revision = None
    if graph:
        graph.match(node, phase, workers)
        if node.writes and any(step.host_paths for step in graph.nodes):
            # Ownership protects active reservations across runs. Also keep unrelated
            # branches disjoint from fixed scopes and completed work in this graph.
            if journal is None:
                journal = ownership.load(project)
            view = reviews.View(project, journal, node.workflow_id, consent, host=host)
            assigned = {key: r["writes"] for key, r in view.latest.items() if r["state"] == "accepted"}
            assigned[node.task_id] = node.writes
            try:
                graph.check_scopes(assigned)
            except ValueError as exc:
                raise Error(str(exc)) from exc
        if (
            review
            and review.effort == "choose"
            and any(w["computed"] not in review.levels for w in follow)
        ):
            raise Error("The mandatory review effort differs from the template.")
        revision = graph.revision
    inputs = workspace.inputs(Path(project), base, phase == "review", source=policy._source)
    request = [node.model_dump(), route, phase, tasks[0].model_dump(), base, members]
    proof = ".".join(digest(x)[:32] for x in ([request, workers, follow, consent, revision], inputs))
    summary = {
        "allowed": True,
        "revision": revision,
        "preview_id": proof,
        "scope": SCOPE,
        "workers": workers,
        "follow_up": follow,
        "inputs": inputs,
        "enforcement": "host instruction",
        "quota": quota.summary(selected_quota),
        "effort_options": choices,
    }
    if review:
        summary["review_task"] = review.id
    if node.writes:
        summary["writes"] = node.writes
    if policy._source:
        summary["source"] = policy._source
        summary["scope"] = command_access.SCOPE
        if phase == "review" and policy._source in ("folder", "unborn"):
            summary["review_scope"] = "Full filtered snapshot, including unchanged files."
    return settings, policy, specs, recipients, summary, consent


def integrated(project, row):
    return reviews.integrated(project, row)


def check(project, journal, node, policy, summary, route, consent, task, host):
    view = reviews.View(project, journal, node.workflow_id, consent, host=host)
    deps = view.dependencies(node.requires, node.reviews)
    last = view.latest.get(node.task_id)
    renew = False
    if node.reviews:
        implementation = deps[node.reviews]
        summary["implementation"] = reviews.reference(implementation)
        if implementation["follow_up"]:
            team = [{k: v for k, v in w.items() if k != "recipe"} for w in summary["workers"]]
            required = implementation.get("review_task")
            extra = required and required != node.task_id
            if extra and view.due(implementation):
                raise Error(f"Accept mandatory review {required} before an additional review.")
            if route != implementation["route"] or not extra and implementation["follow_up"] != team:
                raise Error("Restore the mandatory review route, members, models, roles and effort.")
            if summary["inputs"]["base"] != implementation["inputs"]["base"]:
                raise Error("Use the original implementation base for mandatory review.")
        if last and last["reviews"] == node.reviews:
            if (
                (last.get("renew") or last.get("retry_approved"))
                and (
                    node.owner != last["owner"]
                    or route != last["route"]
                    or summary["workers"] != last["workers"]
                    or summary["inputs"]["base"] != last["inputs"]["base"]
                )
            ):
                raise Error(
                    "Restore the authorized review route, members, models, roles, effort and base."
                )
            if last.get("renew_for_delivery") and not evidence.requires_review(
                evidence.load(project, node.workflow_id, consent), last
            ):
                raise Error("The required review mapping changed. Reload Delivery.")
            if last["state"] == "accepted" and last.get("renew") and last["renew"] != summary["inputs"]:
                raise Error("Plan changed (review inputs changed). Renew the review and call routes_preview again.")
            summary["previous"] = reviews.reference(last)
            renew = (
                last.get("renew") == summary["inputs"]
                if last["state"] == "accepted"
                else last.get("retry_approved", False)
            )
    key, words = ownership.logical(node.outcome)
    goal = digest(ownership.normalize(task.goal).split()) if policy.library else None
    generation = ownership.check(
        project, journal, node, key, words, summary["inputs"], renew=renew, goal=goal, consent=consent, host=host
    )
    spent = sum(
        len(r["workers"])
        for r in journal["attempts"]
        if r["workflow"] == node.workflow_id and matches_host(r, host)
    )
    reserve = view.reserve(node.reviews)
    if spent + reserve + len(summary["workers"]) + len(summary["follow_up"]) > policy.calls:
        raise Error(
            "Workflow call limit cannot cover this assignment and required review. "
            "Review the budget locally and revalidate under a new workflow."
        )
    summary.update(generation=generation, calls_used=spent, calls_limit=policy.calls)
    summary["preview_id"] = bind(summary["preview_id"], generation, deps)
    return key, words, goal


def bind(proof, generation, deps):
    return proof + "." + digest([proof, generation, {k: reviews.reference(v) for k, v in deps.items()}])[:32]


def _check_preview(expected, current):
    if expected == current:
        return
    old, new = expected.split("."), current.split(".")
    reason = "stale preview"
    if len(old) == 3 and old[0] == new[0]:
        if old[1] != new[1]:
            reason = "tree or base inputs changed"
        elif old[2] != new[2]:
            reason = "generation or dependency changed"
    raise Error(f"Plan changed ({reason}). Call routes_preview again.")


def submit(
    project,
    host,
    node,
    route,
    phase,
    tasks,
    base,
    competing,
    members,
    *,
    start=False,
    preview_id=None,
    request_id=None,
):
    args = (project, host, node, route, phase, tasks, base, competing, members)
    if not start:
        _, policy, _, _, summary, consent = evaluate(*args)
        journal = ownership.load(project)
        ownership.reconcile(journal)
        check(project, journal, node, policy, summary, route, consent, tasks[0], host)
        summary["recommendation"] = advice.recommend(
            project,
            journal,
            node,
            consent,
            summary.pop("effort_options"),
            bool(
                summary["follow_up"]
                or node.reviews
                and any(
                    r["workflow"] == node.workflow_id
                    and r["task"] == node.reviews
                    and r["follow_up"]
                    and r["consent"] == consent
                    and matches_host(r, host)
                    for r in journal["attempts"]
                )
            ),
            host=host,
        )
        return summary
    if not request_id or not preview_id:
        raise Error("Supply request_id and preview_id for coordinated work.")
    request = digest(
        [
            node.model_dump(),
            route,
            phase,
            [t.model_dump() for t in tasks],
            base,
            competing,
            members,
            preview_id,
        ]
    )
    with ownership.locked(project):
        _, _, consent = access(project, host, node.workflow_id)
        journal = ownership.load(project)
        if receipt := journal["receipts"].get(request_id):
            previous = receipt["response"]
            existing = ownership.lookup(journal, previous["id"], previous["generation"])
            if existing["consent"] != consent or not matches_host(existing, host):
                raise Error("Receipt belongs to expired consent.")
            if receipt["request"] != request:
                raise Error("Request ID reused with a different payload.")
            receipt["duplicates"] += 1
            ownership.save(project, journal)
            return receipt["response"]
        ownership.reconcile(journal)
        settings, policy, specs, recipients, summary, consent = evaluate(*args, journal=journal)
        try:
            key, words, goal = check(project, journal, node, policy, summary, route, consent, tasks[0], host)
        except ownership.Duplicate as exc:
            duplicate = exc.row
            duplicate["conflicts"] = duplicate.get("conflicts", 0) + 1
            ownership.save(project, journal)
            raise
        _check_preview(preview_id, summary["preview_id"])
        handle = uuid.uuid4().hex[:16]
        generation = summary["generation"]
        response = {"id": handle, "generation": generation, "owner": node.owner}
        row = {
            "handle": handle,
            "host": host,
            "task_digest": digest(tasks[0].model_dump()),
            **({"goal_digest": goal} if goal else {}),
            "revision": summary["revision"],
            "generation": generation,
            "workflow": node.workflow_id,
            **({"command": policy.graph} if policy.library else {}),
            "task": node.task_id,
            "logical": key,
            "words": words,
            "writes": node.writes,
            "inputs": summary["inputs"],
            **(
                {
                    "base_ref": base,
                    "implementation": summary["implementation"],
                    "previous": summary.get("previous"),
                }
                if node.reviews
                else {}
            ),
            "owner": node.owner,
            "reason": node.reason,
            "reviews": node.reviews,
            "requires": node.requires,
            "route": route,
            "phase": phase,
            "created": time.time(),
            "events": [],
            "workers": summary["workers"],
            "follow_up": summary["follow_up"],
            "review_task": summary.get("review_task"),
            "preview_id": preview_id,
            "consent": consent,
        }
        ownership.update(row, "queued" if specs else "reserved")
        journal["attempts"].append(row)
        journal["receipts"][request_id] = {"request": request, "response": response, "duplicates": 0}
        # Publish the receipt first. A crash in the enqueue window never redispatches.
        ownership.save(project, journal)
        if specs:
            jobs.enqueue(
                settings,
                Path(project),
                route,
                phase,
                specs,
                recipients,
                preview_id,
                host,
                base,
                False,
                members=members,
                run_id=handle,
                managed={
                    **({"source": summary["source"]} if "source" in summary else {}),
                    "host": host,
                    "generation": generation,
                    "workflow": node.workflow_id,
                    "task": node.task_id,
                    "consent": row["consent"],
                    "revision": row["revision"],
                    "follow_up": row["follow_up"],
                },
                declaration={"host": host, "node": node.model_dump(), "base": base, "goal": tasks[0].model_dump()},
            )
        return response


def verify(batch, info, *, prepare=False, tree=None):
    project = info["project"]
    declaration = history.read_json(batch / "declaration.json")
    node = Node.model_validate(declaration["node"])
    journal = ownership.load(project)
    row = ownership.lookup(journal, info["id"], info["managed"]["generation"])
    run_host = info.get("host")
    if (
        run_host not in hosts.BY_ID
        or row["state"] not in ("queued", "running")
        or row["consent"] != info["managed"]["consent"]
        or not matches_host(row, run_host)
        or not matches_host(info["managed"], run_host)
        or not matches_host(declaration, run_host)
    ):
        raise Error("Reservation closed.")
    settings, _, specs, recipients, summary, consent = evaluate(
        project,
        run_host,
        node,
        info["route"],
        info["phase"],
        [jobs.Task.model_validate(declaration["goal"])],
        declaration["base"],
        False,
        info.get("members"),
        prepare=prepare,
        journal=journal,
    )
    if consent != row["consent"]:
        raise Error("Consent changed after reservation.")
    view = reviews.View(project, journal, node.workflow_id, consent, host=run_host)
    if view.latest.get(node.task_id) is not row:
        raise Error("Superseded reservation.")
    proof = bind(summary["preview_id"], row["generation"], view.dependencies(node.requires, node.reviews))
    _check_preview(row["preview_id"], proof)
    saved = history.read_json(batch / workspace.PREPARED_INPUTS)
    if saved["source_sha256"] != summary["inputs"]["source_sha256"]:
        raise Error("Prepared files differ from preview.")
    if info["phase"] == "review":
        base_tree = workspace.review_tree(project, summary["inputs"]["base"])
        if (
            saved["base_tree"] != base_tree
            or hashlib.sha256((batch / "changes.diff").read_bytes()).hexdigest() != saved["diff_sha256"]
        ):
            raise Error("Review inputs changed.")
    if tree:
        workspace.verify_copy(tree, saved["source_sha256"], saved["diff_sha256"])
    return settings, specs, recipients


async def admitted(job, info):
    import asyncio

    try:
        while not jobs._cancelled(job):
            _, policy, stamp = access(info["project"], info["host"], info["managed"]["workflow"])
            if stamp != info["managed"]["consent"] or not matches_host(info["managed"], info["host"]):
                raise Error("Consent changed while queued.")
            group = info["spec"]["decision"]["group"]
            with ownership.capacity(info["project"], group, policy) as granted:
                if granted:
                    await jobs.supervise(job, info)
                    return
            await asyncio.sleep(0.2)
        jobs.event(job, "state", state="cancelled")
    except ValueError:
        jobs.event(job, "state", state="failed", stale=True, error="Policy changed while queued.")


def visible(run, host):
    try:
        meta = run["managed"]
        if run.get("host") != host or not matches_host(meta, host):
            return False
        stamp = access(run["project"], host, meta["workflow"])[2]
        row = ownership.lookup(ownership.load(run["project"]), run["id"], meta["generation"])
        return (
            row["consent"] == stamp == meta["consent"]
            and matches_host(row, host)
            and row["state"] not in ("rejected", "unknown")
        )
    except (ValueError, KeyError, OSError):
        return False


def _select_run(journal, policy, graph, consent, goal, resume):
    """Keep the command ID stable. Repeated reads of one task return the same run."""
    if policy.workflow:
        if resume and resume != policy.workflow:
            raise Error("This manual policy covers a different run. Check the approved run ID.")
        return policy.workflow
    runs = journal.setdefault("commands", {})
    identity = {"command": graph.id, "key": policy.library, "revision": graph.revision, "consent": consent}
    if resume:
        if policy.mode == "auto" and resume == graph.id:
            return resume
        if runs.get(resume) != identity:
            raise Error("This run belongs to a different workflow, revision or consent. Check Runs.")
        return resume
    if goal is None and policy.mode == "auto":
        return graph.id  # Existing v1 clients inspect the default automatic run.
    words = ownership.normalize(goal or "").split()
    if not words:
        raise Error("Describe the task or supply the run ID to continue.")
    run_id = "run-" + digest([identity, words])[:24]
    runs[run_id] = identity
    return run_id


def progress(project, host, *, light=False, workflow=None, goal=None, run_id=None):
    if (goal is not None or run_id) and (not workflow or goal is not None and run_id):
        raise Error("Choose a workflow and supply either a new goal or an existing run ID.")
    with ownership.locked(project):
        pins = {}
        settings, policy, consent, graph = _access(project, host, resolved=pins, command=workflow)
        journal = ownership.load(project)
        before = digest(journal)
        if workflow is not None:
            if policy.mode == "commands" and not graph:
                policy, graph = _command(settings, policy, project, workflow, pins)
            elif not policy.library or policy.graph != workflow:
                raise Error("This policy does not allow that workflow. Review Installed commands in Policy.")
            run_id = _select_run(journal, policy, graph, consent, goal, run_id)
        ownership.reconcile(journal)
        if digest(journal) != before:
            ownership.save(project, journal)
    journal["attempts"] = [
        r for r in journal["attempts"]
        if r["consent"] == consent and matches_host(r, host) and (run_id is None or r["workflow"] == run_id)
    ]
    templates = {}
    commands = {}
    for name in {r["workflow"] for r in journal["attempts"]}:
        if policy.mode == "commands" and not graph:
            run = journal.get("commands", {}).get(name)
            try:
                _, templates[name] = _run_command(settings, policy, project, run, consent, pins, cache=commands)
            except (ValueError, OSError):
                # The local journal retains old attempts. Never expose stale
                # commands through MCP or offer their IDs for a new delivery.
                continue
        else:
            templates[name] = graph
    journal["attempts"] = [r for r in journal["attempts"] if r["workflow"] in templates]
    views = {name: reviews.View(project, journal, name, consent, host=host) for name in templates}
    for row in journal["attempts"]:
        if light:
            continue
        view = views[row["workflow"]]
        row["review_due"] = row["state"] == "accepted" and view.due(row)
        if row["reviews"]:
            row["review"] = view.status(row)
    for row in journal["attempts"]:
        if row["owner"] == "route":
            try:
                workers = history.status(row["handle"])["workers"]
            except (OSError, ValueError):
                continue
            row["workers"] = [
                dict(
                    w.get("decision", {}),
                    state=w["state"],
                    wait=round(
                        w.get(
                            "started_at",
                            w["updated"] if w["state"] in history.DONE else time.time(),
                        )
                        - row["created"],
                        2,
                    ),
                )
                for w in workers
            ]
    stages = {}
    for name, view in views.items():
        if template := templates[name]:
            current = view.latest
            # Validate the historical order first. A stale or replacement review
            # changes readiness today, not the dependencies of past decisions.
            accepted = {
                row["task"] for row in view.rows if row["state"] == "accepted"
            }
            stages[name] = template.dry(accepted)["nodes"]
            for step, node in zip(stages[name], template.nodes, strict=True):
                if attempt := current.get(step["task"]):
                    step["state"] = attempt["state"]
                    if (
                        attempt.get("review", {}).get("current") is False
                        and attempt["state"] == "accepted"
                    ):
                        step.update(
                            state="stale", reason="Repeat review on the current inputs"
                        )
                elif any(
                    current.get(k, {}).get("review_due")
                    or current.get(k, {}).get("review", {}).get("current") is False
                    or k in accepted and current[k]["state"] != "accepted"
                    for k in node.requires
                    if k != node.reviews
                ):
                    step.update(
                        state="waiting", reason="Current mandatory review required"
                    )
                elif step["state"] == "optional":
                    step["reason"] = "Optional and not selected"
    return {
        "template": graph.model_dump() if graph else None,
        **({"source": policy._source, "scope": command_access.SCOPE} if policy._source else {}),
        **({"workflow_id": run_id} if run_id is not None else {}),
        "stages": stages,
        "attempts": [
            {
                k: v
                for k, v in row.items()
                if k
                not in (
                    "words",
                    "logical",
                    "consent",
                    "task_digest",
                    "goal_digest",
                    "resolutions",
                    "renew",
                    "renew_for_delivery",
                    "report_digests",
                    "prepared",
                    "image_sha256",
                    "image_time",
                )
            }
            for row in journal["attempts"]
        ],
    }


def transition(project, host, handle, generation, owner, action, useful=None):
    with ownership.locked(project):
        if os.path.lexists(path(project)):
            access(project, host)
        else:
            command_access.available(project, host)
        journal = ownership.load(project)
        row = ownership.lookup(journal, handle, generation)
        _, _, consent, _ = _access(project, host, row["workflow"])
        if row["owner"] != owner or row["consent"] != consent or not matches_host(row, host):
            raise Error("Wrong owner or expired consent.")
        ownership.reconcile(journal)
        view = reviews.View(project, journal, row["workflow"], consent, host=host)
        if view.latest.get(row["task"]) is not row:
            raise Error("Superseded generation.")
        state = row["state"]
        if useful is not None:
            if row["phase"] != "review" or action != "accepted":
                raise Error("Record usefulness only when accepting an independent review.")
            row["useful"] = useful
        if (
            owner != "route"
            and state == "reserved"
            and action in ("ready", "cancelled", "unknown", "failed")
        ):
            ownership.update(row, action)
        elif state == "ready" and action in ("accepted", "rejected"):
            if owner == "route" and action == "accepted":
                try:
                    run_info = history.status(handle)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise Error("Wrong owner or expired consent.") from exc
                managed = run_info.get("managed")
                if (
                    not isinstance(managed, dict)
                    or run_info.get("project") != project
                    or run_info.get("host") != host
                    or run_info.get("count") != len(row["workers"])
                    or not matches_host(managed, host)
                    or managed.get("consent") != consent
                    or managed.get("generation") != generation
                ):
                    raise Error("Wrong owner or expired consent.")
                if row["phase"] != "review":
                    for worker in range(1, run_info["count"] + 1):
                        try:
                            saved = history.read_json(history.directory(handle, worker) / "identity.json")
                        except (OSError, ValueError, KeyError, TypeError) as exc:
                            raise Error("Wrong owner or expired consent.") from exc
                        if (
                            identity.reason(saved)
                            or saved.get("host") != host
                            or saved.get("project") != project
                        ):
                            raise Error("Wrong owner or expired consent.")
            if owner == "route" and row["phase"] == "implement" and action == "accepted":
                row["patch_sha256"] = integrated(project, row)
            if action == "accepted":
                view.dependencies(row["requires"], row["reviews"])
            if row["phase"] == "review":
                status = view.status(row)
                if action == "accepted" and status["reasons"]:
                    raise Error(
                        "Review is stale or incomplete. Check reports and findings. "
                        + ", ".join(status["reasons"])
                    )
                if "artifacts" in status:
                    row["artifacts"] = status["artifacts"]
            if action == "accepted":
                row["integrated_inputs"] = view.tree
            ownership.update(row, action)
        else:
            raise Error("Invalid transition. Wait for a ready result before acceptance.")
        ownership.save(project, journal)
        return {"id": handle, "state": row["state"]}


def dry_run(project, host, graph, choices, accepted):
    verified, pins = {}, {}
    settings, policy, _, approved = _access(project, host, approved=verified, resolved=pins, command=graph.id)
    if policy.mode == "commands" and not approved:
        policy, approved = _command(settings, policy, project, graph.id, pins)
    if not approved and any(s.models for s in graph.nodes):
        raise Error("Save and approve the template before checking model overrides.")
    if approved and graph.revision != approved.revision:
        raise Error("Use the approved revision from routes_workflow.")
    graph.check(settings, policy.model_copy(update={"graph": graph.id}))
    result = graph.dry(accepted, choices)
    for step, row in zip(graph.nodes, result["nodes"], strict=True):
        key = row["selection"]
        if not key or key in ("native", "self"):
            continue
        # A check cannot spend quota to resolve unknown capabilities. Validate
        # the selected alternative against local evidence and a permitted route.
        routes = [r for r in policy.routes if key in settings.routes[r].members]
        problems = []
        for name in routes:
            route = settings.routes[name]
            scoped = effective(settings, policy, name, step)
            members = step.reviewers(route) if step.phase == "review" else [key]
            if not members:
                continue
            try:
                dynamic = [m for m in members if _delegated(settings, policy, route, step, m)]
                available = delegation.options(settings, project, dynamic, workflow=True)
                for member in members:
                    binding = policy.targets[member]
                    if member in available:
                        variants = {}
                        for model, levels in available[member].items():
                            variant = settings.targets[member].with_model(model)
                            info = options(member, variant, binding, None, levels)
                            if info["availability"] in ("absent", "unavailable"):
                                continue
                            allowed = info["selectable"]
                            if binding.mode == "fixed":
                                allowed = [v for v in binding.levels if v in levels]
                            if step.levels:
                                allowed = [v for v in allowed if v in step.levels]
                            if allowed:
                                variants[model] = allowed
                        if not variants:
                            raise Error(f"{member} · Select an approved model and reasoning level.")
                        available[member] = variants
                        continue
                    target = scoped.targets[member]
                    capability = options(member, target, binding, route.level(member, target, step.phase))
                    if capability["availability"] in ("absent", "unavailable"):
                        raise Error(f"{member} is unavailable. Check the client and catalog.")
                    if binding.mode == "choose":
                        if not set(capability["selectable"]).intersection(step.levels):
                            raise Error(
                                f"{member} · Refresh models and select a reasoning level allowed by the node."
                            )
                    else:
                        assignment(scoped, policy, route, member, step.phase, None)
                recipients = {m: verified[m] for m in members}
                if step.phase == "implement" and route.review_policy == "always":
                    recipients.update({m: verified[m] for m in route.members})
                row["quota"] = quota.summary(recipients)
                row["members"] = members
                row["models"] = {m: scoped.targets[m].model for m in members if m not in available}
                if available:
                    row["host_options"] = available
                break
            except ValueError as exc:
                problems.append(str(exc))
        else:
            raise Error(f"{step.id} · " + (" / ".join(problems) or "No eligible route."))
    result["scope"] = SCOPE
    result["bound_to_policy"] = True
    result["enforcement"] = "host instruction"
    return result


def review_action(project, workflow, handle, generation, *, finding=None, reason=None, host=None):
    """Local only. Authorize one replacement, never dispatch or refund a review."""
    with ownership.locked(project):
        host = host or local_host(project, workflow)
        _, policy, consent, graph = _access(project, host, workflow)
        journal = ownership.load(project)
        ownership.reconcile(journal)
        row = ownership.lookup(journal, handle, generation)
        view = reviews.View(project, journal, workflow, consent, host=host)
        if row not in view.rows or not row["reviews"] or (finding and row["owner"] != "route"):
            raise Error("Choose a managed review under current consent.")
        status = view.status(row)
        if finding:
            if finding not in status.get("blockers", []) or not reason or not reason.strip():
                raise Error("Select a blocking finding and explain its fix.")
            if view.tree["source_sha256"] == row["inputs"]["source_sha256"]:
                raise Error("Apply the fix before resolving this finding.")
            row.setdefault("resolutions", {}).setdefault(
                finding, {"time": time.time(), "reason": reason[:300], "tree": view.tree}
            )
        else:
            impl = view.latest.get(row["reviews"])
            if not impl:
                raise Error("Choose a review of a current accepted result.")
            view.require_integration(impl)
            required = bool(impl["follow_up"]) and view.review(impl) is row
            additional = policy.graph and any(
                n.id == row["task"] and n.reviews == impl["task"] and not n.optional
                for n in graph.nodes
            )
            mapped = not (required or additional) and evidence.requires_review(
                evidence.load(project, workflow, consent), row
            )
            # A local successor can renew the review of an earlier accepted
            # generation. It cannot inherit that review's decision.
            target = row.get("implementation", reviews.reference(impl))
            predecessor = impl.get("origin") == "manual" and any(
                older["task"] == impl["task"] and older["state"] == "accepted"
                and older["generation"] < impl["generation"] and reviews.reference(older) == target
                for older in view.rows
            )
            if (
                view.latest.get(row["task"]) is not row
                or not (required or additional or mapped)
                or row["state"] != "accepted"
                or status["current"]
                or impl["state"] != "accepted"
                or not predecessor and (impl["created"] >= row["created"] or target != reviews.reference(impl))
            ):
                raise Error("Choose the latest stale mandatory review.")
            spent = sum(
                len(r["workers"])
                for r in journal["attempts"]
                if r["workflow"] == workflow and matches_host(r, host)
            )
            if spent + view.reserve() + (0 if required else len(row["workers"])) > policy.calls:
                raise Error(
                    "Workflow call limit exhausted. Review the budget locally and start a new workflow."
                )
            row["renew_for_delivery"] = mapped
            row["renew"] = workspace.inputs(Path(project), row["inputs"]["base"], True, source=policy._source)
        ownership.save(project, journal)
        return {
            "previous": reviews.reference(row),
            "next": "Preview the full review with its original base and a new request ID.",
        }
