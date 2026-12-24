"""Desktop operations shared by the Qt and Swift front ends."""

import json
import re
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from . import (
    activity,
    analytics,
    clients,
    config,
    diagnostics,
    grants,
    history,
    hosts,
    jobs,
    messages,
    permissions,
    presets,
    reports,
    retry,
)


def preview(project, route, host, phase, *, catalog=None, members=None):
    """Illustrate a standard assignment from the saved catalog, without user prompts."""
    try:
        settings = config.load()
    except (OSError, ValueError):
        return {"allowed": False, "summary": "Cannot read project settings. Check the configuration."}
    if catalog is not None:
        if settings != catalog:
            return {"allowed": False, "summary": "Settings changed. Reload before checking this route."}
        # The project editor explicitly previews saved permissions. The CLI
        # and MCP preview the effective access for an actual launch.
        settings = settings.saved_grants()
    selected = settings.routes.get(route)
    if not selected or phase not in jobs.TASK_LABELS:
        return {"allowed": False, "summary": "Choose a saved route and phase."}
    count = 1 if phase == "review" else len(selected.members if members is None else members)
    tasks = [
        jobs.Task(goal="Preview", paths=[f"assignment-{i}"] if phase == "implement" else [])
        for i in range(count)
    ]
    result = jobs.preview(route, project, phase, tasks, host=host, catalog=settings, members=members)
    if options := result.get("host_options"):
        # A local illustration cannot choose on the host's behalf. Check fixed
        # members and display the eligible destinations for each delegated member.
        scoped = settings.for_route(route)
        keys = selected.members if members is None else members
        fixed = [{"integration": k, "level": selected.level(k, scoped.targets[k], phase)}
                 for k in keys if k not in options["choices"]]
        manual = permissions.assess(scoped, project, fixed)
        rows = [f"{k} · {scoped.targets[k].model or '—'}" for k in manual]
        rows.extend(f"{k} · " + (", ".join(ids) or "—") for k, ids in options["models"].items())
        blocked = any(r.issue for r in manual.values()) or any(not v for v in options["models"].values())
        message = ("Check project access and refresh the available models." if blocked else
                   "The host chooses at launch. Check recipients, models and effort in the launch preview.")
        return {"allowed": False, "pending": not blocked, "summary": "\n".join([
            message, *rows, result["read_scope"], result["write_scope"],
        ])}
    count = result["count"]
    lines = [f"{host} · {phase} · {count} {'worker' if count == 1 else 'workers'}"]
    lines.append(f"Up to {selected.limit} at once across this route. Extra workers wait in order.")
    for row in result["workers"]:
        label = f"{row['integration']} · {row['model']} · {row['effort']}"
        if row.get("review_role"):
            label += " · " + row["review_role"]
        if row["profile"]:
            label += " · " + row["profile"]
        if row["destination"]:
            label += " · " + row["destination"]
        if row["network"]:
            label += " · " + row["network"]
        lines.extend(["", label, f"{row['auth']} · Source {row['budget']}"])
    lines.extend(["", result["read_scope"], result["write_scope"], result["review"]])
    follow_up = result.get("follow_up", {})
    if follow_up.get("required"):
        lines.append(f"Required review · {follow_up['count']} additional workers · "
                     f"Sources {', '.join(follow_up['budgets'])}")
        for row in follow_up["reviewers"]:
            lines.append(f"{row['integration']} · {row['model']} · {row['review_role'] or 'general'} · "
                         f"{row['effort']} · {row['auth']} · {row['budget']} · "
                         f"recipient {row['recipient_id'] or 'unverified'}"
                         + (f" · {row['network']}" if row["network"] else ""))
        lines.extend("Review blocked · " + issue for issue in follow_up["blockers"])
        lines.append("Unchecked · " + ", ".join(follow_up["unchecked"]))
        lines.append(follow_up["next"])
    else:
        for reviewer in result.get("reviewers", []):
            lines.append(f"{reviewer['integration']} · {reviewer['review_role'] or 'general'} · {reviewer['effort']}")
    lines.append(result.get("quota_observations", {}).get("label", "Remaining quota unknown"))
    lines.extend("Blocked · " + problem for problem in result["blockers"])
    return {"allowed": result["allowed"], "summary": "\n".join(lines)}


def run_progress(run):
    return {
        "completed": run["completed"],
        "count": run["count"],
        "locked": run["phase"] == "review" and not run["finished"],
        "review_incomplete": run.get("review_incomplete", False),
    }


