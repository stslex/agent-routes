"""Presentation data and local-only actions shared by the two workflow editors."""

import time

from . import (
    command_access,
    config,
    coordination,
    coordinator,
    delivery,
    hosts,
    ownership,
    process,
    recipes,
    workflows,
)


def _host_name(host):
    spec = hosts.BY_ID.get(host)
    return spec.name if spec else host


def _describe(policy):
    mode = "Manual · " + policy.workflow if policy.workflow else policy.mode.capitalize()
    lines = [
        f"Host · {_host_name(policy.host)} ({policy.host})",
        f"{mode} · {policy.native} · {policy.parallel} simultaneous · {policy.calls} calls per workflow",
        "Installed commands only, including future installations. Project limits still apply."
        if policy.mode == "commands" else "Template · " + (policy.graph or "Any valid plan"),
        "Routes · " + (", ".join(policy.routes) or "None"),
        "Recipes · " + (", ".join(policy.recipes) or "None"),
    ]
    for key, b in policy.targets.items():
        lines.append(
            f"{key} · {b.model or 'route default'} · {', '.join(b.phases)} · {b.mode} {' / '.join(b.levels)} · "
            f"{b.group} × {policy.groups[b.group]} · preference {b.preference}"
        )
        if b.profile_skills:
            lines.append("Read-only profile skills")
        if b.keyring_account:
            lines.append(f"Account checked before launch · {b.keyring_account[:12]}")
    return "\n".join(lines)


def _inspect(project, data):
    policy = coordination.Policy.model_validate(data["policy"])
    # A legacy manual template can be approved again after switching policies.
    # Show the fresh ID in the receipt before the user consents to it.
    path = coordination.path(project)
    if policy.library and policy.workflow == policy.graph:
        try:
            _, saved = coordination.read_policy(project)
        except (OSError, ValueError):
            saved = None
        if not saved or saved.library != policy.library:
            used = {row["workflow"] for row in ownership.load(project)["attempts"]}
            suffix = 1
            while policy.workflow in used:
                suffix += 1
                tail = f"-{suffix}"
                policy.workflow = policy.graph[:40 - len(tail)] + tail
    info = coordinator.local(project, "inspect", policy.model_dump())
    if policy.graph and "graph" in data and process.Graph.model_validate(data["graph"]).revision != info["revision"]:
        raise ValueError("Save the edited template before approving this policy.")
    current = coordination.Policy.model_validate(info["current"]) if info["current"] else None
    previous = (
        _describe(current)
        if current
        else ("Saved coordination policy is invalid. Review and approve locally." if path.exists() else "Off")
    )
    change = info.get("host_change")
    if change and change["active_reservations"]:
        previous += "\nActive reservations will remain after the host change."
        for row in change["active_reservations"]:
            previous += f"\n{_host_name(row['host'])} · {row['handle']} · Attempt {row['generation']} · {row['state']}"
    recipients = "\n".join(f"{key} · {label}" for key, label in info["recipients"].items())
    return {
        # Keep the original text for older clients. Native editors render the
        # exact inspected values, translating only headings and enum labels.
        "project": str(project),
        "current": current.model_dump() if current else None,
        **({"host_change": change} if change else {}),
        "proposed": info["policy"],
        "revision": info["revision"],
        "recipients": info["recipients"],
        "scope": info["scope"],
        "stamp": info["stamp"],
        "text": f"{project}\nCurrently saved\n{previous}\n\nProposed\n{_describe(policy)}\n{recipients}\n{info['scope']}",
    }


