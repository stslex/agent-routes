"""One projection from the original intent to evidence on the integrated tree."""

import time
import uuid

from . import coordination, evidence, hosts, ownership, requirements, reviews
from .permissions import PlanError, digest

SCOPE = (
    "HEAD, filtered Git files, executable bits, named extra files and environment variables. "
    "Host commands are local observations. Undeclared tools, services and transient changes are outside scope."
)


def define(project, db, graph, data):
    spec = requirements.Requirements.model_validate(data)
    old = evidence.criteria(db)
    criteria = {}
    changes = []
    for c in spec.criteria:
        if graph and (
            set(c.tasks + c.reviews) - set(graph.ids)
            or any(
                s.id in c.reviews
                and (s.phase != "review" or not {s.reviews, s.id}.intersection(c.tasks))
                for s in graph.nodes
            )
        ):
            raise PlanError("Bind criteria to known tasks and review steps.")
        if c.spec_hash and requirements.source(project, c.source)[1] != c.spec_hash:
            raise PlanError("Read the changed specification again.")
        body = c.model_dump()
        previous = old.get(c.id, {})
        if all(previous.get(k) == v for k, v in body.items()) and not previous.get(
            "removed"
        ):
            criteria[c.id] = previous
            continue
        version = digest([body, len(db["revisions"])])
        criteria[c.id] = dict(body, version=version)
        changes.append(
            {
                "id": c.id,
                "change": "changed" if previous else "added",
                "before": previous,
                "after": body,
            }
        )
    for k, c in old.items():
        if k not in criteria:
            criteria[k] = dict(
                c,
                removed=True,
                version=c["version"] if c.get("removed") else digest([c, "removed"]),
            )
            if not c.get("removed"):
                changes.append({"id": k, "change": "removed", "before": c})
    revision = digest([spec.intent, criteria])
    if not db["revisions"] or db["revisions"][-1]["revision"] != revision:
        db["revisions"].append(
            {
                "revision": revision,
                "intent": spec.intent,
                "criteria": criteria,
                "graph": graph.revision if graph else None,
                "changes": changes,
                "time": time.time(),
            }
        )


def _check(project, tree, c, selector, row, attempts, cache):
    result = {
        **selector,
        "source": "host_command",
        "status": "missing",
        "reason": "run_check",
    }
    if not row:
        return result
    result.update(
        {
            k: row[k]
            for k in (
                "id",
                "source",
                "started",
                "state",
                "environment",
                "artifacts",
                "command_digest",
                "exit_code",
            )
        }
    )
    result["time"] = row.get("finished", row["started"])
    result["revision"] = row.get("tree", {}).get("source_sha256")
    test = selector["test"]
    result["outcome"] = row["tests"].get(test, "missing") if test else row["state"]
    reason = None
    if row["state"] == "passed" and row["artifacts"] and row.get("report_version") != 2:
        # Legacy records cannot establish that all reports belonged to this run.
        reason = "report_completeness_unknown"
    elif row["criteria"].get(c["id"]) != c["version"]:
        reason = "criterion_changed"
    elif selector["environment"] and row["environment"] != selector["environment"]:
        reason = "environment_changed"
    elif any(a not in row["attempts"] for a in attempts):
        reason = "attempt_changed"
    elif "tree" in row and tree != row["tree"]:
        reason = (
            "head_changed" if tree["head"] != row["tree"]["head"] else "tree_changed"
        )
    elif "external" in row:
        key = digest([row["inputs"], row["env"]])
        if key not in cache:
            try:
                cache[key] = evidence.extra(project, row["inputs"], row["env"])
            except (OSError, ValueError):
                cache[key] = None
        if row["external"] != cache[key]:
            reason = "external_inputs_changed"
    if reason:
        return dict(result, status="stale", reason=reason)
    state = row["state"]
    if state == "passed" and result["outcome"] == "passed":
        return dict(result, status="passed", reason="verified")
    if state == "pending":
        return dict(result, status="pending", reason="check_unfinished")
    reason = state
    if state == "invalid_report" and row.get("report_error") == "ambiguous_reports":
        reason = "ambiguous_reports"
    elif state in ("passed", "incomplete") and result["outcome"] != "passed":
        reason = result["outcome"]
    return dict(result, status="failed", reason=reason, counts=row.get("counts", {}))