def token_summary(tokens):
    """Format exact Python integers before crossing the Qt and Swift bridges."""
    if not isinstance(tokens, dict):
        return "—"

    def count(key):
        value = tokens.get(key)
        return f"{value:,}" if type(value) is int and value >= 0 else None

    incoming, outgoing = count("input_tokens"), count("output_tokens")
    cached, reasoning = count("cached_input_tokens"), count("reasoning_output_tokens")
    if not any((incoming, outgoing, cached, reasoning)):
        return "—"
    parts = ["Partial"] if tokens.get("partial") else []
    parts.append(f"{incoming or '—'} in" + (f" ({cached} cached)" if cached else ""))
    parts.append(f"{outgoing or '—'} out" + (f" ({reasoning} reasoning)" if reasoning else ""))
    return "  ·  ".join(parts)


def worker_row(run, worker):
    live = worker["state"] not in history.DONE
    end = worker.get("finished_at") or worker["updated"]
    row = {
        **worker,
        # Only live icons use the last step. The inspector reads its own timeline.
        **activity.details(run, worker, include_steps=live),
        "run": run["id"],
        "key": f"{run['id']}/{worker['worker']}",
        "route": run["name"],
        "host": {"agy": "Antigravity", "opencode": "OpenCode", "zcode": "ZCode"}.get(
            run.get("host"), "Codex"
        ),
        "phase": run["phase"],
        "live": live,
        "duration": activity.elapsed(run, worker, end),
        **run_progress(run),
    }
    if guidance := messages.worker(worker.get("error"), worker["state"]):
        row["guidance"] = guidance
    row["tokenSummary"] = token_summary(row.pop("tokens", None))
    return row


def save(settings, group, key, operation, data, original=None):
    if group not in ("preferences", "projects", "targets", "routes"):
        raise ValueError("Unknown group")
    if operation not in ("add", "edit", "remove"):
        raise ValueError("Unknown operation")
    key = key.strip()
    if original is None:
        original = key
    if operation == "remove":
        key = original
    previous = settings
    if group == "routes" and operation != "remove" and "copies" in data:
        # Keep new integrations in the draft until the entire route validates.
        data = dict(data)
        copies = data.pop("copies")
        if not isinstance(copies, dict):
            raise ValueError("Check the integration ID and reopen this route.")
        targets = settings.targets.copy()
        for new, source in copies.items():
            if (
                not isinstance(new, str) or not re.fullmatch(config.SLUG, new)
                or new in targets or new not in data["members"]
                or not isinstance(source, str) or source not in settings.targets
            ):
                raise ValueError("Check the integration ID and reopen this route.")
            targets[new] = settings.targets[source].model_copy(deep=True)
        settings = settings.model_copy(update={"targets": targets})
    if operation == "edit" and group in ("routes", "targets"):
        checked = config.edit_entry(settings, group, original, key, data)
    else:
        values = settings.model_dump()
        update_entry(values, group, key, operation, data)
        checked = config.Settings.model_validate(values)
    config.save_catalog(checked, previous)
    return checked


def update_entry(values, group, key, operation, data):
    if group == "preferences":
        for field in ("tray", "name", "timeout_minutes"):
            values[field] = data[field]
        if "allow_all" in data:
            values["allow_all"] = data["allow_all"]
        return
    entries = values[group]
    if operation == "add" and key in entries:
        raise ValueError("This ID is already in use.")
    if operation != "add" and key not in entries:
        raise ValueError("This item no longer exists.")
    if operation == "remove":
        del entries[key]
        if group == "projects":
            values["access"].pop(key, None)
            values["policies"].pop(key, None)
        elif group == "targets":
            for policy in values["policies"].values():
                config.remove_grants(policy, key)
    elif group == "projects":
        if not (Path(key) / ".git").exists() or str(Path(key).resolve()) != key:
            raise ValueError("Choose the root of a Git repository.")
        entries[key] = data["allow"]
        if "policy" in data:
            if data["policy"] is None:
                values["policies"].pop(key, None)
            else:
                values["policies"][key] = data["policy"]
        if data.get("access"):
            values["access"][key] = data["access"]
        else:
            values["access"].pop(key, None)
    else:
        entries[key] = data