def _attempts(project, work):
    rows = []
    if isinstance(work, list):
        work = {"attempts": work}
    titles = {
        row["workflow"]: f"$workflow-{row['command']} · {row['workflow']}"
        for row in work["attempts"] if row.get("command")
    }
    for item in reversed(work["attempts"]):
        handle = item.get("handle") or item["id"]
        name = item.get("workflow", "")
        state = item["state"]
        host = item.get("host", "codex")
        task = item.get("task", handle)
        title = f"{titles.get(name, name)} / {task}" if name else task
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
                "title": f"{title} · {_host_name(host)} · {state}",
                "detail": "\n".join(details),
                "host": host,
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
                        "title": f"{titles.get(name, name)} / {step['task']} · {step['state']}",
                        "detail": step.get("reason") or ", ".join(step["missing"]) or "Inputs ready",
                    }
                )
    # Expired consent hides results but must not hide a reservation that still blocks work.
    visible = {r.get("handle") for r in rows}
    journal = ownership.load(project)
    ownership.reconcile(journal)
    for entry in journal["attempts"]:
        if entry["handle"] in visible:
            continue
        if entry["state"] in ownership.ACTIVE:
            prev_id = entry.get("host", "codex")
            rows.append(
                {
                    "title": f"{entry['handle']} · {_host_name(prev_id)}",
                    "detail": "Previous approval · reconcile before release",
                    "host": prev_id,
                    **{k: entry[k] for k in ("handle", "state", "generation")},
                }
            )
        elif entry.get("command"):
            # Keep a local history label without offering actions or delivery
            # for a command that is no longer authorized.
            rows.append({
                "title": f"$workflow-{entry['command']} · {entry['workflow']} / {entry['task']}",
                "detail": f"Archived · {entry['state']}",
            })
    return rows


def _overview(project):
    state = coordinator.local(project, "show", {"light": True})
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
    settings = config.load().saved_grants()
    allowed_hosts = [spec.id for spec in hosts.SPECS if settings.host_allowed(project, spec.id)]
    policy = state["policy"] or {
        "version": 1,
        "host": allowed_hosts[0] if len(allowed_hosts) == 1 else "",
        "mode": "commands",
        "workflow": None,
        "native": "managed",
        "routes": [],
        "targets": {},
        "groups": {},
        "parallel": 2,
        "calls": 4,
        "graph": None,
        "recipes": [],
    }
    return {
        "status": state["status"],
        "commandsBlocked": command_access.block_path(project).exists(),
        "host": state["host"],
        "hosts": [
            {
                "id": spec.id,
                "name": spec.name,
                "allowed": spec.id in allowed_hosts,
                "capabilities": coordination.host_capabilities(spec.id),
            }
            for spec in hosts.SPECS
        ],
        "policy": policy,
        "catalog": catalog,
        "runs": _attempts(project, state["work"]),
        "workflows": sorted({r["workflow"] for r in state["work"]["attempts"]})
        if isinstance(state["work"], dict)
        else [],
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
            writes=[f"pending-{i}"] if n.phase == "implement" and not n.host_paths else [],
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


def _time(stamp):
    return (
        time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(stamp)) if stamp else "never"
    )