def summary(project, db, graph, view):
    tree = view.tree
    latest = view.latest
    criteria = evidence.criteria(db)
    revision = db["revisions"][-1] if db["revisions"] else {}
    checks = {}
    for check in db["checks"]:
        if check["source"] == "host_command":
            key = check["name"], check["variant"]
            checks[*key, check["environment"]] = check
            checks[*key, None] = (
                check  # An unqualified selector follows the latest run.
            )
    rows, cache, issues = [], {}, []
    obligations = []
    replacements = []
    for impl in latest.values():
        if impl["state"] != "accepted":
            continue
        recovery = view.recovery(impl)
        if recovery:
            issues.append("integration_required")
            if recovery == "preview-replacement":
                replacements.append({"task": impl["task"], **reviews.reference(impl)})
        if view.due(impl):
            review = view.review(impl)
            issues.append("mandatory_review")
            obligations.append(
                {
                    "task": impl["task"],
                    "implementation": reviews.reference(impl),
                    "review_task": impl.get("review_task"),
                    "base": impl["inputs"]["base"],
                    "review": reviews.reference(review) if review else None,
                    "reasons": view.status(review)["reasons"]
                    if review
                    else ["not_started"],
                    "next": recovery
                    or (
                        "renew-review"
                        if review and review["state"] == "accepted"
                        else "inspect_or_preview"
                    ),
                }
            )
    group_status = []
    for r in latest.values():
        if not r["reviews"]:
            continue
        detail = view.status(r)
        if r["owner"] == "route":
            group_status.append(
                {
                    "task": r["task"],
                    "state": r["state"],
                    **reviews.reference(r),
                    **detail,
                }
            )
        if (
            not detail["current"]
            and r["state"] == "accepted"
            and (
                evidence.requires_review(db, r)
                or graph
                and any(n.id == r["task"] and not n.optional for n in graph.nodes)
            )
            and not any(o["review"] == reviews.reference(r) for o in obligations)
        ):
            obligations.append(
                {
                    "task": r["reviews"],
                    "review_task": r["task"],
                    "review": reviews.reference(r),
                    "base": r["inputs"]["base"],
                    "reasons": detail["reasons"],
                    "next": view.recovery(latest[r["reviews"]])
                    if "integration_required" in detail["reasons"]
                    else "renew-review",
                }
            )
    if graph and any(
        latest.get(s.id, {}).get("state") != "accepted"
        or s.reviews
        and not view.status(latest[s.id])["current"]
        for s in graph.nodes
        if not s.optional
    ):
        issues.append("required_steps")
    if not any(c["required"] and not c.get("removed") for c in criteria.values()):
        issues.append("no_required_criteria")
    decisions = {(d["criterion"], d["proof"]): d for d in db["decisions"]}
    for k, c in criteria.items():
        tasks = [latest.get(t) for t in c["tasks"]]
        attempts = [dict(task=r["task"], **reviews.reference(r)) for r in tasks if r]
        planned = [
            {
                "task": t,
                "outcome": next((s.outcome for s in graph.nodes if s.id == t), None)
                if graph
                else None,
                "state": latest.get(t, {}).get("state", "missing"),
                "integrated": latest.get(t, {})
                .get("integrated_inputs", {})
                .get("source_sha256"),
            }
            for t in c["tasks"]
        ]
        tests = [
            _check(
                project,
                tree,
                c,
                sel,
                checks.get((sel["name"], sel["variant"], sel["environment"])),
                attempts,
                cache,
            )
            for sel in c["checks"]
        ]
        team = []
        implicit = [r["task"] for r in tasks if r and r["reviews"]]
        for task in dict.fromkeys([*c["reviews"], *implicit]):
            r = latest.get(task)
            if (
                r
                and r["reviews"]
                and (task in implicit or r["reviews"] in c["tasks"])
                and (r["owner"] == "route" or task not in c["reviews"])
            ):
                team.append(
                    dict(
                        task=task,
                        source="worker_report" if r["owner"] == "route" else r["owner"],
                        time=r["updated"],
                        **reviews.reference(r),
                        **view.status(r),
                    )
                )
            else:
                team.append(
                    {"task": task, "current": False, "reasons": ["missing_review"]}
                )
        stale_spec = False
        if c.get("spec_hash"):
            try:
                stale_spec = (
                    requirements.source(project, c["source"])[1] != c["spec_hash"]
                )
            except (OSError, ValueError):
                stale_spec = True
        if c.get("removed"):
            state, reason, action = (
                "pending",
                "removed",
                "Acknowledge removal with a reason",
            )
        elif stale_spec:
            state, reason, action = (
                "stale",
                "spec_changed",
                "Inspect spec and revise coverage",
            )
        elif not tasks or (not tests and not team and c["condition"] != "host"):
            state, reason, action = (
                "uncovered",
                "no_mapping",
                "Bind a result and acceptance condition",
            )
        elif any(not r or r["state"] != "accepted" for r in tasks):
            state, reason, action = (
                "missing",
                "result_not_accepted",
                "Inspect and accept the planned result",
            )
        elif any(not view.present(r) for r in tasks) or any(
            "integration_required" in r["reasons"] for r in team
        ):
            state, reason, action = (
                "stale",
                "integration_required",
                "Restore the accepted patch or preview a manual replacement in Delivery"
                if any(
                    v["task"] in c["tasks"]
                    or any(r["reviews"] == v["task"] for r in tasks)
                    for v in replacements
                )
                else "Restore intact evidence or start a fresh authorized workflow",
            )
        elif any(t["status"] != "passed" for t in tests):
            t = min(
                tests,
                key=lambda x: ["failed", "stale", "missing", "pending", "passed"].index(
                    x["status"]
                ),
            )
            state, reason, action = (
                t["status"],
                t["reason"],
                f"Run {t['name']} ({t['variant']})"
                + (f" in {t['environment']}" if t.get("environment") else "")
                + (
                    " with an empty report directory"
                    if t["reason"] == "ambiguous_reports"
                    else ""
                ),
            )
        elif any(view.due(r) for r in tasks) or any(not r["current"] for r in team):
            state, reason, action = (
                "stale",
                "review_required",
                "Inspect and repeat the full review",
            )
        else:
            state, reason, action = (
                "pending",
                "host_decision",
                "Inspect evidence and confirm",
            )
        proof = digest(
            [
                tree,
                digest(revision["intent"]),
                c["version"],
                attempts,
                tests,
                team,
                reason,
                [
                    reviews.reference(view.review(r))
                    for r in tasks
                    if r and r["follow_up"] and view.review(r)
                ],
            ]
        )
        decision = decisions.get((k, proof))
        if decision and decision["action"] == "except":
            state, action = "excepted", "Revisit exception on change"
        elif decision and decision["action"] == "accept" and reason == "host_decision":
            state, reason, action = "confirmed", "host_accepted", "No action"
        if (c["required"] or c.get("removed")) and state not in (
            "confirmed",
            "excepted",
        ):
            issues.append(reason)
        rows.append(
            dict(
                **c,
                selector_ids=_selector_ids(db, c),
                planned=planned,
                attempts=attempts,
                evidence=tests,
                review_evidence=team,
                status=state,
                reason=reason,
                next=action,
                decision=decision,
                proof=proof,
            )
        )
    proof = digest(
        [
            revision.get("revision"),
            tree,
            [(r["proof"], r["decision"]) for r in rows],
            issues,
            [(r["handle"], r["state"]) for r in latest.values()],
        ]
    )
    exceptions = sum(r["status"] == "excepted" for r in rows)
    status = (
        "not_configured"
        if not criteria
        else "blocked"
        if issues
        else ("accepted_with_exceptions" if exceptions else "confirmed")
    )
    return {
        "workflow": db["workflow"],
        "status": status,
        "tree": tree,
        "graph": graph.revision if graph else None,
        "requirements": revision.get("revision"),
        "changes": revision.get("changes", []),
        "intent": revision.get("intent"),
        "scope": SCOPE,
        "reasons": sorted(set(issues)),
        "obligations": obligations,
        "replacements": replacements,
        "groups": group_status,
        "criteria": rows,
        "exceptions": exceptions,
        "passed": len(
            {v["id"] for r in rows for v in r["evidence"] if v["status"] == "passed"}
        ),
        "checked_at": time.time(),
        "proof": proof,
    }


