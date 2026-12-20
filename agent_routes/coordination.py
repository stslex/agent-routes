"""Opt-in Codex v1. Only local management can create or change consent."""

import hashlib
import time
import uuid
from pathlib import Path
from typing import Literal

from pydantic import Field, model_serializer, model_validator

from . import (
    config,
    discovery,
    history,
    jobs,
    models,
    ownership,
    permissions,
    process,
    recipes,
    sandbox,
    workspace,
)
from .permissions import PlanError as Error
from .permissions import digest

SCOPE = (
    "Entire filtered tree including dirty and non-ignored untracked files. Review adds "
    "the full filtered diff. Reads are advisory. Writes constrain accepted patches only."
)
Owner = Literal["self", "native", "route"]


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
    effort: config.Level | None = None
    review_efforts: dict[config.Slug, config.Level] = Field(default_factory=dict)
    separation: str = Field(default="", max_length=160)
    recipe: config.Slug | None = None

    @model_validator(mode="after")
    def validate_node(self):
        if self.task_id in self.requires or self.reviews and self.reviews not in self.requires:
            raise Error("Review an accepted dependency. Self dependencies are invalid.")
        if self.owner != "route" and (self.effort or self.review_efforts or self.recipe):
            raise Error("Choose effort and recipes only for a route.")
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

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        row = handler(self)
        if self.model is None:
            row.pop("model", None)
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
    version: Literal[1]
    host: Literal["codex"]
    mode: Literal["manual", "auto"]
    workflow: config.Slug | None = None
    native: Literal["hybrid", "managed"] = "managed"
    routes: list[config.Slug]
    targets: dict[config.Slug, Binding]
    groups: dict[config.Slug, config.Parallelism]
    parallel: config.Parallelism = 2
    calls: config.Parallelism = 4
    graph: config.Slug | None = None
    recipes: list[config.Slug] = Field(default_factory=list)

    @model_validator(mode="after")
    def check(self):
        if (self.mode == "manual") != bool(self.workflow):
            raise Error("Manual consent needs exactly one workflow ID. Automatic consent uses none.")
        if any(b.group not in self.groups for b in self.targets.values()):
            raise Error("Set a concurrency limit for each budget group.")
        return self


def path(project):
    return config.CONFIG.parent / "coordination-v1" / (digest(project) + ".json")


def effective(settings, policy, route, step=None):
    """Only locally approved bindings and the saved template can override a route."""
    overrides = {k: b.model for k, b in policy.targets.items() if b.model}
    if step:
        overrides.update(step.models)
    return settings.for_route(route, overrides)


def destinations(settings, policy, graph, phase=None):
    for name in policy.routes:
        route = settings.routes[name]
        for step in graph.nodes if graph else [None]:
            if step and (phase and step.phase != phase or not step.alternatives):
                continue
            scoped = effective(settings, policy, name, step)
            for key in route.members:
                binding = policy.targets.get(key)
                if not binding or phase and phase not in binding.phases:
                    continue
                if step and key not in step.alternatives:
                    continue
                yield name, key, scoped, step


def seal(settings, project, policy, *, resolved=None, labels=None, graph=None):
    if not settings.host_allowed(project, "codex") or str(Path(project).resolve()) != project:
        raise Error("Choose a registered canonical root and grant Codex access.")
    routes = {}
    for key in policy.routes:
        route = settings.routes.get(key)
        if not route or not route.enabled:
            raise Error("Choose enabled routes.")
        routes[key] = route.model_dump(exclude={"public_instructions"})
    revision = None
    if policy.graph:
        graph = graph or process.load(project)
        graph.check(settings, policy)
        revision = graph.revision
    pins = {}
    for key in policy.targets:
        if key not in settings.targets or not any(key in settings.routes[r].members for r in routes):
            raise Error("Choose a saved integration in an approved route.")
    for _, key, scoped, _ in destinations(settings, policy, graph):
        target = scoped.targets[key]
        pin = target.grant_id(key)
        if pin in pins:
            continue
        item = permissions.resolve(key, target)
        if (
            not item.fingerprint
            or item.issue
            or permissions.denial(scoped, project, key, item)
            or item.auth == "Antigravity sign-in (system keyring)"
        ):
            raise Error(f"{pin} needs a verifiable recipient and a current project grant.")
        if item.budget == "ChatGPT account" and policy.targets[key].group != "chatgpt":
            raise Error("Codex and Hermes with Codex login must share group chatgpt.")
        if resolved is not None:
            resolved[pin] = item.fingerprint
        if labels is not None:
            labels[pin] = permissions.label(target, item)
        pins[pin] = [item.fingerprint, target.model_dump()]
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
        saved = history.read_json(path(project)) if path(project).exists() else {}
        consent = saved["consent"] if saved.get("stamp") == stamp else uuid.uuid4().hex
        config.write_json(
            path(project),
            {"policy": policy.model_dump(), "stamp": stamp, "consent": consent, "paused": False},
        )
    return {"approved": policy.mode, "scope": SCOPE}