def _criterion(row):
    lines = [
        row["text"],
        f"{row['source']} · {row['version'][:12]} · {row['condition']}",
    ]
    for task in row["planned"]:
        lines.append(
            f"{task['task']} · {task['outcome'] or 'Local result'} · {task['state']} · {(task['integrated'] or 'no revision')[:12]}"
        )
    for attempt in row["attempts"]:
        lines.append(f"{attempt['handle']} · generation {attempt['generation']}")
    for check in row["evidence"]:
        lines.append(
            f"{check['name']} · {check['variant']} · {check['test'] or 'whole check'} · "
            f"{check.get('environment') or 'any environment'} · "
            f"{check.get('outcome', 'missing')} · {check['source']} · {check['reason']}"
        )
        if counts := check.get("counts"):
            lines.append("Suite · " + ", ".join(f"{n} {state}" for state, n in sorted(counts.items())))
        if check.get("time"):
            lines.append(
                f"{_time(check['time'])} · tree {(check['revision'] or 'unknown')[:12]}"
            )
            lines.append(
                f"Exit {check['exit_code']} · command SHA256 {check['command_digest']}"
            )
            lines.extend(
                a["format"] + " · SHA256 " + a["sha256"] for a in check["artifacts"][:4]
            )
    for review in row["review_evidence"]:
        lines.append(
            f"Review {review['task']} · {review.get('handle', 'missing')} · "
            + (", ".join(review["reasons"]) or "current")
        )
    if row["decision"]:
        d = row["decision"]
        lines.append(f"Host · {d['action']} · {_time(d['time'])} · {d['reason']}")
    checks = [
        v["name"] + "@" + v["variant"] + ("#" + v["test"] if v["test"] else "")
        for v in row["checks"]
    ]
    return {
        "id": row["id"],
        "title": row["id"] + " · " + row["status"] + " · " + row["reason"],
        "detail": "\n".join(lines),
        "next": row["next"],
        "canAccept": row["reason"] == "host_decision" and row["status"] == "pending",
        "text": row["text"],
        "tasks": ", ".join(row["tasks"]),
        "checks": ", ".join(checks),
        "selectors": [
            {
                "id": key,
                "check": v["name"],
                "variant": v["variant"],
                "test": v["test"],
                "environment": v["environment"],
            }
            for key, v in zip(row["selector_ids"], row["checks"], strict=True)
        ],
        "reviews": ", ".join(row["reviews"]),
        "required": row["required"],
        "manual": row["condition"] == "host",
        "removed": bool(row.get("removed")),
    }


def _delivery(project, data):
    name = data["workflow"]
    op = data.get("mode", "open")
    replacement = None
    if op == "remove":
        info = delivery.local(project, "edit-criterion", {**data, "remove": True})
    elif op == "save":

        def fields(key):
            value = data.get(key, "")
            if not isinstance(value, str):
                raise TypeError("Invalid criterion fields. Reload Delivery.")
            return [x.strip() for x in value.split(",") if x.strip()]

        checks = []
        for value in fields("checks"):
            check, _, test = value.partition("#")
            key, _, variant = check.partition("@")
            checks.append(
                {"name": key, "variant": variant or "default", "test": test or None}
            )
        item = {
            "id": data["id"],
            "text": data["text"],
            "tasks": fields("tasks"),
            "checks": checks,
            "reviews": fields("reviews"),
            "required": data["required"],
            "condition": "host" if data["manual"] else "all",
        }
        info = delivery.local(
            project, "edit-criterion", {**data, "item": item, "remove": False}
        )
    elif op in ("accept", "except"):
        info = delivery.local(
            project, "decision", {**data, "action": op, "criterion": data["id"]}
        )
    else:
        if op == "renew":
            coordinator.local(project, "renew-review", data)
        if op == "preview-replacement":
            replacement = coordinator.local(project, op, data)
        if op == "accept-replacement":
            coordinator.local(project, op, {**data, "proof": data["replacementProof"]})
        info = delivery.local(project, "delivery", {"workflow": name})
    lines = [
        f"HEAD {info['tree']['head'][:12]} · tree {info['tree']['source_sha256'][:16]} · {_time(info['checked_at'])}",
        f"Graph {(info['graph'] or 'unbound')[:12]} · requirements {(info['requirements'] or 'none')[:12]}",
        f"{info['passed']} passed checks · {info['exceptions']} exceptions · "
        + ", ".join(info["reasons"]),
    ]
    for change in info["changes"]:
        if change["change"] != "added":
            lines.append(
                f"{change['id']} · {change['change']} · previously {change['before']['text'][:140]}"
            )
    for g in info["groups"]:
        lines.append(
            f"{g['task']} · {g['state']} · {g['completed']}/{g['total']} completed · "
            f"{g['valid']}/{g['total']} valid reports · {len(g['blockers'])} blocking findings · "
            + ", ".join(g["reasons"])
        )
    for o in info["obligations"]:
        lines.append(f"Review {o['task']} against {o['base'][:12]} · {o['next']}")
    if op == "accept-replacement":
        lines.append("Manual generation accepted. Run fresh checks and repeat the required reviews.")
    if op == "renew":
        lines.append("Authorized. Preview the full review with a new request ID.")
    return {
        "workflow": name,
        "intent": info["intent"] or "",
        "revision": info["requirements"],
        "proof": info["proof"],
        "title": "Delivery · " + info["status"],
        "detail": "\n".join(lines),
        "rows": [_criterion(r) for r in info["criteria"]],
        "replacements": info["replacements"],
        "replacement": replacement,
        "renew": [
            {**o["review"], "task": o["review_task"] or o["task"]}
            for o in info["obligations"]
            if o["next"] == "renew-review"
        ],
    }