def _selector_ids(db, criterion):
    # UI identity is independent of evidence versions. Bootstrap old records
    # once, then carry each ID across edits, including moves and renames.
    saved = db.get("selector_ids", {}).get(criterion["id"])
    if saved and saved["version"] == criterion["version"]:
        return saved["ids"]
    return [
        digest([criterion["version"], i])[:32] for i in range(len(criterion["checks"]))
    ]


def _edited_checks(db, old, data):
    error = (
        "Incomplete check or environment bindings. Reload Delivery in an updated panel."
    )
    previous = old.get("checks", [])
    checks = data["item"]["checks"]
    if "selectors" not in data:
        if any(c["environment"] for c in previous):
            # A legacy editor can round-trip the exact visible list only.
            if checks != [
                {k: c[k] for k in ("name", "variant", "test")} for c in previous
            ]:
                raise PlanError(error)
            return previous, None
        if previous and "checks" not in data:
            raise PlanError(error)
        return checks, None

    selectors = data["selectors"]
    removed = data.get("removedSelectors", [])
    if (
        not isinstance(selectors, list)
        or not isinstance(removed, list)
        or not all(isinstance(key, str) for key in removed)
    ):
        raise PlanError(error)
    known = set(_selector_ids(db, old)) if old else set()
    seen, keys, result = set(), [], []
    for row in selectors:
        if not isinstance(row, dict) or set(row) != {
            "id",
            "check",
            "variant",
            "test",
            "environment",
        }:
            raise PlanError(error)
        key = row["id"]
        if (
            not isinstance(key, str)
            or key in seen
            or (key not in known and not key.startswith("new-"))
        ):
            raise PlanError(error)
        seen.add(key)
        keys.append(key if key in known else uuid.uuid4().hex)
        result.append(
            requirements.Check(
                name=row["check"],
                variant=row["variant"],
                test=row["test"],
                environment=row["environment"],
            ).model_dump()
        )
    if known - seen != set(removed) or len(removed) != len(set(removed)):
        raise PlanError(error)
    if "checks" in data and checks != [
        {k: c[k] for k in ("name", "variant", "test")} for c in result
    ]:
        raise PlanError(error)
    return result, keys


