"""Desktop operations shared by the Qt and Swift front ends."""

import json
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from . import activity, clients, config, history, hosts, jobs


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
        "duration": max(0, int(end - run["created"])),
        **run_progress(run),
    }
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
    if operation == "edit" and group in ("routes", "targets"):
        checked = config.edit_entry(settings, group, original, key, data)
    else:
        values = settings.model_dump()
        update_entry(values, group, key, operation, data)
        checked = config.Settings.model_validate(values)
    config.save_catalog(checked, settings)
    return checked


def update_entry(values, group, key, operation, data):
    if group == "preferences":
        for field in ("tray", "name", "timeout_minutes"):
            values[field] = data[field]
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
    elif group == "projects":
        if not (Path(key) / ".git").exists() or str(Path(key).resolve()) != key:
            raise ValueError("Choose the root of a Git repository.")
        entries[key] = data["allow"]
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
    steps, total = activity.event_window(run_id, number)
    data = {"steps": steps, "total": total, "root": run["project"], **run_progress(run)}
    data["tokenSummary"] = token_summary(worker.get("tokens"))
    if worker["state"] != "done" or data["locked"]:
        return data
    try:
        result = history.read_json(path / "result.json")
        data.update(report=result["report"], changed=result.get("files", []))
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
    """One local pipe per window. No network listener and no provider calls."""

    def __init__(self):
        self.catalog = None
        self.runs = []
        self.refresh = 0
        self.stamp = None

    def snapshot(self):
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
                return self.snapshot()
        rows = [worker_row(r, w) for r in self.runs for w in r["workers"]]
        failed = (
            any(
                w["state"] in {"failed", "interrupted"} for w in self.runs[0]["workers"]
            )
            if self.runs
            else False
        )
        return {
            "workers": sorted(rows, key=lambda row: not row["live"]),
            "failed": failed,
        }

    def handle(self, request):
        action = request["action"]
        if action == "load":
            self.catalog = config.load()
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
        if action == "suggest":
            return clients.suggestion(request["kind"])
        if action == "activity":
            return self.snapshot()
        run, number = request["run"], request["worker"]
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
            response = {"error": str(exc)[:280]}
        print(json.dumps(response, allow_nan=False), flush=True)