def _access(project, host, workflow=None, *, resolved=None):
    if host != "codex" or not path(project).exists():
        raise Error("Codex coordination is off for this host and project.")
    data = history.read_json(path(project))
    policy = Policy.model_validate(data["policy"])
    if data["paused"] or (workflow and policy.workflow and workflow != policy.workflow):
        raise Error("Coordination paused or outside the approved workflow.")
    settings = config.load()
    graph = process.load(project) if policy.graph else None
    if data["stamp"] != seal(settings, project, policy, resolved=resolved, graph=graph):
        raise Error("Policy, route, recipient or grants changed. Renew local consent.")
    return settings, policy, digest(data), graph


def access(project, host, workflow=None):
    return _access(project, host, workflow)[:3]


def options(key, target, binding, default):
    row, freshness, availability = models.evidence(key, target)
    if not discovery.which("opencode" if target.kind == "zai" else target.kind):
        availability = "unavailable"
    levels = [v for v in row.get("levels", []) if v in models.LEVELS or v == "default"]
    if target.kind == "codex" or target.codex_login:
        levels = [v for v in levels if v != "max"]
    allowed = [v for v in binding.levels if v in levels]
    return {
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


def capabilities(project, host, phase):
    settings, policy, _, graph = _access(project, host)
    rows = []
    for name, key, scoped, step in destinations(settings, policy, graph, phase):
        route = settings.routes[name]
        target = scoped.targets[key]
        row = options(key, target, policy.targets[key], route.level(key, target, phase))
        if step:
            row["task"] = step.id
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
            if a["state"] == "accepted"
            for w in a["workers"]
        )
    return {
        "version": 1,
        "graph": policy.graph,
        "recipes": policy.recipes,
        "mode": policy.mode,
        "workflow": policy.workflow,
        "native": policy.native,
        "enforcement": "host instruction",
        "parallel": policy.parallel,
        "calls": policy.calls,
        "quota": "unknown",
        "scope": SCOPE,
        "destinations": rows,
    }


def assignment(settings, policy, route, key, phase, requested):
    binding = policy.targets.get(key)
    if not binding or phase not in binding.phases:
        raise Error("Recipient or phase outside policy. Check the full mandatory review.")
    target = settings.targets[key]
    default = route.level(key, target, phase)
    row = options(key, target, binding, default)
    if row["availability"] == "unavailable":
        raise Error(f"{key} client unavailable.")
    if row["availability"] == "absent":
        raise Error(f"{key} is missing from the refreshed catalog.")
    if binding.mode == "choose":
        if requested not in row["selectable"]:
            raise Error(f"{key} requires a verified level from {row['selectable']}.")
        level = requested
    else:
        if requested is not None:
            raise Error(f"{key} has {binding.mode} effort. Omit the override.")
        level = binding.levels[0] if binding.mode == "fixed" else default
    if row["supported"] and level not in row["supported"]:
        raise Error(f"{key} supports {row['supported']}.")
    target.check_effort({phase: level})
    return {
        "integration": key,
        "group": binding.group,
        "requested": requested or binding.mode,
        "computed": level,
        "sent": "unknown",
        "confirmed": "unknown",
        "model": target.model,
        "role": route.role(key) if phase == "review" else None,
    }


