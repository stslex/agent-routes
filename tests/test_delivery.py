"""Public managed workflow on a temporary Git repository and fake CLI."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    analytics,
    config,
    coordinator,
    evidence,
    history,
    jobs,
    ownership,
    panel,
    process,
    server,
    test_reports,
    workspace,
)
from agent_routes import coordination as co


class DeliveryTest(CoordinationFixture):
    def implementation(self, calls=7, criteria=None, *, name="tracked", configure=None):
        self.settings.targets["three"] = config.Target(
            kind="codex", name="Third", model="fixture-three"
        )
        self.policy.targets["three"] = self.policy.targets["one"]
        team = self.settings.routes["team"]
        team.members.append("three")
        team.review_policy = "always"
        config.save(self.settings)
        self.policy.graph = "plan"
        self.policy.calls = calls
        self.build = self.node.model_copy(update={"writes": [name]})
        self.review = self.node.model_copy(
            update={
                "task_id": "check",
                "requires": ["research"],
                "reviews": "research",
                "outcome": "Review public API",
            }
        )
        self.later = self.node.model_copy(
            update={
                "task_id": "later",
                "requires": ["research", "check"],
                "outcome": "Inspect final result",
            }
        )

        def step(n, phase, members):
            return process.Step(
                id=n.task_id,
                phase=phase,
                owners=["route"],
                alternatives=members,
                outcome=n.outcome,
                acceptance=n.acceptance,
                requires=n.requires,
                reviews=n.reviews,
                writes=n.writes,
            )

        graph = process.Graph(
            version=1,
            id="plan",
            nodes=[
                step(self.build, "implement", ["one"]),
                step(self.review, "review", team.members),
                step(self.later, "investigate", ["one"]).model_copy(
                    update={"optional": True}
                ),
            ],
        )
        if configure:
            configure(graph)
        process.save(self.project, graph, {})
        co.approve(self.project, self.policy)
        if criteria:
            self.define(criteria)
        self.args.update(
            node=self.build,
            tasks=[jobs.Task(goal="private task", paths=[name])],
            phase="implement",
        )
        h = self.start()
        self.assertEqual(self.work(h)["state"], "done")
        patch = (history.directory(h["id"], 1) / "changes.patch").read_bytes()
        workspace.git(self.project, "apply", "--check", "-", data=patch)
        workspace.git(self.project, "apply", "-", data=patch)
        server.routes_decide(self.project, h["id"], 1, "route", "accepted")
        self.args.update(
            node=self.review,
            tasks=[jobs.Task(goal="private task")],
            phase="review",
            members=None,
        )
        return h

    def review_attempt(self, key="review"):
        h = self.start(key=key)
        self.assertEqual(self.work(h)["state"], "done")
        return h

    def test_invalid_full_report(self):
        self.implementation()
        h = self.review_attempt()
        config.write_json(
            history.directory(h["id"], 3) / "result.json", {"report": "broken"}
        )
        run = history.status(h["id"])
        self.assertEqual(run["completed"], 3)
        self.assertFalse(run["review_incomplete"])
        with self.assertRaisesRegex(ValueError, "report"):
            server.routes_decide(self.project, h["id"], 1, "route", "accepted")
        row = server.routes_workflow(self.project)["attempts"][-1]
        self.assertEqual(row["review"]["valid"], 2)
        server.routes_decide(self.project, h["id"], 1, "route", "rejected")
        self.local("retry", handle=h["id"], generation=1)
        new = self.review_attempt("corrected")
        group = self.local("delivery")["groups"][0]
        self.assertEqual(
            (group["completed"], group["valid"], group["acceptance"]),
            (3, 3, "awaiting_host"),
        )
        server.routes_decide(self.project, new["id"], 2, "route", "accepted")
        self.assertFalse(
            server.routes_workflow(self.project)["attempts"][0]["review_due"]
        )

    def test_stale_accepted_review(self):
        self.implementation()
        h = self.review_attempt()
        server.routes_decide(self.project, h["id"], 1, "route", "accepted")
        (self.file.parent / "another").write_text("B")
        rows = server.routes_workflow(self.project)["attempts"]
        self.assertEqual(rows[1]["state"], "accepted")
        self.assertTrue(rows[0]["review_due"])
        with self.assertRaisesRegex(ValueError, "mandatory review"):
            server.routes_preview(
                **{
                    **self.args,
                    "phase": "investigate",
                    "node": self.later,
                    "members": ["one"],
                }
            )

    def local(self, operation, **data):
        return coordinator.local(self.project, operation, {"workflow": "first", **data})

    def define(self, criteria):
        return self.local(
            "define",
            requirements={"intent": "Add a safe setting", "criteria": criteria},
        )

    def verify(self, script, **kwargs):
        spec = evidence.Verification(
            workflow="first", check="unit", environment="fake", **kwargs
        )
        return evidence.execute(self.project, spec, [sys.executable, "-c", script])

    def test_revision_and_renewal(self):
        impl = self.implementation()
        criteria = [
            {
                "id": "api",
                "text": "API works",
                "tasks": ["research"],
                "checks": [{"name": "unit"}],
                "reviews": ["check"],
            }
        ]
        self.define(criteria)
        self.verify("pass")
        preview = self.preview()
        first = self.review_attempt()
        server.routes_decide(self.project, first["id"], 1, "route", "accepted")
        a = self.local("delivery")
        self.assertEqual(
            self.local("decision", proof=a["proof"], action="accept")["status"],
            "confirmed",
        )
        self.file.write_text("changed again\n")
        b = self.local("delivery")
        self.assertEqual(b["criteria"][0]["status"], "stale")
        with self.assertRaises(ValueError):
            self.local("decision", proof=a["proof"], action="accept")
        with self.assertRaisesRegex(ValueError, "reintegrate"):
            self.local("renew-review", handle=first["id"], generation=1)
        self.file.write_text("after\n")
        (self.file.parent / "followup").write_text("changed again\n")
        with self.assertRaisesRegex(ValueError, "Already accepted"):
            self.preview()
        self.local("renew-review", handle=first["id"], generation=1)
        self.assertEqual(first, self.start(preview, key="review"))
        with self.assertRaises(server.ToolError):
            self.start(preview, key="late")
        second = self.review_attempt("second")
        self.assertEqual(second["generation"], 2)
        with self.assertRaisesRegex(ValueError, "Superseded"):
            server.routes_decide(self.project, first["id"], 1, "route", "accepted")
        server.routes_decide(self.project, second["id"], 2, "route", "accepted")
        self.verify("pass")
        b = self.local("delivery")
        self.assertEqual(
            self.local("decision", proof=b["proof"], action="accept")["status"],
            "confirmed",
        )
        rows = server.routes_workflow(self.project)["attempts"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[2]["implementation"]["handle"], impl["id"])
        self.assertEqual(rows[2]["previous"]["handle"], first["id"])
        self.assertEqual(len(self.local("history")["decisions"]), 2)
        self.file.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "integration_required"):
            self.local("renew-review", handle=second["id"], generation=2)
        self.file.chmod(0o600)
        (self.file.parent / "followup").write_text("further edit")
        with self.assertRaisesRegex(ValueError, "limit"):
            self.local("renew-review", handle=second["id"], generation=2)

    def test_reject_retry_and_findings(self):
        self.implementation()
        first = self.review_attempt()
        item = {
            "severity": "critical",
            "path": "tracked",
            "line": 1,
            "risk": "loss",
            "evidence": "missing",
            "reproduction": "run",
        }
        folder = history.directory(first["id"], 1)
        config.write_json(folder / "result.json", {"report": json.dumps([item])})
        key = analytics._ids(json.dumps([item]), [item])[0]
        analytics.set_finding(first["id"], 1, key, "confirmed")
        with self.assertRaisesRegex(ValueError, "blocking_findings"):
            server.routes_decide(self.project, first["id"], 1, "route", "accepted")
        server.routes_decide(self.project, first["id"], 1, "route", "rejected")
        self.file.write_text("fixed\n")
        with self.assertRaisesRegex(ValueError, "reintegrate"):
            self.preview()
        self.file.write_text("after\n")
        (self.file.parent / "guard").write_text("fixed\n")
        self.local(
            "resolve-finding",
            handle=first["id"],
            generation=1,
            finding="1/" + key,
            reason="Added guard",
        )
        self.local("retry", handle=first["id"], generation=1)
        second = self.review_attempt("second")
        server.routes_decide(self.project, second["id"], 2, "route", "accepted")
        self.assertFalse(
            server.routes_workflow(self.project)["attempts"][0]["review_due"]
        )

    def test_manual_coverage_offline_cli_and_revisions(self):
        config.CONFIG = self.home / "agent-routes/config.json"
        history.RUNS = self.home / "agent-routes/runs"
        config.save(self.settings)
        co.approve(self.project, self.policy)
        toolchain = {"JAVA_HOME": str(self.home / "jdk"), "ANDROID_HOME": str(self.home / "sdk")}
        self.enterContext(patch.dict(os.environ, toolchain))
        env = {
            **toolchain,
            "HOME": str(self.home),
            "CODEX_HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home),
            "XDG_STATE_HOME": str(self.home),
            "PATH": os.environ["PATH"],
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        }
        cli = [sys.executable, "-m", "agent_routes", "coordinate"]

        def call(op, *args, ok=0):
            proc = subprocess.run(
                [*cli, op, "--project", self.project, "--workflow", "first", *args],
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, ok, proc.stderr)
            return json.loads(proc.stdout)

        self.assertEqual(call("delivery")["status"], "not_configured")
        criteria = [
            {
                "id": k,
                "text": k,
                "tasks": ["research"],
                "checks": [{"name": "unit", "variant": k, "test": "Thing.ok"}],
            }
            for k in ("debug", "release")
        ] + [{"id": "forgot", "text": "Original request only"}]
        call(
            "define",
            "--json",
            json.dumps({"requirements": {"intent": "Three", "criteria": criteria}}),
        )
        self.args.update(
            node=self.node.model_copy(update={"owner": "self"}),
            route="coordinator",
            members=None,
        )
        h = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, h["id"], 1, "self", state)
        root = self.file.parent
        (root / "build").mkdir()
        xml = '<testsuite tests="1"><testcase classname="Thing" name="ok"/></testsuite>'

        def run(variant, kind, content, ok=0):
            script = f"open('build/file','w').write({content!r})"
            return call(
                "verify",
                "--check",
                "unit",
                "--environment",
                "fake",
                "--variant",
                variant,
                "--" + kind,
                "build/file",
                "--",
                sys.executable,
                "-c",
                script,
                ok=ok,
            )

        run("debug", "junit", xml)
        run("release", "ctrf", ctrf("skipped"), 1)
        info = server.routes_delivery(self.project, "first")
        self.assertEqual(
            [r["status"] for r in info["criteria"]], ["pending", "failed", "uncovered"]
        )
        run("release", "ctrf", ctrf("passed"))
        info = call("delivery")
        self.assertEqual(info["passed"], 2)
        info = self.local("decision", action="accept", proof=info["proof"])
        self.assertEqual(info["status"], "blocked")
        self.assertEqual(info["criteria"][2]["status"], "uncovered")
        info = self.local(
            "decision",
            action="except",
            criterion="forgot",
            proof=info["proof"],
            reason="Deferred",
        )
        self.assertEqual(info["status"], "accepted_with_exceptions")
        self.assertEqual(info["passed"], 2)
        stale = self.verify(
            "raise SystemExit(4)", variant="release", ctrf=["build/file"]
        )
        self.assertEqual(stale["state"], "failed")
        self.assertEqual(stale["artifacts"], [])
        self.assertEqual(self.local("delivery")["criteria"][1]["status"], "failed")
        criteria[0]["text"] = "Changed"
        revised = self.define(criteria[:2])
        self.assertTrue(revised["criteria"][2]["removed"])
        self.assertEqual(revised["criteria"][0]["reason"], "criterion_changed")
        self.assertEqual(len(self.local("history")["revisions"]), 2)
        self.local("pause")
        with self.assertRaises(ValueError):
            server.routes_delivery(self.project, "first")
        self.local("revoke")
        co.approve(self.project, self.policy)
        self.assertEqual(self.local("delivery")["status"], "not_configured")

    def test_host_input_change_and_report_paths(self):
        co.approve(self.project, self.policy)
        root = self.file.parent
        (root / "build").mkdir()
        (root / "build/test").write_text(ctrf("passed"))
        self.assertEqual(
            self.verify("pass", ctrf=["build/test"])["state"], "invalid_report"
        )
        self.assertEqual(
            self.verify("import os; os.utime('build/test')", ctrf=["build/test"])[
                "state"
            ],
            "invalid_report",
        )
        self.assertEqual(
            self.verify("open('tracked','w').write('change')")["state"],
            "inputs_changed",
        )
        self.assertEqual(self.verify("raise KeyboardInterrupt")["state"], "interrupted")
        (root / "link").symlink_to(root / "build")
        for path in ("link/test", "../config.json", "/etc/passwd"):
            self.assertEqual(
                self.verify("pass", ctrf=[path])["state"], "invalid_inputs_or_command"
            )
        imported = evidence.execute(
            self.project,
            evidence.Verification(
                workflow="first", check="unit", environment="local", ctrf=["build/test"]
            ),
            [],
            imported=True,
        )
        self.assertEqual(imported["state"], "unverified")

    def test_legacy_and_layout(self):
        self.implementation()
        h = self.review_attempt()
        server.routes_decide(self.project, h["id"], 1, "route", "accepted")
        process.save(self.project, process.load(self.project), {"check": [100, 300]})
        self.assertFalse(
            server.routes_workflow(self.project)["attempts"][0]["review_due"]
        )
        journal = ownership.load(self.project)
        for key in ("implementation", "base_ref", "prepared", "artifacts"):
            journal["attempts"][-1].pop(key)
        ownership.save(self.project, journal)
        self.assertTrue(
            server.routes_workflow(self.project)["attempts"][0]["review_due"]
        )
        self.local("renew-review", handle=h["id"], generation=1)
        self.assertEqual(server.routes_preview(**self.args)["generation"], 2)

    def test_review_base_ref_drift(self):
        self.implementation()
        workspace.git(self.project, "branch", "review-base", "HEAD")
        self.args["base"] = "review-base"
        h = self.review_attempt()
        server.routes_decide(self.project, h["id"], 1, "route", "accepted")
        tree = workspace.git(self.project, "rev-parse", "HEAD^{tree}").decode().strip()
        commit = (
            workspace.git(
                self.project,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=t@example.invalid",
                "commit-tree",
                tree,
                "-p",
                "HEAD",
                "-m",
                "other",
            )
            .decode()
            .strip()
        )
        workspace.git(self.project, "update-ref", "refs/heads/review-base", commit)
        self.assertIn(
            "base_changed", self.local("delivery")["obligations"][0]["reasons"]
        )
        self.local("renew-review", handle=h["id"], generation=1)
        with self.assertRaisesRegex(ValueError, "original implementation base"):
            self.preview()

    def test_external_inputs_and_panel_contract(self):
        from pathlib import Path

        co.approve(self.project, self.policy)
        self.args.update(
            node=self.node.model_copy(update={"owner": "self"}),
            route="coordinator",
            members=None,
        )
        self.define(
            [
                {
                    "id": "api",
                    "text": "API works",
                    "tasks": ["research"],
                    "checks": [{"name": "unit"}],
                }
            ]
        )
        h = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, h["id"], 1, "self", state)
        secret = self.file.parent / "local.properties"
        secret.write_text("test-only")
        row = self.verify("pass", inputs=["local.properties"], request_id="stable")
        self.assertEqual(
            row, self.verify("pass", inputs=["local.properties"], request_id="stable")
        )
        current = self.local("delivery")
        self.assertEqual(current["passed"], 1)
        secret.write_text("another")
        self.assertEqual(
            self.local("delivery")["criteria"][0]["reason"], "external_inputs_changed"
        )
        with self.assertRaisesRegex(ValueError, "changed"):
            self.local("decision", proof=current["proof"], action="accept")
        request = {
            "action": "coordinate",
            "operation": "delivery-panel",
            "project": self.project,
            "payload": json.dumps({"workflow": "first"}),
        }
        info = json.loads(panel.Session().handle(request))
        fixture = history.read_json(Path(__file__).parent / "fixtures/delivery.json")
        self.assertEqual(info.keys(), fixture.keys())
        self.assertEqual(info["rows"][0].keys(), fixture["rows"][0].keys())
        self.assertIn("external_inputs_changed", info["rows"][0]["title"])
        request["payload"] = json.dumps(
            {
                "mode": "remove",
                "id": "api",
                "workflow": "first",
                "revision": info["revision"],
                "intent": info["intent"],
            }
        )
        removed = json.loads(panel.Session().handle(request))
        self.assertTrue(removed["rows"][0]["removed"])
        self.assertIn("removed", removed["rows"][0]["title"])
        self.assertNotIn("test-only", json.dumps(self.local("history")))
        with self.assertRaises(ValueError):
            co.access(self.project, "agy", "first")
        self.assertEqual(
            server.routes_delivery(self.project, "different")["criteria"], []
        )

    def test_specs(self):
        co.approve(self.project, self.policy)
        path = "openspec/changes/edit/specs/ui/spec.md"
        f = self.file.parent / path
        f.parent.mkdir(parents=True)
        f.write_text("""## ADDED Requirements
