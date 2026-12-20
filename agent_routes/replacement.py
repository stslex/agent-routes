"""Local inspection and acceptance of a manual successor. Never launch workers."""

import json
import time
import uuid
from types import SimpleNamespace

from . import coordination, evidence, integration, ownership, process, reviews
from .permissions import PlanError, digest

SCOPE_ERROR = (
    "Separate unrelated edits first. Replace only previously changed text lines in place, "
    "keeping file modes, line counts and other files intact."
)


def _changes(path, before, delivered, proposed):
    if delivered == proposed:
        return []
    if (
        not before
        or not delivered
        or not proposed
        or proposed["mode"] != delivered["mode"]
    ):
        raise PlanError(SCOPE_ERROR)
    versions = []
    for item in (before, delivered, proposed):
        raw = integration.content(item)
        if b"\0" in raw or len(raw) > 1024**2:
            raise PlanError(SCOPE_ERROR)
        versions.append(raw.splitlines(keepends=True))
    if len({len(v) for v in versions}) != 1:
        raise PlanError(SCOPE_ERROR)
    lines = []
    for number, (base, old, new) in enumerate(zip(*versions, strict=True), 1):
        if new == old:
            continue
        if (
            base == old
            or not new.strip()
            or (base.strip() and new.strip().startswith(base.strip()))
        ):
            raise PlanError(SCOPE_ERROR)
        # Render the exact bytes (including whitespace and line endings) as
        # quoted text. Never send these lines to MCP or put them in the journal.
        try:
            values = [json.dumps(line.decode()) for line in (base, old, new)]
        except UnicodeDecodeError as exc:
            raise PlanError(SCOPE_ERROR) from exc
        lines.append(
            f"{path}:{number}\n  Input     {values[0]}\n  Delivered {values[1]}\n  Proposed  {values[2]}"
        )
    return lines


def _plan(project, journal, view, row, policy):
    task = row["task"]
    if view.latest.get(task) is not row:
        raise PlanError("Superseded generation. Reload Delivery.")
    if (
        row["state"] != "accepted"
        or row["phase"] != "implement"
        or (row["owner"] != "route" and row.get("origin") != "manual")
    ):
        raise PlanError("Choose an accepted managed patch.")
    pairs = integration.load(project, row)
    current = integration.current(project, pairs)
    if integration.preserved(pairs, current):
        raise PlanError(
            "No replacement needed. Keep the integrated patch and refresh its evidence."
        )
    proposed = {}
    lines = []
    for path, (before, after) in pairs.items():
        lines.extend(_changes(path, before, after, current[path]))
        proposed[path] = [before, current[path]]
    if not lines:
        raise PlanError(SCOPE_ERROR)
    if len(lines) > 256 or sum(map(len, lines)) > 64 * 1024:
        raise PlanError("The replacement is too large to inspect. Use a new workflow.")
    view.dependencies(row["requires"], None)
    node = SimpleNamespace(
        workflow_id=row["workflow"], task_id=task, writes=row["writes"], separation=""
    )
    generation = ownership.check(
        project, journal, node, row["logical"], row["words"], view.tree, renew=True
    )
    if generation != row["generation"] + 1:
        raise PlanError("Superseded generation. Reload Delivery.")
    if any(r["state"] in ownership.ACTIVE and task in r["requires"] for r in view.rows):
        raise PlanError("Finish or resolve active dependent work first.")

    db = evidence.load(project, row["workflow"], row["consent"])
    related = [r for r in view.latest.values() if r["reviews"] == task]
    required = (
        {
            n.id
            for n in process.load(project).nodes
            if n.reviews == task and not n.optional
        }
        if policy.graph
        else set()
    )
    required.update(r["task"] for r in related if evidence.requires_review(db, r))
    primary = view.review(row)
    if row["follow_up"] and primary:
        required.discard(primary["task"])
    reserved = (
        view.reserve(task)
        + len(row["follow_up"])
        + sum(len(r["workers"]) for r in related if r["task"] in required)
    )
    used = sum(
        len(r["workers"])
        for r in journal["attempts"]
        if r["workflow"] == row["workflow"]
    )
    if used + reserved > policy.calls:
        raise PlanError(
            "Workflow call limit cannot cover the required reviews. Use a new authorized workflow."
        )
    affected = {task, *(r["task"] for r in related)}
    criteria = [
        c
        for c in evidence.criteria(db).values()
        if not c.get("removed") and affected.intersection(c["tasks"] + c["reviews"])
    ]
    checks = sorted(
        {
            f"{s['name']}@{s['variant']}#{s['test'] or '*'} ({s['environment'] or 'any'})"
            for c in criteria
            for s in c["checks"]
        }
    )
    paths = sorted(pairs)
    detail = "\n".join(
        [
            f"{row['workflow']} / {task} · {row['handle']} · generation {row['generation']} → {generation}",
            "Covered files · " + ", ".join(paths),
            "Only the following edits will be adopted. Other project files stay outside this result.",
            *lines,
            "Repeat checks · " + (", ".join(checks) or "none mapped"),
            "Repeat reviews · "
            + (
                ", ".join(f"{r['task']} #{r['generation']}" for r in related)
                or "none recorded"
            ),
            "Renew host decisions · "
            + (", ".join(c["id"] for c in criteria) or "none recorded"),
            f"Original base {row['inputs']['base']} · {used}/{policy.calls} calls used · {reserved} reserved",
            "Acceptance records the new implementation only. No files are written and no workers start.",
        ]
    )
    plan = {
        "workflow": row["workflow"],
        "task": task,
        **reviews.reference(row),
        "paths": paths,
        "detail": detail,
        "delta": digest(proposed),
        "calls_used": used,
        "calls_required": reserved,
        "calls_limit": policy.calls,
    }
    plan["proof"] = digest(
        [
            plan,
            project,
            row["consent"],
            row["image_sha256"],
            row["follow_up"],
            view.tree,
            digest(db),
            [reviews.reference(r) for r in view.latest.values()],
        ]
    )
    return plan, proposed