def evaluate(project, host, node, route, phase, tasks, base, competing, members, *, prepare=False):
    pins = {}
    settings, policy, consent, graph = _access(project, host, node.workflow_id, resolved=pins)

    def verify_pins(scoped, recipients):
        permissions.require(recipients)
        for key, recipient in recipients.items():
            if recipient.fingerprint != pins.get(scoped.targets[key].grant_id(key)):
                raise Error("Prepared recipient changed. Review access locally.")

    if len(tasks) != 1 or competing or tasks[0].paths != node.writes:
        raise Error("One task per result. Match writes to paths. Competing is disabled.")
    if node.owner == "native" and policy.native != "hybrid":
        raise Error("Only self and route are allowed.")
    if (phase == "implement") != bool(node.writes) or (phase == "review") != bool(node.reviews):
        raise Error("Implement needs writes. Review needs a reference to the accepted result.")
    if node.recipe and node.recipe not in policy.recipes:
        raise Error("Recipe outside the local policy.")
    specs, recipients, workers, follow = [], {}, [], []
    review = None
    if node.owner == "route":
        if route not in policy.routes:
            raise Error("Route outside policy.")
        selected = settings.routes[route]
        raw = settings
        step = next((s for s in graph.nodes if s.id == node.task_id), None) if graph else None
        settings = effective(raw, policy, route, step)
        if phase == "review":
            if members is not None:
                raise Error("Managed reviews require the full team. Omit members.")
            keys = selected.members
        else:
            if not members or len(members) != 1:
                raise Error("Choose exactly one allowed integration per result.")
            keys = members
        if not set(keys) <= set(selected.members):
            raise Error("Select an approved member.")
        if node.review_efforts and (
            phase == "investigate"
            or phase == "implement"
            and selected.review_policy != "always"
            or not set(node.review_efforts) <= set(selected.members)
            or phase == "review"
            and node.effort
        ):
            raise Error("Specify review efforts only for the full team and only once.")
        workers = [
            assignment(
                settings,
                policy,
                selected,
                key,
                phase,
                node.review_efforts.get(key, node.effort) if phase == "review" else node.effort,
            )
            for key in keys
        ]
        if phase == "implement" and selected.review_policy == "always":
            if graph:
                review = graph.required_review(node.task_id, selected.members)
            review_settings = effective(raw, policy, route, review)
            follow = [
                assignment(review_settings, policy, selected, k, "review", node.review_efforts.get(k))
                for k in selected.members
            ]
            verify_pins(
                review_settings,
                permissions.assess(
                    review_settings,
                    project,
                    [{"integration": w["integration"], "level": w["computed"]} for w in follow],
                ),
            )
        specs, _ = jobs._assign(
            settings, project, route, phase, tasks, False, members=members, prepare=False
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
        recipients = permissions.assess(settings, project, specs, prepare=prepare)
        verify_pins(settings, recipients)
        backend = sandbox.backend()
        if prepare and hasattr(backend, "preflight"):
            backend.preflight(specs)
    elif members is not None or route != "coordinator":
        raise Error("Use route coordinator without members for self or native.")
    revision = None
    if graph:
        graph.match(node, phase, workers)
        if review and review.effort == "choose" and any(w["computed"] not in review.levels for w in follow):
            raise Error("The mandatory review effort differs from the template.")
        revision = graph.revision
    inputs = workspace.inputs(Path(project), base, phase == "review")
    request = [node.model_dump(), route, phase, tasks[0].model_dump(), base, members]
    proof = ".".join(digest(x)[:32] for x in (request, [workers, follow, consent, revision], inputs))
    summary = {
        "allowed": True,
        "revision": revision,
        "preview_id": proof,
        "scope": SCOPE,
        "workers": workers,
        "follow_up": follow,
        "inputs": inputs,
        "enforcement": "host instruction",
        "quota": "unknown",
    }
    if review:
        summary["review_task"] = review.id
    return settings, policy, specs, recipients, summary, consent


def integrated(project, row):
    folder = history.directory(row["handle"], 1)
    patch = (folder / "changes.patch").read_bytes()
    if hashlib.sha256(patch).hexdigest() != history.read_json(folder / "result.json")["sha256"]:
        raise Error("Patch changed after delivery.")
    if patch:
        workspace.git(project, "apply", "--reverse", "--check", "-", data=patch)


def check(project, journal, node, policy, summary, route, consent):
    deps = ownership.dependencies(journal, node, consent)
    if node.reviews and deps[node.reviews]["follow_up"]:
        implementation = deps[node.reviews]
        team = [{k: v for k, v in w.items() if k != "recipe"} for w in summary["workers"]]
        required = implementation.get("review_task")
        extra = required and required != node.task_id
        if extra and not any(
            row["task"] == required
            and row["workflow"] == node.workflow_id
            and row["consent"] == consent
            and row["state"] == "accepted"
            and row["reviews"] == node.reviews
            for row in journal["attempts"]
        ):
            raise Error(f"Accept mandatory review {required} before an additional review.")
        if route != implementation["route"] or not extra and implementation["follow_up"] != team:
            raise Error("Restore the mandatory review route, members, models, roles and effort.")
        if summary["inputs"]["base"] != implementation["inputs"]["base"]:
            raise Error("Use the original implementation base for mandatory review.")
        integrated(project, implementation)
    key, words = ownership.logical(node.outcome)
    generation = ownership.check(project, journal, node, key, words, summary["inputs"])
    previous = [r for r in journal["attempts"] if r["workflow"] == node.workflow_id]
    reviewed = {r["reviews"] for r in previous if r["state"] == "accepted"}
    reserve = sum(
        len(r["follow_up"])
        for r in previous
        if r["state"] in ownership.ACTIVE | {"accepted"} and r["task"] not in reviewed | {node.reviews}
    )
    spent = sum(len(r["workers"]) for r in previous)
    if spent + reserve + len(summary["workers"]) + len(summary["follow_up"]) > policy.calls:
        raise Error("Workflow call limit cannot cover this assignment and required review.")
    summary.update(generation=generation, calls_used=spent, calls_limit=policy.calls)
    summary["preview_id"] = bind(summary["preview_id"], generation, deps)
    return key, words


def bind(proof, generation, deps):
    return proof[:66] + digest([proof, generation, {k: v["handle"] for k, v in deps.items()}])[:32]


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
        check(project, journal, node, policy, summary, route, consent)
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
            if ownership.lookup(journal, previous["id"], previous["generation"])["consent"] != consent:
                raise Error("Receipt belongs to expired consent.")
            if receipt["request"] != request:
                raise Error("Request ID reused with a different payload.")
            receipt["duplicates"] += 1
            ownership.save(project, journal)
            return receipt["response"]
        ownership.reconcile(journal)
        settings, policy, specs, recipients, summary, consent = evaluate(*args)
        try:
            key, words = check(project, journal, node, policy, summary, route, consent)
        except ownership.Duplicate as exc:
            duplicate = exc.row
            duplicate["conflicts"] = duplicate.get("conflicts", 0) + 1
            ownership.save(project, journal)
            raise
        jobs._check_preview(preview_id, summary["preview_id"])
        handle = uuid.uuid4().hex[:16]
        generation = summary["generation"]
        response = {"id": handle, "generation": generation, "owner": node.owner}
        row = {
            "handle": handle,
            "task_digest": digest(tasks[0].model_dump()),
            "revision": summary["revision"],
            "generation": generation,
            "workflow": node.workflow_id,
            "task": node.task_id,
            "logical": key,
            "words": words,
            "writes": node.writes,
            "inputs": summary["inputs"],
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
                    "generation": generation,
                    "workflow": node.workflow_id,
                    "task": node.task_id,
                    "consent": row["consent"],
                    "revision": row["revision"],
                    "follow_up": row["follow_up"],
                },
                declaration={"node": node.model_dump(), "base": base, "goal": tasks[0].model_dump()},
            )
        return response