def inspect(run_id, number):
    try:
        path = jobs.directory(run_id, number)
        run = history.status(run_id)
        worker = run["workers"][number - 1]
    except (OSError, ValueError, KeyError, IndexError):
        return {"issue": "The run is no longer available."}
    steps, total = activity.event_window(run_id, number, count=run["count"])
    data = {"steps": steps, "total": total, "root": run["project"], **run_progress(run)}
    data["tokenSummary"] = token_summary(worker.get("tokens"))
    data["retrySummary"] = retry.describe(run, number)
    data["attemptSummary"] = analytics.attempt_summary(run, worker, data["tokenSummary"])
    if decision := worker.get("decision"):
        details = (f"Group {decision['group']} · requested {decision['requested']} · effective {decision['computed']}"
                   f" · sent {decision['sent']} · provider confirmed {decision['confirmed']}")
        data["attemptSummary"] = "\n".join(filter(None, (data["attemptSummary"], details)))
    if run.get("review_incomplete"):
        data["missingReviewers"] = ", ".join(
            f"{w['name']} ({w['state']})" for w in run["workers"] if w["state"] != "done"
        )
    if worker["state"] != "done" or data["locked"]:
        return data
    try:
        result = history.read_json(path / "result.json")
        data.update(report=result["report"], changed=result.get("files", []))
        if run["phase"] == "review":
            status, findings, problem = reports.inspect(result["report"])
            count = len(findings)
            data["reviewSummary"] = {
                "valid": f"{count} finding" if count == 1 else f"{count} findings",
                "invalid": f"Could not summarize the report · {problem}\nRead the full report below.",
                "missing": "No review report",
            }[status]
            if findings:
                try:
                    data["findings"] = analytics.findings(path, result["report"], findings)
                except (OSError, ValueError, RecursionError):
                    # Corrupt local annotations must not hide the review itself.
                    data["reviewSummary"] += " · decisions unavailable"
                # Both inspectors render plain text. Keep the original JSON in the job store.
                data["report"] = "\n\n".join(
                    f"{item['severity'].upper()} · {item['path']}:{item['line']}\n"
                    f"{item['risk']}\nEvidence · {item['evidence']}\nReproduce · {item['reproduction']}"
                    for item in findings
                )
        if "patch" in result:
            data.update(patch=result["patch"], sha256=result.get("sha256"))
    except (OSError, ValueError, KeyError, TypeError):
        data["issue"] = "Report unavailable"
    if worker.get("proposal") == "pending":
        try:
            data["draft"] = history.read_json(path / "proposal.json")["content"]
        except (OSError, ValueError, KeyError, TypeError):
            data["issue"] = "Skill draft unavailable"
    return data