def local(project, data, *, accept):
    workflow = data["workflow"]
    with ownership.locked(project):
        _, policy, consent = coordination.access(project, "codex", workflow)
        journal = ownership.load(project)
        ownership.reconcile(journal)
        row = ownership.lookup(journal, data["handle"], data["generation"])
        if (
            row["consent"] != consent
            or row["workflow"] != workflow
            or row["task"] != data["task"]
        ):
            raise PlanError("Choose the exact task under current consent.")
        proof = data.get("proof")
        if accept:
            if not isinstance(proof, str) or not proof:
                raise PlanError("Inspect the replacement first.")
            key = "replacement:" + proof
            request = digest(
                [project, workflow, consent, row["task"], reviews.reference(row), proof]
            )
            if receipt := journal["receipts"].get(key):
                if receipt["request"] != request:
                    raise PlanError("Mismatched replacement receipt.")
                receipt["duplicates"] += 1
                ownership.save(project, journal)
                return receipt["response"]
        view = reviews.View(project, journal, workflow, consent)
        plan, pairs = _plan(project, journal, view, row, policy)
        if not accept:
            return plan
        if (
            proof != plan["proof"]
            or coordination.access(project, "codex", workflow)[2] != consent
        ):
            raise PlanError("Replacement changed. Inspect a fresh preview-replacement.")
        live = integration.current(project, integration.load(project, row))
        if any(live[path] != current for path, (_, current) in pairs.items()):
            raise PlanError("Replacement changed. Inspect a fresh preview-replacement.")
        successor = {
            k: row[k]
            for k in (
                "workflow",
                "task",
                "logical",
                "words",
                "writes",
                "requires",
                "reviews",
                "route",
                "phase",
                "revision",
                "task_digest",
                "inputs",
                "consent",
                "follow_up",
                "review_task",
            )
        }
        successor.update(
            handle=uuid.uuid4().hex[:16],
            generation=row["generation"] + 1,
            previous=reviews.reference(row),
            origin="manual",
            owner="self",
            reason="manual replacement",
            created=time.time(),
            events=[],
            workers=[],
            integrated_inputs=view.tree,
            patch_sha256=plan["delta"],
        )
        ownership.update(successor, "accepted")
        for review in view.latest.values():
            if review["reviews"] == row["task"]:
                for field in ("renew", "renew_for_delivery", "retry_approved"):
                    review.pop(field, None)
        response = {
            "id": successor["handle"],
            "generation": successor["generation"],
            "state": "accepted",
            "origin": "manual",
            "previous": reviews.reference(row),
            "next": "Run fresh checks, authorize and accept the full review, then decide Delivery.",
        }
        journal["attempts"].append(successor)
        journal["receipts"][key] = {
            "response": response,
            "request": request,
            "duplicates": 0,
        }
        integration.publish(project, journal, successor, pairs)
        return response
