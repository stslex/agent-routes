"""Current review obligations over immutable managed attempts and local findings."""

import hashlib
import json
from functools import cached_property
from pathlib import Path

from . import analytics, history, identity, ownership, reports, test_reports, workspace
from .permissions import PlanError, digest

INTEGRATION_ERROR = (
    "Cannot verify integration. Inspect and reintegrate the accepted patch."
)


def integrated(project, row):
    """Check the delivered patch against both the acceptance record and the live tree."""
    folder = history.directory(row["handle"], 1)
    try:
        patch = (folder / "changes.patch").read_bytes()
        sha = hashlib.sha256(patch).hexdigest()
        delivered = history.read_json(folder / "result.json")["sha256"]
        if sha != delivered or sha != row.get("patch_sha256", sha):
            raise ValueError("Patch changed after delivery.")
        if patch:
            # Git only warns when the expected executable bit is missing. Require
            # a clean check for a patch that explicitly installs a file mode.
            mode = b"\nnew mode " in patch or b"\nnew file mode " in patch
            workspace.git(
                project,
                "-c",
                "core.filemode=true",
                "apply",
                "--reverse",
                "--check",
                "--whitespace=nowarn",
                "-",
                data=patch,
                strict=mode,
            )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PlanError(INTEGRATION_ERROR) from exc
    return sha


def reference(row):
    return {"handle": row["handle"], "generation": row["generation"]}


def _team(row):
    return [{k: v for k, v in w.items() if k != "recipe"} for w in row["workers"]]


def prepared(info, workers):
    """Anchor the ephemeral prepared diff and identities before dispatch."""
    if info["phase"] != "review" or "managed" not in info:
        return
    project = info["project"]
    with ownership.locked(project):
        journal = ownership.load(project)
        row = ownership.lookup(journal, info["id"], info["managed"]["generation"])
        row["prepared"] = [digest(w["identity"]) for w in workers]
        ownership.save(project, journal)


def delivered(info, number, report):
    project = info["project"]
    with ownership.locked(project):
        journal = ownership.load(project)
        row = ownership.lookup(journal, info["id"], info["managed"]["generation"])
        row.setdefault("report_digests", {})[str(number)] = digest(report)
        ownership.save(project, journal)


def inspect(project, row):
    """Only open reports once the whole group has stopped. Never retain report text."""
    count = len(row["workers"])
    result = {
        "total": count,
        "completed": 0,
        "valid": 0,
        "artifacts": [],
        "blockers": [],
        "reasons": [],
    }
    reasons = result["reasons"]
    try:
        run = history.status(row["handle"])
        result["completed"] = run["completed"]
        if not run["finished"]:
            reasons.append("in_progress")
            return result
        if not count or run["count"] != count or run["completed"] != count:
            reasons.append("incomplete_team")
        if (
            run["project"] != project
            or run["host"] != "codex"
            or run["phase"] != "review"
            or run["id"] != row["handle"]
            or run["route"] != row["route"]
            or any(
                run["managed"].get(k) != row[k]
                for k in ("consent", "workflow", "task", "generation", "revision")
            )
        ):
            reasons.append("wrong_attempt")
            return result
        base_tree = (
            workspace.git(
                project, "rev-parse", "--verify", row["inputs"]["base"] + "^{tree}"
            )
            .decode()
            .strip()
        )
        for i, (w, expected) in enumerate(
            zip(run["workers"], row["workers"], strict=True), 1
        ):
            folder = history.directory(row["handle"], i)
            if w["state"] != "done":
                continue
            saved = history.read_json(folder / "identity.json")
            fields = {
                "project": project,
                "host": "codex",
                "route": row["route"],
                "phase": "review",
                "integration": expected["integration"],
                "model": expected["model"],
                "effort": expected["computed"],
                "review_role": expected["role"],
                "base_tree": base_tree,
                "snapshot": run["snapshot"],
                "source_sha256": row["inputs"]["source_sha256"],
                "task_digest": row["task_digest"],
            }
            if (
                identity.reason(saved)
                or (row.get("prepared") or [])[i - 1 : i] != [digest(saved)]
                or not fields.items() <= saved.items()
                or w["worker"] != i
                or any(
                    w[k] != fields[k]
                    for k in ("integration", "model", "effort", "review_role")
                )
                or w["decision"]["sent"] not in ("unknown", expected["computed"])
            ):
                reasons.append("worker_identity")
            try:
                payload = json.loads(test_reports.read(folder, "result.json"))
                raw = payload.get("report")
            except (OSError, ValueError, AttributeError, RecursionError):
                raw = None
            status, items = reports.parse(raw)
            artifact = {
                "worker": i,
                "status": status,
                "identity": digest(saved),
                "diff_sha256": saved["diff_sha256"],
            }
            result["artifacts"].append(artifact)
            if status != "valid":
                reasons.append(status + "_report")
                continue
            if row.get("report_digests", {}).get(str(i)) != digest(raw):
                reasons.append("report_changed")
            result["valid"] += 1
            artifact.update(
                sha256=hashlib.sha256(raw.encode()).hexdigest(), findings=len(items)
            )
            for item, finding in zip(
                items, analytics.findings(folder, raw, items), strict=True
            ):
                decision = finding["decision"]
                if decision == "confirmed" or (
                    decision == "unchecked" and item["severity"] in ("critical", "high")
                ):
                    result["blockers"].append(f"{i}/{finding['id']}")
        if len({a["diff_sha256"] for a in result["artifacts"]}) != 1:
            reasons.append("diff_mismatch")
        if row.get("artifacts") is not None and row["artifacts"] != result["artifacts"]:
            reasons.append("report_changed")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        reasons.append("missing_evidence")
    if result["valid"] != count:
        reasons.append("incomplete_reports")
    if result["blockers"]:
        reasons.append("blocking_findings")
    return result