def _command_editor(name, action, data):
    """A local selector, never passed to project or filesystem operations."""
    if action in ("revoke", "pause", "resume", "review-policy", "confirm-policy"):
        return command_access.manage(name, action, data)
    _, graph = workflows.installed(name)
    members = {key for step in graph.nodes for key in step.alternatives}
    settings = config.load().saved_grants()
    if action == "verify-account":
        if data.get("integration") not in members:
            raise ValueError("Select exactly the integrations used by this workflow.")
        return coordinator.verify_account(settings, data)
    if action != "overview":
        raise ValueError("Choose a project for this action.")
    current = command_access.read(name)
    catalog = coordinator.catalog_rows(settings, None, {}, members=members)
    budgets = {row["integration"]: row["budget"] for row in catalog}
    targets, groups = {}, {}
    for step in graph.nodes:
        for key in step.alternatives:
            group = "chatgpt" if budgets.get(key) == "ChatGPT account" else "shared"
            groups[group] = 1
            member = targets.setdefault(key, coordination.Binding(
                group=group, phases=[step.phase], mode=step.effort, levels=step.levels
            ))
            if step.phase not in member.phases:
                member.phases.append(step.phase)
            if member.mode == step.effort == "choose":
                member.levels = list(dict.fromkeys(member.levels + step.levels))
    calls = sum(len(n.alternatives) if n.phase == "review" else int(bool(n.alternatives)) for n in graph.nodes)
    policy = {
        "version": 1, "host": "", "mode": "commands", "native": "managed", "routes": [],
        "workflow": None, "graph": None, "targets": {k: b.model_dump() for k, b in targets.items()},
        "groups": groups, "parallel": 2, "calls": max(1, calls),
        "recipes": [],
    }
    return {
        "status": command_access.status(settings, name, current),
        "commandScope": command_access.SCOPE,
        "host": current.policy.host if current else None,
        "hosts": [{"id": spec.id, "name": spec.name, "allowed": True,
                   "capabilities": coordination.host_capabilities(spec.id)} for spec in hosts.SPECS],
        "policy": current.policy.model_dump() if current else policy,
        "catalog": catalog,
        "runs": [], "workflows": [], "proposals": [],
    }


def editor(project, action, data):
    if action.startswith("library-"):
        return workflows.editor(action, data)
    if project.startswith(command_access.PREFIX):
        return _command_editor(project.removeprefix(command_access.PREFIX), action, data)
    if action == "delivery-panel":
        return _delivery(project, data)
    if action == "check":
        return coordination.dry_run(
            project,
            coordination.local_host(project),
            process.Graph.model_validate(data["graph"]),
            data.get("choices", {}),
            data.get("accepted", []),
        )
    if action in ("structure", "export") and not data["graph"].get("id"):
        # The command is generated from the name at save time. Neither local
        # preview nor anonymous export requires a final, unique library ID.
        data = {**data, "graph": {**data["graph"], "id": "workflow"}}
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
            project, coordination.Policy.model_validate(inspection["proposed"]), expected=inspection["stamp"]
        )
    return coordinator.local(project, action, data)