def verify(batch, info, *, prepare=False, tree=None):
    project = info["project"]
    declaration = history.read_json(batch / "declaration.json")
    node = Node.model_validate(declaration["node"])
    journal = ownership.load(project)
    row = ownership.lookup(journal, info["id"], info["managed"]["generation"])
    if row["state"] not in ("queued", "running") or row["consent"] != info["managed"]["consent"]:
        raise Error("Reservation closed.")
    settings, _, specs, recipients, summary, consent = evaluate(
        project,
        info["host"],
        node,
        info["route"],
        info["phase"],
        [jobs.Task.model_validate(declaration["goal"])],
        declaration["base"],
        False,
        info.get("members"),
        prepare=prepare,
    )
    if consent != row["consent"]:
        raise Error("Consent changed after reservation.")
    proof = bind(summary["preview_id"], row["generation"], ownership.dependencies(journal, node, consent))
    jobs._check_preview(row["preview_id"], proof)
    saved = history.read_json(batch / workspace.PREPARED_INPUTS)
    if saved["source_sha256"] != summary["inputs"]["source_sha256"]:
        raise Error("Prepared files differ from preview.")
    if info["phase"] == "review":
        base_tree = (
            workspace.git(project, "rev-parse", summary["inputs"]["base"] + "^{tree}").decode().strip()
        )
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
            _, policy, stamp = access(info["project"], info["host"])
            if stamp != info["managed"]["consent"]:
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
        stamp = access(run["project"], host, meta["workflow"])[2]
        row = ownership.lookup(ownership.load(run["project"]), run["id"], meta["generation"])
        return row["consent"] == stamp == meta["consent"] and row["state"] not in ("rejected", "unknown")
    except (ValueError, KeyError, OSError):
        return False