class View:
    """One selection for dependencies, calls, decisions and presentation."""

    def __init__(self, project, journal, workflow, consent):
        self.project = project
        self.rows = [
            r
            for r in journal["attempts"]
            if r["workflow"] == workflow and r["consent"] == consent
        ]
        self.latest = {r["task"]: r for r in self.rows}
        self.base_inputs = {}
        self.details = {}
        self.integrations = {}

    def present(self, row):
        if row["phase"] != "implement" or row["owner"] != "route":
            return True
        key = row["handle"]
        if key not in self.integrations:
            try:
                integrated(self.project, row)
                self.integrations[key] = True
            except PlanError:
                self.integrations[key] = False
        return self.integrations[key]

    def require_integration(self, row):
        if not self.present(row):
            raise PlanError(INTEGRATION_ERROR)

    @cached_property
    def tree(self):
        return workspace.inputs(Path(self.project))

    def status(self, row):
        if row["handle"] not in self.details:
            self.details[row["handle"]] = self._status(row)
        return self.details[row["handle"]]

    def _status(self, row):
        result = (
            inspect(self.project, row) if row["owner"] == "route" else {"reasons": []}
        )
        reasons = result["reasons"]
        target = self.latest.get(row["reviews"])
        if (
            not target
            or target["state"] != "accepted"
            or row.get("implementation") != reference(target)
        ):
            reasons.append("implementation_changed")
        elif not self.present(target):
            reasons.append("integration_required")
        elif (
            target["follow_up"]
            and target.get("review_task") in (None, row["task"])
            and (
                target["route"] != row["route"]
                or target["follow_up"] != _team(row)
                or target["inputs"]["base"] != row["inputs"]["base"]
            )
        ):
            reasons.append("mandatory_team_or_base")
        if self.latest[row["task"]] is not row:
            reasons.append("superseded")
        try:
            base = row.get("base_ref", row["inputs"]["base"])
            if base not in self.base_inputs:
                self.base_inputs[base] = workspace.inputs(
                    Path(self.project), base, True, tree=self.tree
                )
            inputs = self.base_inputs[base]
            if inputs != row["inputs"]:
                reasons.append(
                    "base_changed"
                    if inputs["base"] != row["inputs"]["base"]
                    else "tree_changed"
                )
        except (ValueError, OSError):
            reasons.append("base_unavailable")
        for old in self.rows:
            if old is row:
                break
            if old["reviews"] != row["reviews"] or old["owner"] != "route":
                continue
            blockers = self.status(old).get("blockers", [])
            for key in blockers:
                fixed = old.get("resolutions", {}).get(key)
                if (
                    not fixed
                    or fixed["time"] >= row["created"]
                    or old["inputs"]["source_sha256"] == row["inputs"]["source_sha256"]
                ):
                    reasons.append("fix_needs_recheck")
                    break
        result["current"] = not reasons and row["state"] == "accepted"
        result["acceptance"] = (
            "incomplete"
            if reasons
            else "awaiting_host"
            if row["state"] == "ready"
            else row["state"]
        )
        return result

    def review(self, impl):
        task = impl.get("review_task")
        return next(
            (
                r
                for r in reversed(self.rows)
                if r["reviews"] == impl["task"] and (not task or r["task"] == task)
            ),
            None,
        )

    def due(self, impl):
        if not impl["follow_up"]:
            return False
        review = self.review(impl)
        return not review or not self.status(review)["current"]

    def dependencies(self, requires, reviewing):
        missing = [
            k
            for k in requires
            if k not in self.latest or self.latest[k]["state"] != "accepted"
        ]
        if missing:
            raise PlanError("Awaiting acceptance of " + ", ".join(sorted(missing)))
        deps = {k: self.latest[k] for k in requires}
        for key, row in deps.items():
            self.require_integration(row)
            if (row["reviews"] and not self.status(row)["current"]) or (
                key != reviewing and self.due(row)
            ):
                raise PlanError("Awaiting mandatory review of " + key)
        return deps

    def reserve(self, reviewing=None):
        total = 0
        for row in self.latest.values():
            if not row["follow_up"] or row["task"] == reviewing:
                continue
            review = self.review(row)
            if row["state"] in (
                "reserved",
                "queued",
                "running",
                "ready",
                "unknown",
            ) or (
                row["state"] == "accepted"
                and self.due(row)
                and (
                    not review
                    or review["state"]
                    not in ("reserved", "queued", "running", "ready", "unknown")
                )
            ):
                total += len(row["follow_up"])
        return total