def local(project, action, data, *, host=None):
    workflow = data["workflow"]
    with ownership.locked(project):
        active_host = coordination.local_host(project, workflow) if host is None else host
        _, policy, consent, graph = coordination._access(project, active_host, workflow)
        db = evidence.load(project, workflow, consent)
        if action == "spec":
            return requirements.propose(project, data["path"])
        if action == "history":
            return db
        if action == "edit-criterion":
            if data.get("revision") != (
                db["revisions"][-1]["revision"] if db["revisions"] else None
            ):
                raise PlanError("Requirements changed. Reload Delivery.")
            previous = evidence.criteria(db)
            items = [
                {k: v for k, v in c.items() if k in requirements.Criterion.model_fields}
                for c in previous.values()
                if not c.get("removed") and c["id"] != data["id"]
            ]
            keys = None
            if not data.get("remove"):
                old = previous.get(data["id"], {})
                item = data["item"]
                item["checks"], keys = _edited_checks(db, old, data)
                items.append(
                    {
                        **item,
                        "source": old.get("source", "manual"),
                        "spec_hash": old.get("spec_hash"),
                    }
                )
            define(project, db, graph, {"intent": data["intent"], "criteria": items})
            if keys is not None:
                db.setdefault("selector_ids", {})[data["id"]] = {
                    "version": evidence.criteria(db)[data["id"]]["version"],
                    "ids": keys,
                }
            evidence.save(project, consent, db)
        if action == "define":
            define(project, db, graph, data["requirements"])
            evidence.save(project, consent, db)
        journal = ownership.load(project)
        ownership.reconcile(journal)
        view = reviews.View(project, journal, workflow, consent, host=active_host, source=policy._source)
        result = summary(project, db, graph, view)
        if action == "decision":
            if data["proof"] != result["proof"]:
                raise PlanError("Evidence changed. Reload Delivery before deciding.")
            key = data.get("criterion")
            selected = [
                r
                for r in result["criteria"]
                if r["id"] == key
                or key is None
                and r["reason"] == "host_decision"
                and not r["decision"]
            ]
            choice = data["action"]
            reason = data.get("reason", "").strip()
            if (
                not selected
                or choice not in ("accept", "except")
                or choice == "except"
                and (not key or not reason)
            ):
                raise PlanError("Choose a criterion and explain any exception.")
            for r in selected:
                if choice == "accept" and r["reason"] != "host_decision":
                    raise PlanError("Verify the criterion first.")
                db["decisions"].append(
                    {
                        "criterion": r["id"],
                        "proof": r["proof"],
                        "source": "host_decision",
                        "action": choice,
                        "reason": reason[:300],
                        "time": time.time(),
                        "tree": result["tree"],
                        "requirements": result["requirements"],
                    }
                )
            evidence.save(project, consent, db)
            result = summary(project, db, graph, view)
        return result


def compact(project, host, workflow, criterion=None):
    if host not in hosts.BY_ID:
        raise PlanError("Coordination is off for this host and project.")
    info = local(project, "delivery", {"workflow": workflow}, host=host)
    rows = info.pop("criteria")
    info.pop("replacements")
    for group in info["groups"]:
        group.pop("artifacts", None)
        group.pop("blockers", None)
    info.pop("intent", None)
    info.pop("changes", None)
    info.pop("proof", None)
    if criterion:
        row = next((r for r in rows if r["id"] == criterion), None)
        if not row:
            raise PlanError("Unknown criterion.")
        info["criterion"] = {
            k: row[k]
            for k in (
                "id",
                "text",
                "tasks",
                "reviews",
                "status",
                "reason",
                "next",
                "attempts",
                "version",
            )
        }
        info["checks"] = [
            {k: v for k, v in item.items() if k != "artifacts"}
            for item in row["evidence"]
        ]
    else:
        info["criteria"] = [
            {k: r[k] for k in ("id", "required", "status", "reason", "next")}
            for r in rows
        ]
    return info