def progress(project, host):
    with ownership.locked(project):
        _, policy, consent = access(project, host)
        journal = ownership.load(project)
        before = digest(journal)
        ownership.reconcile(journal)
        if digest(journal) != before:
            ownership.save(project, journal)
    journal["attempts"] = [r for r in journal["attempts"] if r["consent"] == consent]
    reviewed = {(r["workflow"], r["reviews"]) for r in journal["attempts"] if r["state"] == "accepted"}
    for row in journal["attempts"]:
        row["review_due"] = bool(
            row["follow_up"]
            and row["state"] == "accepted"
            and (row["workflow"], row["task"]) not in reviewed
        )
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
                        w.get("started_at", w["updated"] if w["state"] in history.DONE else time.time())
                        - row["created"],
                        2,
                    ),
                )
                for w in workers
            ]
    graph = process.load(project) if policy.graph else None
    stages = {}
    if graph:
        for workflow in {a["workflow"] for a in journal["attempts"]}:
            rows = [a for a in journal["attempts"] if a["workflow"] == workflow]
            stages[workflow] = graph.dry([a["task"] for a in rows if a["state"] == "accepted"])["nodes"]
            for step in stages[workflow]:
                if attempt := next((a for a in reversed(rows) if a["task"] == step["task"]), None):
                    step["state"] = attempt["state"]
                elif step["state"] == "optional":
                    step["reason"] = "Optional and not selected"
    return {
        "template": graph.model_dump() if graph else None,
        "stages": stages,
        "attempts": [
            {k: v for k, v in row.items() if k not in ("words", "logical", "consent", "task_digest")}
            for row in journal["attempts"]
        ],
    }


def transition(project, host, handle, generation, owner, action, useful=None):
    with ownership.locked(project):
        _, _, consent = access(project, host)
        journal = ownership.load(project)
        ownership.reconcile(journal)
        row = ownership.lookup(journal, handle, generation)
        if row["owner"] != owner or row["consent"] != consent:
            raise Error("Wrong owner or expired consent.")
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
            if owner == "route" and row["phase"] == "implement" and action == "accepted":
                integrated(project, row)
            if (
                row["phase"] == "review"
                and action == "accepted"
                and workspace.inputs(Path(project), row["inputs"]["base"], True) != row["inputs"]
            ):
                raise Error("Review is stale. Reject and review the current integrated tree.")
            ownership.update(row, action)
        else:
            raise Error("Invalid transition. Wait for a ready result before acceptance.")
        ownership.save(project, journal)
        return {"id": handle, "state": row["state"]}


def dry_run(project, host, graph, choices, accepted):
    settings, policy, _, approved = _access(project, host)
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
            if step.phase == "review" and not set(route.members) <= set(step.alternatives):
                continue
            members = route.members if step.phase == "review" else [key]
            try:
                for member in members:
                    binding = policy.targets[member]
                    target = scoped.targets[member]
                    capability = options(member, target, binding, route.level(member, target, step.phase))
                    if capability["availability"] in ("absent", "unavailable"):
                        raise Error(f"{member} is unavailable. Check the client and catalog.")
                    if binding.mode == "choose":
                        if not set(capability["selectable"]).intersection(step.levels):
                            raise Error(
                                f"{member} needs a verified level allowed by the node. Refresh models."
                            )
                    else:
                        assignment(scoped, policy, route, member, step.phase, None)
                row["members"] = members
                row["models"] = {m: scoped.targets[m].model for m in members}
                break
            except ValueError as exc:
                problems.append(str(exc))
        else:
            raise Error(f"{step.id} · " + (" / ".join(problems) or "No eligible route."))
    result["scope"] = SCOPE
    result["bound_to_policy"] = True
    result["enforcement"] = "host instruction"
    return result