class Session:
    """Local pipe. Model discovery and account verification may contact a provider."""

    def __init__(self):
        self.catalog = None
        self.grants = grants.Session()
        self.runs = []
        self.refresh = 0
        self.stamp = None

    def snapshot(self, selected_run=None):
        try:
            stamp = history.RUNS.stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        if stamp != self.stamp or time.monotonic() >= self.refresh:
            # Include active runs even when many shorter runs have finished since.
            self.runs = [
                r
                for i, r in enumerate(history.recent(limit=None))
                if i < 25 or not r["finished"]
            ]
            self.refresh = time.monotonic() + (1 if stamp != self.stamp else 10)
            self.stamp = stamp
        else:
            try:
                self.runs = [
                    r if r["finished"] else history.status(r["id"]) for r in self.runs
                ]
            except (FileNotFoundError, ValueError):
                self.refresh = 0
                return self.snapshot(selected_run)
        runs = self.runs
        # A long run can leave the recent window just as the user selects it.
        # Retain it only for that selection, without expanding the history cache.
        if selected_run and not any(r["id"] == selected_run for r in runs):
            try:
                runs = [*runs, history.status(selected_run)]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        rows = [worker_row(r, w) for r in runs for w in r["workers"]]
        failed = (
            any(
                w["state"] in {"failed", "interrupted"} for w in self.runs[0]["workers"]
            )
            if self.runs
            else False
        )
        return {
            "workers": sorted(rows, key=activity.display_order),
            "failed": failed,
        }

    def handle(self, request):
        action = request["action"]
        if action in ("setupOptions", "setupPrompt"):
            from . import setup_guide

            if action == "setupOptions":
                return setup_guide.options()
            return setup_guide.prompt(
                scenario=request["scenario"],
                language=request["language"],
                host=request["host"],
                project=request["project"],
                include_summary=request["includeSummary"],
            )
        if action == "coordinate":
            from . import process, studio

            operation = request["operation"]
            data = json.loads(request["payload"])
            try:
                result = studio.editor(request["project"], operation, data)
            except OSError as exc:
                raise OSError(messages.workflow(operation, data, exc)) from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(messages.workflow(operation, data, exc)) from exc
            if operation in ("library-save", "library-load") and result["draft"]:
                try:
                    process.Graph.model_validate(result["graph"])
                except ValidationError as exc:
                    result["issue"] = messages.workflow("draft", result, exc)
            return json.dumps(result, indent=2, ensure_ascii=False)
        if action == "load":
            self.catalog = config.load()
            self.grants = grants.Session()
            return self.catalog.model_dump()
        if action == "scanProjects":
            return grants.scan(request["folder"])
        if action in ("previewGrants", "applyGrants", "undoGrants"):
            if self.catalog is None:
                raise ValueError("Reload settings before using project access.")
            if action == "previewGrants":
                return self.grants.preview(self.catalog, request["selection"])
            self.catalog = self.grants.commit(
                self.catalog, request["token"], undo=action == "undoGrants"
            )
            return self.catalog.model_dump()
        if action in ("exportPreset", "previewPreset", "importPreset"):
            if self.catalog is None:
                raise ValueError("Reload settings before using presets.")
            if action == "exportPreset":
                return presets.export(self.catalog, request["key"])
            if action == "previewPreset":
                return presets.preview(self.catalog, request["text"], request["bindings"])
            self.catalog = presets.apply(self.catalog, request["text"], request["bindings"])
            return self.catalog.model_dump()
        if action == "save":
            if self.catalog is None:
                raise ValueError("Reload settings before saving.")
            self.catalog = save(self.catalog, **request["edit"])
            return self.catalog.model_dump()
        if action == "sync":
            config.sync_skills()
            return True
        if action in ("hosts", "install"):
            if action == "install":
                hosts.install(request["host"], hosts.launcher())
            return hosts.detect(hosts.launcher())
        if action == "modelOptions":
            from .models import catalog

            return catalog(self.catalog or config.load(), refresh=request.get("refresh"))
        if action == "models":
            from .models import discover, editor_choices

            kind, profile = request["kind"], request.get("profile", "default")
            codex, google = request.get("codex_login") is True, request.get("google_login") is True
            listing = discover(kind, profile=profile, codex_login=codex, google_login=google,
                               refresh=request.get("refresh") is True)
            return editor_choices(self.catalog, listing, kind, profile, codex, google, request.get("editing"))
        if action == "confirm_connection":
            from .agy_probe import probe

            saved = config.load()
            if request.get("confirmed") is not True or self.catalog != saved:
                raise ValueError("Reload the saved integration and confirm the network check.")
            return probe(saved.targets[request["integration"]], confirm=True)
        if action == "suggest":
            return clients.suggestion(request["kind"])
        if action == "recipients":
            return permissions.recipients(self.catalog or config.load(), request.get("project"))
        if action == "test_connection":
            host = request.get("host", "agy")
            if host not in hosts.BY_ID:
                raise ValueError("Choose a supported host.")
            saved = None
            if self.catalog is not None:
                saved = config.load()
                if self.catalog != saved:
                    raise ValueError("Reload settings before checking the saved login and project grants.")
            return diagnostics.test_connection(request["integration"], request.get("project"),
                                               host=host, settings=saved)
        if action == "preview":
            return preview(request["project"], request["route"], request["host"], request["phase"],
                           catalog=self.catalog)
        if action == "activity":
            return self.snapshot(request.get("selected_run"))
        if action == "analytics":
            return analytics.display()
        run, number = request["run"], request["worker"]
        if action == "setFinding":
            return analytics.set_finding(run, number, request["id"], request["decision"])
        if action == "inspect":
            return inspect(run, number)
        if action in ("stop", "stopRun"):
            jobs.cancel(run, number if action == "stop" else None)
        elif action in ("accept", "reject"):
            jobs.decide(run, number, action == "accept")
        else:
            raise ValueError("Unknown action")
        self.refresh = 0
        return True


def serve():
    session = Session()
    for line in sys.stdin:
        try:
            response = {"value": session.handle(json.loads(line))}
        except ValidationError as exc:
            error = exc.errors()[0]
            field = ".".join(map(str, error["loc"]))
            response = {"error": (field + " · " if field else "") + error["msg"][:280]}
        except (ValueError, KeyError, TypeError, OSError) as exc:
            response = {"error": str(exc)[:2000]}
        print(json.dumps(response, allow_nan=False), flush=True)