### Requirement: Label
#### Scenario: Screen reader
- WHEN visible
## MODIFIED Requirements
### Requirement: Size
## REMOVED Requirements
### Requirement: Color
## RENAMED Requirements
- FROM: `### Requirement: Before`
- TO: `### Requirement: After`
""")
        result = self.local("spec", path=path)
        self.assertEqual(
            [r["operation"] for r in result["proposals"]],
            ["ADDED", "MODIFIED", "REMOVED", "RENAMED"],
        )
        self.assertEqual(result["proposals"][0]["scenarios"], ["Screen reader"])
        self.assertTrue(result["issues"])
        self.assertEqual(self.local("delivery")["status"], "not_configured")


def ctrf(status):
    return json.dumps(
        {
            "results": {
                "summary": dict(
                    tests=1,
                    **{
                        k: int(k == status)
                        for k in ("passed", "failed", "skipped", "pending", "other")
                    },
                ),
                "tests": [{"name": "ok", "suite": "Thing", "status": status}],
            }
        }
    )


class ParserTest(unittest.TestCase):
    def test_reports(self):
        for state in ("passed", "failed", "skipped", "pending", "other"):
            self.assertEqual(
                test_reports.parse("ctrf", ctrf(state).encode()), {"Thing.ok": state}
            )
        for tag, state in (
            ("skipped", "skipped"),
            ("flakyFailure", "flaky"),
            ("error", "error"),
            ("failure", "failed"),
        ):
            xml = f'<testsuite><testcase name="x"><{tag}/></testcase></testsuite>'
            self.assertEqual(test_reports.parse("junit", xml.encode()), {"x": state})
        for bad in (
            b"<testsuite/>",
            b'<!DOCTYPE foo><testsuite><testcase name="x"/></testsuite>',
            b'<testsuite failures="1"><testcase name="x"/></testsuite>',
            b'<testsuite><testcase name="x"/><testcase name="x"/></testsuite>',
            b"<testsuite>" * 40 + b"</testsuite>" * 40,
            b"broken",
        ):
            with self.assertRaises(ValueError):
                test_reports.parse("junit", bad)
        with self.assertRaises(ValueError):
            test_reports.parse(
                "ctrf", ctrf("passed").replace('"passed": 1', '"passed": 0').encode()
            )
