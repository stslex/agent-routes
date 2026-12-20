"""Presentation data and local-only actions shared by the two workflow editors."""

from . import config, coordination, coordinator, ownership, process, recipes


def _describe(policy):
    mode = "Automatic" if policy.mode == "auto" else "Manual · " + policy.workflow
    lines = [
        f"{mode} · {policy.native} · {policy.parallel} simultaneous · {policy.calls} calls per workflow",
        "Template · " + (policy.graph or "Any valid plan"),
        "Routes · " + (", ".join(policy.routes) or "None"),
        "Recipes · " + (", ".join(policy.recipes) or "None"),
    ]
    for key, b in policy.targets.items():
        lines.append(
            f"{key} · {b.model or 'route default'} · {', '.join(b.phases)} · {b.mode} {' / '.join(b.levels)} · "
            f"{b.group} × {policy.groups[b.group]} · preference {b.preference}"
        )
    return "\n".join(lines)


def _inspect(project, data):
    policy = coordination.Policy.model_validate(data["policy"])
    info = coordinator.local(project, "inspect", data["policy"])
    if policy.graph and process.Graph.model_validate(data["graph"]) != process.load(project):
        raise ValueError("Save the edited template before approving this policy.")
    previous = _describe(coordination.Policy.model_validate(info["current"])) if info["current"] else "Off"
    recipients = "\n".join(
        f"{key} · {label}" for key, label in info["recipients"].items()
    )
    return {
        "stamp": info["stamp"],
        "text": f"{project}\nCurrently saved\n{previous}\n\nProposed\n{_describe(policy)}\n{recipients}\n{info['scope']}",
    }


def _attempts(project, work):
    rows = []
    if isinstance(work, list):
        work = {"attempts": work}
    for item in reversed(work["attempts"]):
        handle = item.get("handle") or item["id"]
        state = item["state"]
        details = [handle, f"Attempt {item['generation']}"]
        if item.get("owner"):
            details.append(f"{item['owner']} · {item['reason']} · {item['phase']}")
        if item.get("review_due"):
            details.append("Mandatory review pending")
        if item.get("revision"):
            details.append("Graph " + item["revision"][:12])
        for worker in item.get("workers", []):
            details.append(
                f"{worker.get('integration')} · {worker.get('model')} · {worker.get('group')} · "
                f"queue {worker.get('wait', 'unknown')} s\n"
                + " · ".join(
                    f"{k} {worker.get(k, 'unknown')}"
                    for k in ("requested", "computed", "sent", "confirmed")
                )
            )
        rows.append(
            {
                "title": f"{item.get('workflow', '')} / {item.get('task', handle)} · {state}",
                "detail": "\n".join(details),
                "handle": handle,
                "generation": item["generation"],
                "state": state,
            }
        )
    for name, steps in work.get("stages", {}).items():
        for step in steps:
            if not any(r.get("workflow") == name and r["task"] == step["task"] for r in work["attempts"]):
                rows.append(
                    {
                        "title": f"{name} / {step['task']} · {step['state']}",
                        "detail": step.get("reason") or ", ".join(step["missing"]) or "Inputs ready",
                    }
                )
    # Expired consent hides results but must not hide a reservation that still blocks work.
    visible = {r.get("handle") for r in rows}
    for entry in ownership.load(project)["attempts"]:
        if entry["state"] in ownership.ACTIVE and entry["handle"] not in visible:
            rows.append(
                {
                    "title": entry["handle"],
                    "detail": "Previous approval · reconcile before release",
                    **{k: entry[k] for k in ("handle", "state", "generation")},
                }
            )
    return rows


def _overview(project):
    state = coordinator.local(project, "show", {})
    catalog = coordinator.local(project, "catalog", {})["integrations"]
    db = recipes.inspect(project)
    proposals = []
    for scope, entry in db.items():
        versions = entry["versions"]
        for key, draft in entry["drafts"].items():
            proposals.append(
                {
                    "scope": scope,
                    "draft": key,
                    "body": draft["body"],
                    "detail": f"{draft['run']} · worker {draft['worker']}\n{draft['diff']}",
                }
            )
        for v in reversed(versions):
            enabled = v["enable"]
            proposals.append(
                {
                    "scope": scope,
                    "version": v["version"],
                    "active": entry.get("active") == v["version"],
                    "body": v["body"],
                    "detail": f"{v['run']} · {', '.join(enabled['clients'])} · "
                    f"{', '.join(enabled['phases'])}\n{v['hash']}",
                }
            )
    policy = (
        state["policy"]
        or coordination.Policy(
            version=1, host="codex", mode="manual", workflow="workflow", targets={}, groups={}, routes=[]
        ).model_dump()
    )
    return {
        "status": state["status"],
        "policy": policy,
        "catalog": catalog,
        "runs": _attempts(project, state["work"]),
        "proposals": proposals,
    }


def _transfer(project, data):
    if len(data["text"]) > 256000:
        raise ValueError("Template too large.")
    template = process.Portable.model_validate_json(data["text"])
    slots = sorted({slot for n in template.nodes for slot in n.slots})
    if len(slots) > 100 or slots != list(range(len(slots))):
        raise ValueError("Invalid slot numbers.")
    if "bindings" not in data:
        return {"slots": [f"Slot {i + 1}" for i in slots], "count": len(template.nodes)}
    if len(data["bindings"]) != len(slots):
        raise ValueError("Choose every local integration.")
    local = [
        process.LocalStep(
            id=f"task-{i}",
            outcome="Pending",
            acceptance="Pending",
            writes=[f"pending-{i}"] if n.phase == "implement" else [],
        )
        for i, n in enumerate(template.nodes, 1)
    ]
    graph = process.Rebind(template=template, bindings=data["bindings"], local=local, id="imported").graph(
        config.load()
    )
    draft = graph.model_dump()
    # Do not let invented acceptance criteria or paths survive into a saved plan.
    for node in draft["nodes"]:
        node.update(outcome="", acceptance="", writes=[])
    return {"graph": draft, "layout": {}}


def editor(project, action, data):
    if action == "check":
        return coordination.dry_run(
            project,
            "codex",
            process.Graph.model_validate(data["graph"]),
            data.get("choices", {}),
            data.get("accepted", []),
        )
    if action == "structure":
        graph = process.Graph.model_validate(data["graph"])
        result = graph.dry(data["accepted"], data["choices"])
        result["notice"] = "Structure only. Project permissions and availability are unchecked."
        return result
    if action == "transfer":
        return _transfer(project, data)
    if action in ("overview", "review-policy", "confirm-policy"):
        if project not in config.load().projects:
            raise ValueError("Register a Git root in Projects first.")
        if action == "overview":
            return _overview(project)
        inspection = _inspect(project, data)
        if action == "review-policy":
            return inspection
        if data.get("stamp") != inspection["stamp"]:
            raise ValueError("Settings changed. Review the policy again.")
        return coordination.approve(
            project, coordination.Policy.model_validate(data["policy"]), expected=inspection["stamp"]
        )
    return coordinator.local(project, action, data)
