"""Offline v1 boundary tests. Only the sandbox process is replaced."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    config,
    history,
    jobs,
    ownership,
    permissions,
    server,
    workspace,
)
from agent_routes import coordination as co


class CoordinationFixture(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        project = self.home / "repo"
        project.mkdir()
        self.project = str(project)
        self.file = project / "tracked"
        self.file.write_text("before\n")
        workspace.git(project, "init", "--template=")
        workspace.git(project, "add", "tracked")
        workspace.git(
            project, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", "commit", "-m", "base"
        )
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json"))
        self.enterContext(patch.object(history, "RUNS", self.home / "runs"))
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        config.write_json(self.home / "auth.json", {"OPENAI_API_KEY": "secret-fixture"})
        self.enterContext(
            patch.object(
                permissions.discovery,
                "which",
                side_effect=lambda n: sys.executable if n == "codex" else __import__("shutil").which(n),
            )
        )
        self.launch = self.enterContext(patch.object(jobs, "launch_cli"))
        self.enterContext(patch.object(jobs.sandbox, "launch", self.fake))
        self.started = []
        self.settings = config.Settings(
            projects={self.project: False},
            access={self.project: ["codex"]},
            tray=False,
            targets={k: config.Target(kind="codex", name=k, model="fixture-" + k) for k in ("one", "two")},
            routes={
                k: config.Route(name=k, members=["one", "two"], review_policy="manual")
                for k in ("team", "second")
            },
        )
        config.save(self.settings)
        self.policy = co.Policy(
            version=1,
            host="codex",
            mode="auto",
            native="hybrid",
            routes=["team", "second"],
            targets={
                k: co.Binding(group="common", phases=["implement", "investigate", "review"])
                for k in ("one", "two")
            },
            groups={"common": 1},
        )
        self.node = co.Node(
            workflow_id="first",
            task_id="research",
            owner="route",
            reason="specialist",
            outcome="Explain build failure",
            acceptance="Include evidence",
        )
        self.args = {
            "project": self.project,
            "route": "team",
            "phase": "investigate",
            "members": ["one"],
            "node": self.node,
            "tasks": [jobs.Task(goal="private task")],
        }

    @asynccontextmanager
    async def fake(self, job, target, level, editable, emit, **kwargs):
        self.started.append(target.model)
        script = """
import json,sys
prompt = sys.stdin.read()
assert 'private task' in prompt
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text='[]' if 'JSON array only' in prompt else 'Evidence'))))
print(json.dumps(dict(type='turn.completed')))
"""
        if editable:
            (job / "workspace/tracked").write_text("after\n")
        p = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        try:
            yield p
        finally:
            await p.wait()

    def preview(self):
        return server.routes_preview(**self.args)["preview_id"]

    def start(self, preview=None, key="key"):
        return server.routes_start(**self.args, request_id=key, preview_id=preview or self.preview())

    def work(self, handle):
        asyncio.run(jobs.work(handle["id"]))
        return history.status(handle["id"])["workers"][0]


class CoordinationTest(CoordinationFixture):
    def test_scoped_route_preview_and_real_dispatch(self):
        route = self.settings.routes["team"]
        route.member_models = {"one": "route-model"}
        config.save(self.settings)
        ordinary = {k: v for k, v in self.args.items() if k != "node"}
        plan = server.routes_preview(**ordinary)
        self.assertEqual(plan["workers"][0]["model"], "route-model")
        other = server.routes_preview(**{**ordinary, "route": "second"})
        self.assertEqual(other["workers"][0]["model"], "fixture-one")
        self.assertNotEqual(other["workers"][0]["recipient_id"], plan["workers"][0]["recipient_id"])
        self.assertEqual(config.load().targets["one"].model, "fixture-one")
        renamed = config.edit_entry(
            self.settings, "targets", "one", "new", self.settings.targets["one"].model_dump()
        )
        self.assertEqual(renamed.routes["team"].member_models, {"new": "route-model"})
        stale = route.model_dump(exclude={"member_models"})
        with self.assertRaisesRegex(ValueError, "Update the panel"):
            config.edit_entry(self.settings, "routes", "team", "team", stale)
        with self.assertRaises(ValueError):
            config.Route.model_validate({**stale, "member_models": {"third": "other"}})
        route.member_models = {"one": "another-model"}
        config.save(self.settings)
        with self.assertRaisesRegex(Exception, "Plan changed"):
            server.routes_start(**ordinary, preview_id=plan["preview_id"])
        plan = server.routes_preview(**ordinary)
        handle = server.routes_start(**ordinary, preview_id=plan["preview_id"])
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["another-model"])

    def test_scoped_grant_and_bulk_summary(self):
        from agent_routes import grants

        self.settings.routes["team"].member_models["one"] = "fixture-two"
        items = permissions.recipients(self.settings, self.project)
        exact = "one@fixture-two"
        self.assertNotEqual(items[exact]["fingerprint"], items["one"]["fingerprint"])
        self.settings.policies[self.project] = policy = config.ProjectPolicy(
            hosts=["codex"], workers={"one": items["one"]["fingerprint"]}
        )
        config.save(self.settings)
        ordinary = {k: v for k, v in self.args.items() if k != "node"}
        self.assertFalse(server.routes_preview(**ordinary)["allowed"])
        with self.assertRaisesRegex(ValueError, "one@fixture-two"):
            co.approve(self.project, self.policy)
        policy.workers[exact] = items[exact]["fingerprint"]
        config.save(self.settings)
        self.assertTrue(server.routes_preview(**ordinary)["allowed"])
        pick = grants.Selection(
            mode="grant", roots=[self.project], workers=[], hosts=["zcode"], include_restricted=True
        )
        preview = grants._plan(self.settings, pick)
        self.assertIn(exact, preview.summary)
        self.assertNotIn(exact + " (removed)", preview.summary)
        revoked = grants._plan(
            self.settings, pick.model_copy(update={"mode": "revoke", "workers": ["one"]})
        )
        self.assertEqual(revoked.after.policies[self.project].workers, {})
        self.settings.policies.clear()
        converted = grants._plan(self.settings, pick)
        self.assertIn(exact, converted.after.policies[self.project].workers)

    def test_scoped_effort_uses_cached_levels(self):
        from agent_routes import models

        route = self.settings.routes["team"]
        route.member_models = {"one": "fast"}
        config.save(self.settings)
        rows = [models._choice("fast", "listing", levels=["low"])]
        with patch.object(models, "_codex", return_value=rows) as probe:
            models.discover("codex", refresh=True)
            self.assertEqual(models.catalog(self.settings)["one"]["choices"][1]["id"], "fast")
            ordinary = {k: v for k, v in self.args.items() if k != "node"}
            blocked = server.routes_preview(**ordinary)
            self.assertFalse(blocked["allowed"])
            self.assertIn("supports low", str(blocked["blockers"]))
            route.member_effort = {"one": {"investigate": "low"}}
            config.save(self.settings)
            self.assertTrue(server.routes_preview(**ordinary)["allowed"])
            probe.assert_awaited_once()

    def test_approved_node_takes_precedence_over_project_route_and_default(self):
        from agent_routes import process

        self.settings.routes["team"].member_models = {"one": "route-model"}
        config.save(self.settings)
        self.policy.targets["one"].model = "project-model"
        co.approve(self.project, self.policy)
        plan = server.routes_preview(**self.args)
        self.assertEqual(plan["workers"][0]["model"], "project-model")
        step = process.Step(
            id=self.node.task_id,
            phase="investigate",
            owners=["route"],
            alternatives=["one"],
            outcome=self.node.outcome,
            acceptance=self.node.acceptance,
            models={"one": "step-model"},
        )
        graph = process.Graph(version=1, id="plan", nodes=[step])
        self.assertNotIn("step-model", json.dumps(graph.portable()))
        with self.assertRaisesRegex(ValueError, "approve"):
            server.routes_check_plan(self.project, graph, {step.id: "one"}, [])
        with self.assertRaises(ValueError):
            co.Node.model_validate({**self.node.model_dump(), "model": "injected"})
        process.save(self.project, graph, {})
        self.policy.graph = graph.id
        co.approve(self.project, self.policy)
        cap = server.routes_capabilities(self.project, "investigate")["destinations"]
        self.assertEqual({(d["task"], d["model"]) for d in cap}, {(step.id, "step-model")})
        dry = server.routes_check_plan(self.project, graph, {step.id: "one"}, [])
        self.assertEqual(dry["nodes"][0]["models"], {"one": "step-model"})
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["step-model"])
        graph.nodes[0].models["one"] = "another"
        process.save(self.project, graph, {})
        with self.assertRaisesRegex(ValueError, "consent"):
            self.preview()

    def test_host_paths_preview_binds_scope_and_preserves_parallel_boundaries(self):
        from agent_routes import process

        self.policy.graph = "plan"
        build = process.Step(
            id=self.node.task_id, phase="implement", owners=["route"], alternatives=["one"],
            outcome=self.node.outcome, acceptance=self.node.acceptance, host_paths=True,
        )
        tests = build.model_copy(update={"id": "tests", "outcome": "Verify error messages"})
        docs = build.model_copy(update={"id": "docs", "outcome": "Update guide", "host_paths": False,
                                        "writes": ["docs"]})
        graph = process.Graph(version=1, id="plan", nodes=[build, tests, docs])
        process.save(self.project, graph, {})
        co.approve(self.project, self.policy)
        self.assertTrue(graph.dry()["nodes"][0]["host_paths"])
        self.assertNotIn("host_paths", graph.dry()["nodes"][2])
        self.assertTrue(co.capabilities(self.project, "codex", "implement")["destinations"][0]["host_paths"])

        def assign(step, paths):
            self.args.update(
                phase="implement", tasks=[jobs.Task(goal="private task", paths=paths)],
                node=self.node.model_copy(update={"task_id": step.id, "outcome": step.outcome, "writes": paths}),
            )

        for paths, error in [
            ([], "before preview"), (["*"], "wildcards"), (["../other"], "relative|private"),
            (["."], "relative|private"), (["docs/intro"], "Parallel writes overlap"),
        ]:
            assign(build, paths)
            with self.assertRaisesRegex(ValueError, error):
                self.preview()
        assign(docs, ["other"])
        with self.assertRaisesRegex(server.ManagedRefusal, "differs"):
            self.preview()
        assign(build, ["tracked"])
        plan = server.routes_preview(**self.args)
        self.assertEqual(plan["writes"], ["tracked"])
        self.args["tasks"][0].paths = ["other"]
        with self.assertRaisesRegex(server.ManagedRefusal, "Match writes"):
            self.preview()
        assign(build, ["other"])
        with self.assertRaisesRegex(server.ToolError, "Plan changed"):
            self.start(plan["preview_id"])
        self.launch.assert_not_called()
        assign(build, ["tracked"])
        handle = self.start(plan["preview_id"])
        assign(tests, ["tracked"])
        with self.assertRaisesRegex(server.ManagedRefusal, "overlapping writes"):
            self.preview()
        assign(tests, ["tests"])
        self.assertTrue(self.preview())
        self.assertEqual(self.work(handle)["state"], "done")
        self.file.write_text("after\n")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        assign(tests, ["TRACKED"])
        with self.assertRaisesRegex(server.ManagedRefusal, "Parallel writes overlap"):
            self.preview()
        assign(tests, ["tests"])
        self.assertTrue(self.preview())

    def test_manual_review_uses_only_the_approved_reviewers(self):
        from types import SimpleNamespace

        from agent_routes import process, replacement

        self.policy.routes = ["team"]
        self.policy.targets["one"].phases = ["implement"]
        self.policy.targets["two"].phases = ["review"]
        self.policy.graph = "plan"
        build = process.Step(
            id="research", phase="implement", owners=["route"], alternatives=["one"],
            outcome=self.node.outcome, acceptance=self.node.acceptance, writes=["tracked"],
        )
        check = process.Step(
            id="check", phase="review", owners=["route"], alternatives=["two"],
            outcome="Check the change", acceptance=self.node.acceptance,
            requires=["research"], reviews="research",
        )
        graph = process.Graph(version=1, id="plan", nodes=[build, check])
        route = self.settings.routes["team"]
        route.review_policy = "always"
        self.assertFalse(check.reviewers(route))
        with self.assertRaisesRegex(ValueError, "full team"):
            graph.check(self.settings, self.policy)
        route.review_policy = "manual"
        process.save(self.project, graph, {})
        co.approve(self.project, self.policy)
        dry = co.dry_run(self.project, "codex", graph, {"check": "two"}, ["research"])
        self.assertEqual(dry["nodes"][1]["members"], ["two"])
        # A manual replacement before the first review needs one remaining call.
        _, costs = replacement._reviews(
            graph, SimpleNamespace(latest={}), {"task": build.id, "follow_up": []},
            self.policy, self.settings, {"revisions": []},
        )
        self.assertEqual(costs, {"check": 1})
        self.args.update(node=self.node.model_copy(update={"writes": ["tracked"]}),
                         tasks=[jobs.Task(goal="private task", paths=["tracked"])], phase="implement")
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.file.write_text("after\n")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        node = self.node.model_copy(update={
            "task_id": check.id, "requires": check.requires, "reviews": check.reviews, "outcome": check.outcome,
        })
        self.args.update(node=node, phase="review", members=["two"], tasks=[jobs.Task(goal="private task")])
        with self.assertRaisesRegex(server.ManagedRefusal, "Omit members"):
            self.preview()
        self.args["members"] = None
        plan = server.routes_preview(**self.args)
        self.assertEqual([w["integration"] for w in plan["workers"]], ["two"])
        handle = self.start(key="check")
        self.assertEqual(self.work(handle)["state"], "done")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        self.assertEqual(self.started, ["fixture-one", "fixture-two"])

    def test_profile_skills_are_local_per_integration_and_part_of_consent(self):
        from agent_routes import discovery

        member = self.policy.targets["one"]
        self.assertNotIn("profile_skills", member.model_dump())
        self.assertNotIn("keyring_account", member.model_dump())
        member.profile_skills = True
        with self.assertRaisesRegex(ValueError, "Hermes profile"):
            co.approve(self.project, self.policy)
        target = config.Target(kind="hermes", name="Example", profile="example", model="model-a")
        self.settings.targets["one"] = target
        config.save(self.settings)
        profile = discovery.hermes_profile(self.home, target.profile)
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("""
model: {provider: custom:test, default: model-a}
providers:
  test: {base_url: "https://example.invalid/v1", key_env: TEST_KEY}
""")
        (profile / ".env").write_text("TEST_KEY=fixture-only\n")
        skills = profile / "skills"
        skills.symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            co.approve(self.project, self.policy)
        skills.unlink()
        skills.mkdir()
        (skills / "SKILL.md").write_text("private skill contents")
        with patch.object(discovery, "which", side_effect=lambda n: sys.executable if n == "hermes" else shutil.which(n)):
            co.approve(self.project, self.policy)
            plan = server.routes_preview(**self.args)
            self.assertTrue(plan["workers"][0]["profile_skills"])
            self.assertNotIn("private skill contents", str(plan))
            rows = server.routes_capabilities(self.project, "investigate")["destinations"]
            self.assertTrue(all(r.get("profile_skills", False) == (r["integration"] == "one") for r in rows))
            with (
                patch.object(sys, "platform", "darwin"),
                patch.dict(os.environ, AGENT_ROUTES_NO_PROFILE_SKILLS="1"),
                self.assertRaisesRegex(ValueError, "skills enabled"),
            ):
                co.seal(self.settings, self.project, self.policy)
            member.profile_skills = False
            co.approve(self.project, self.policy)
            self.assertNotEqual(plan["preview_id"], self.preview())
            self.assertNotIn("profile_skills", server.routes_preview(**self.args)["workers"][0])
        self.launch.assert_not_called()

    def test_system_sign_in_requires_explicit_pinning_on_both_platforms(self):
        from agent_routes import coordinator, linux_sandbox, mac_sandbox

        for platform, backend in (("linux", linux_sandbox), ("darwin", mac_sandbox)):
            with (
                self.subTest(platform=platform), patch.object(sys, "platform", platform),
                patch.object(mac_sandbox, "google_paths", return_value=()),
                patch.object(mac_sandbox, "preflight"),
                patch.object(permissions.discovery, "which", side_effect=lambda n: sys.executable if n == "agy" else shutil.which(n)),
                patch.object(backend, "verify_account", return_value="b" * 64) as status,
            ):
                target = config.Target(name="Worker", kind="agy", model="model-a", google_login=platform == "darwin")
                self.settings.targets["one"] = target
                grants = permissions.recipients(self.settings, self.project)
                self.settings.policies[self.project] = config.ProjectPolicy(
                    hosts=["codex"], workers={k: grants[k]["fingerprint"] for k in ("one", "two")}
                )
                config.save(self.settings)
                member = self.policy.targets["one"]
                member.keyring_account = None
                with self.assertRaisesRegex(ValueError, "Verify the Antigravity account"):
                    co.approve(self.project, self.policy)
                coordinator.local(self.project, "catalog", {})
                status.assert_not_called()
                result = coordinator.local(self.project, "verify-account", {"integration": "one"})
                self.assertEqual(result, {"integration": "one", "keyring_account": "b" * 64})
                self.assertIsNone(member.keyring_account)
                member.keyring_account = result["keyring_account"]
                co.approve(self.project, self.policy)
                plan = server.routes_preview(**self.args)
                self.assertEqual(plan["workers"][0]["account_check"], "before_launch")
                self.assertNotIn("b" * 64, str(plan) + str(server.routes_capabilities(self.project, "investigate")))
                _, _, _, recipients, _, _ = co.evaluate(
                    self.project, "codex", self.node, "team", "investigate",
                    self.args["tasks"], "HEAD", False, ["one"], prepare=True,
                )
                self.assertEqual(recipients["one"].credentials, "b" * 64)
                status.assert_awaited_once()
                if platform == "darwin":
                    ordinary = {k: v for k, v in self.args.items() if k != "node"}
                    self.assertFalse(server.routes_preview(**ordinary)["allowed"])
                    target.google_login = False
                    config.save(self.settings)
                    with self.assertRaisesRegex(ValueError, "requires Antigravity system sign-in"):
                        coordinator.local(self.project, "verify-account", {"integration": "one"})
                    with self.assertRaisesRegex(ValueError, "requires Antigravity system sign-in"):
                        co.approve(self.project, self.policy)
                    member.keyring_account = None
                    with (
                        patch.dict(os.environ, GEMINI_API_KEY="fixture"),
                        self.assertRaisesRegex(ValueError, "Recipient changed"),
                    ):
                        co.approve(self.project, self.policy)
                self.launch.assert_not_called()

    def test_review_uses_its_own_models_in_dependency_order(self):
        from agent_routes import process

        self.settings.routes["team"].review_policy = "always"
        config.save(self.settings)
        self.policy.graph = "plan"
        self.policy.calls = 9
        implementation = process.Step(
            id="research",
            phase="implement",
            owners=["route"],
            alternatives=["one"],
            models={"one": "build-model"},
            outcome=self.node.outcome,
            acceptance=self.node.acceptance,
            writes=["tracked"],
        )
        check = process.Step(
            id="check",
            phase="review",
            owners=["route"],
            alternatives=["one", "two"],
            models={"one": "check-model"},
            outcome="Check public API",
            acceptance=self.node.acceptance,
            requires=["research"],
            reviews="research",
        )
        extra = check.model_copy(
            update={
                "id": "extra",
                "outcome": "Verify edge cases",
                "requires": ["research", "check"],
                "models": {"one": "extra-model"},
            }
        )
        graph = process.Graph(version=1, id="plan", nodes=[implementation, extra, check])
        process.save(self.project, graph, {})
        co.approve(self.project, self.policy)
        self.args.update(
            node=self.node.model_copy(update={"writes": ["tracked"]}),
            tasks=[jobs.Task(goal="private task", paths=["tracked"])],
            phase="implement",
        )
        plan = server.routes_preview(**self.args)
        self.assertEqual(plan["review_task"], "check")
        self.assertEqual(plan["follow_up"][0]["model"], "check-model")
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.file.write_text("after\n")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        for review in (check, extra):
            node = self.node.model_copy(
                update={
                    "task_id": review.id,
                    "requires": review.requires,
                    "reviews": "research",
                    "outcome": review.outcome,
                }
            )
            self.args.update(
                node=node, phase="review", members=None, tasks=[jobs.Task(goal="private task")]
            )
            handle = self.start(key=review.id)
            self.assertEqual(self.work(handle)["state"], "done")
            server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        self.assertEqual(
            self.started, ["build-model", "check-model", "fixture-two", "extra-model", "fixture-two"]
        )
        self.file.write_text("changed again\n")
        with self.assertRaisesRegex(ValueError, "reintegrate"):
            co.review_action(self.project, "first", handle["id"], handle["generation"])
        self.file.write_text("after\n")
        (self.file.parent / "followup").write_text("changed again\n")
        rows = server.routes_workflow(self.project)["attempts"]
        for review, row in zip((check, extra), rows[1:], strict=True):
            co.review_action(self.project, "first", row["handle"], row["generation"])
            self.args["node"] = self.args["node"].model_copy(
                update={"task_id": review.id, "requires": review.requires, "outcome": review.outcome}
            )
            next_run = self.start(key="second-" + review.id)
            self.assertEqual(next_run["generation"], 2)
            self.assertEqual(self.work(next_run)["state"], "done")
            server.routes_decide(self.project, next_run["id"], 2, "route", "accepted")
        self.assertNotIn("required_steps", server.routes_delivery(self.project, "first")["reasons"])

    def test_fake_cli_and_replay(self):
        co.approve(self.project, self.policy)
        preview = self.preview()
        self.assertFalse(history.RUNS.exists())
        handle = self.start(preview)
        state = self.work(handle)
        self.assertEqual(state["state"], "done", state)
        self.assertEqual(self.started, ["fixture-one"])
        self.assertEqual(server.routes_result(handle["id"], 1)["report"], "Evidence")
        self.assertEqual(self.start(preview), handle)
        self.launch.assert_called_once()
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        self.assertEqual(server.routes_workflow(self.project)["attempts"][0]["state"], "accepted")
        self.assertNotIn("private task", json.dumps(ownership.load(self.project)))
        self.args["members"] = ["two"]
        with self.assertRaisesRegex(Exception, "different payload"):
            self.start(preview)
        self.settings.access.clear()
        config.save(self.settings)
        with self.assertRaises(ValueError):
            server.routes_result(handle["id"], 1)

    def test_off_and_drift(self):
        with self.assertRaises(ValueError):
            self.preview()
        co.approve(self.project, self.policy)
        with patch.object(server, "host", "agy"), self.assertRaises(ValueError):
            self.preview()
        preview = self.preview()
        self.file.write_text("edited\n")
        with self.assertRaisesRegex(Exception, "Plan changed"):
            self.start(preview)
        handle = self.start()
        self.file.unlink()
        self.file.symlink_to(self.home / "auth.json")
        self.assertEqual(self.work(handle)["state"], "failed")
        self.assertFalse(self.started)

    def test_native_fence_and_dependencies(self):
        co.approve(self.project, self.policy)
        ordinary = self.args.copy()
        ordinary.pop("node")
        self.args.update(
            node=self.node.model_copy(update={"owner": "native"}), route="coordinator", members=None
        )
        handle = self.start()
        self.args.update(ordinary, node=self.node)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.preview()
        with self.assertRaisesRegex(Exception, "Managed work"):
            server.routes_start(**ordinary, preview_id=server.routes_preview(**ordinary)["preview_id"])
        self.args.update(
            node=self.node.model_copy(
                update={"task_id": "next", "outcome": "Compile checks", "requires": ["research"]}
            )
        )
        with self.assertRaisesRegex(ValueError, "Awaiting"):
            self.preview()
        with self.assertRaises(ValueError):
            server.routes_decide(self.project, handle["id"], 2, "native", "ready")
        server.routes_decide(self.project, handle["id"], 1, "native", "ready")
        server.routes_decide(self.project, handle["id"], 1, "native", "accepted")
        self.preview()
        self.launch.assert_not_called()

    def test_parallel_processes_one_worker(self):
        import subprocess

        co.approve(self.project, self.policy)
        script = """
import sys,json,os
from pathlib import Path
from unittest.mock import patch
from agent_routes import config,coordination,server,jobs,history
root=Path(sys.argv[1])
config.CONFIG=root/'config.json'
history.RUNS=root/'runs'
os.environ['CODEX_HOME']=str(root)
args=json.loads(sys.argv[2])
args['tasks']=[jobs.Task.model_validate(t) for t in args['tasks']]
args['node']=coordination.Node.model_validate(args['node'])
def launch(_,run):
    with (root/'launches').open('a') as f: print(run,file=f)
with patch.object(jobs,'launch_cli',launch), patch("agent_routes.discovery.which", side_effect=lambda n: sys.executable if n=="codex" else __import__("shutil").which(n)):
    try:
        server.routes_start(**args)
    except Exception as exc:
        if 'Duplicate' not in str(exc): raise
"""
        processes = []
        for route, key in (("team", "one"), ("second", "two")):
            self.args.update(route=route, members=[key])
            args = json.dumps(
                dict(self.args, request_id=route, preview_id=self.preview()),
                default=lambda t: t.model_dump(),
            )
            processes.append(subprocess.Popen([sys.executable, "-c", script, str(self.home), args]))
        for p in processes:
            self.assertEqual(p.wait(timeout=20), 0)
        runs = (self.home / "launches").read_text().splitlines()
        self.assertEqual(len(runs), 1)
        self.assertEqual(self.work({"id": runs[0]})["state"], "done")
        self.assertEqual(len(self.started), 1)

    def test_full_review_reserved_and_patch_acceptance(self):
        route = self.settings.routes["team"]
        route.review_policy = "always"
        route.review_mode = "specialized"
        route.review_roles["two"] = "testing"
        config.save(self.settings)
        self.args.update(
            node=self.node.model_copy(update={"writes": ["tracked"]}),
            tasks=[jobs.Task(goal="private task", paths=["tracked"])],
            phase="implement",
        )
        co.approve(self.project, self.policy.model_copy(update={"calls": 2}))
        with self.assertRaisesRegex(ValueError, "limit"):
            self.preview()
        co.approve(self.project, self.policy)
        p = server.routes_preview(**self.args)
        self.assertEqual([w["role"] for w in p["follow_up"]], [None, "testing"])
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        with self.assertRaises(ValueError):
            server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        self.file.write_text("after\n")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        dependent = self.node.model_copy(
            update={"task_id": "later", "outcome": "Examine next module", "requires": ["research"]}
        )
        later = {**self.args, "node": dependent, "phase": "investigate", "tasks": [jobs.Task(goal="next")]}
        with self.assertRaisesRegex(ValueError, "mandatory review"):
            server.routes_preview(**later)
        self.args.update(
            node=self.node.model_copy(
                update={
                    "task_id": "check",
                    "requires": ["research"],
                    "reviews": "research",
                    "outcome": "Independent check",
                }
            ),
            members=None,
            phase="review",
            tasks=[jobs.Task(goal="private task")],
        )
        review = self.start(key="review")
        self.assertEqual(self.work(review)["state"], "done")
        self.assertEqual(self.started, ["fixture-one", "fixture-one", "fixture-two"])
        from agent_routes import analytics, panel

        self.assertIn("provider confirmed unknown", panel.inspect(review["id"], 1)["attemptSummary"])
        self.assertTrue(server.routes_workflow(self.project)["attempts"][0]["review_due"])
        server.routes_decide(self.project, review["id"], 1, "route", "accepted", useful=True)
        self.assertFalse(server.routes_workflow(self.project)["attempts"][0]["review_due"])
        self.assertTrue(server.routes_preview(**later)["allowed"])
        self.assertEqual(analytics.snapshot()["accepted_results"][0]["useful_reviews"], 1)
        workspace.git(self.project, "add", "tracked")
        workspace.git(
            self.project,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-m",
            "integrated",
        )
        self.args["node"].task_id = "other-check"
        with self.assertRaisesRegex(ValueError, "original implementation base"):
            self.preview()

    def test_required_review_cannot_wait_on_a_blocked_dependent(self):
        from agent_routes import process

        self.settings.routes["team"].review_policy = "always"
        self.policy.graph = "plan"
        build = process.Step(
            id="build",
            phase="implement",
            owners=["route"],
            alternatives=["one"],
            writes=["tracked"],
            outcome="Build feature",
            acceptance="Pass tests",
        )
        join = process.Step(
            id="join",
            phase="investigate",
            owners=["self"],
            requires=["build"],
            outcome="Run checks",
            acceptance="Verify checks",
        )
        review = process.Step(
            id="review",
            phase="review",
            owners=["route"],
            alternatives=["one", "two"],
            reviews="build",
            requires=["build", "join"],
            outcome="Review patch",
            acceptance="Check invariants",
        )
        graph = process.Graph(version=1, id="plan", nodes=[build, join, review])
        with self.assertRaisesRegex(ValueError, "must depend on the mandatory review"):
            graph.check(self.settings, self.policy)
        review.requires.remove("join")
        join.requires.append("review")
        graph.check(self.settings, self.policy)
        rows = graph.dry(["build"])["nodes"]
        self.assertEqual(rows[1]["missing"], ["review"])
        self.assertEqual(rows[2]["state"], "ready")

    def test_studio_changes_need_a_fresh_inspection_and_new_consent(self):
        from agent_routes import studio

        data = {"policy": self.policy.model_dump()}
        review = studio.editor(self.project, "review-policy", data)
        self.assertEqual(review["project"], self.project)
        self.assertEqual(review["proposed"], data["policy"])
        self.assertIsNone(review["current"])
        self.assertEqual(review["scope"], co.SCOPE)
        self.assertTrue(review["recipients"])
        self.assertFalse(co.path(self.project).exists())
        data["stamp"] = review["stamp"]
        data["policy"]["parallel"] += 1
        with self.assertRaisesRegex(ValueError, "Review"):
            studio.editor(self.project, "confirm-policy", data)
        data["policy"]["parallel"] -= 1
        studio.editor(self.project, "confirm-policy", data)
        self.args.update(
            node=self.node.model_copy(update={"owner": "self"}), route="coordinator", members=None
        )
        handle = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, handle["id"], 1, "self", state)
        co.approve(self.project, self.policy)
        self.assertEqual(studio.editor(self.project, "overview", {})["runs"][0]["state"], "accepted")
        self.args["node"] = self.node.model_copy(
            update={
                "task_id": "next",
                "requires": ["research"],
                "outcome": "Confirm evidence",
            }
        )
        self.args.update(route="team", members=["one"])
        self.preview()
        co.approve(self.project, self.policy.model_copy(update={"parallel": 1}))
        with self.assertRaisesRegex(ValueError, "Awaiting"):
            self.preview()

    def test_visual_transfer_requires_explicit_local_bindings_and_private_fields(self):
        from agent_routes import process, studio

        text = json.dumps(process.demo().portable())
        info = studio.editor(self.project, "transfer", {"text": text})
        self.assertEqual(info["slots"], ["Slot 1", "Slot 2"])
        with self.assertRaises(ValueError):
            studio.editor(self.project, "transfer", {"text": text, "bindings": ["one"]})
        draft = studio.editor(self.project, "transfer", {"text": text, "bindings": ["one", "two"]})
        self.assertEqual(draft["graph"]["nodes"][2]["alternatives"], ["two"])
        self.assertFalse(draft["graph"]["nodes"][2]["writes"])
        with self.assertRaises(ValueError):
            process.Graph.model_validate(draft["graph"])
        self.assertFalse(co.path(self.project).exists())
        self.launch.assert_not_called()

    def test_graph_dry_run_and_layout(self):
        from agent_routes import coordinator, panel, process

        fixture = json.loads((Path(__file__).parent / "fixtures/workflow.json").read_text())
        self.assertEqual(coordinator.local(self.project, "demo", {}), fixture)
        with patch.object(jobs.workspace, "snapshot", side_effect=AssertionError):
            checked = coordinator.local(self.project, "check", fixture)
        self.assertEqual(checked["nodes"][1]["state"], "waiting")
        self.launch.assert_not_called()
        self.assertFalse(ownership.folder(self.project).exists())
        self.assertFalse(co.path(self.project).exists())
        saved = coordinator.local(self.project, "save", fixture)
        with self.assertRaisesRegex(ValueError, "coordinates"):
            coordinator.local(self.project, "save", {**saved, "layout": {"implementation": [32769, 0]}})
        saved["layout"] = {"implementation": [26960, 10272]}
        coordinator.local(self.project, "save", saved)
        result = json.loads(
            panel.Session().handle(
                {"action": "coordinate", "project": self.project, "operation": "load", "payload": "{}"}
            )
        )
        self.assertEqual(saved, result)
        self.assertEqual(result["revision"], checked["revision"])
        portable = json.dumps(coordinator.local(self.project, "export", saved))
        self.assertNotIn("glm-slot", portable)
        self.assertNotIn("shared/src", portable)
        saved["graph"]["nodes"][2]["writes"] = ["shared"]
        with self.assertRaisesRegex(ValueError, "overlap"):
            process.Graph.model_validate(saved["graph"])
        saved["graph"]["nodes"][2]["requires"] = ["implementation"]
        self.assertNotEqual(process.Graph.model_validate(saved["graph"]).revision, saved["revision"])
        saved["graph"]["nodes"][0]["requires"] = ["tests"]
        with self.assertRaisesRegex(ValueError, "Cycle"):
            process.Graph.model_validate(saved["graph"])

    def test_policy_pause_hooks_and_fragment(self):
        from agent_routes import coordinator

        policy = self.policy.model_copy(update={"mode": "manual", "workflow": "first"})
        co.approve(self.project, policy)
        coordinator.local(self.project, "pause", {})
        with self.assertRaises(ValueError):
            self.preview()
        coordinator.local(self.project, "resume", {})
        self.args.update(
            node=self.node.model_copy(update={"owner": "native"}), route="coordinator", members=None
        )
        handle = self.start()
        event = {
            "session_id": "test",
            "cwd": self.project,
            "tool_name": "spawn_agent",
            "hook_event_name": "PreToolUse",
            "tool_use_id": "call",
            "tool_input": {"message": "[reservation " + handle["id"] + "] private data"},
        }
        coordinator.observer(self.project, "other", event)
        self.assertNotIn("observed", ownership.load(self.project)["attempts"][0])
        coordinator.observer(self.project, "test", event)
        event["hook_event_name"] = "PostToolUse"
        coordinator.observer(self.project, "test", event)
        row = ownership.load(self.project)["attempts"][0]
        self.assertEqual(len(row["observed"]), 2)
        self.assertNotIn("private data", str(row))
        self.assertEqual(row["state"], "reserved")
        instructions = self.home / "AGENTS.md"
        instructions.write_bytes(b"keep\r\n")
        for action in ("install", "attach", "attach", "detach", "uninstall"):
            coordinator.instructions(action)
        self.assertEqual(instructions.read_bytes(), b"keep\r\n")
        coordinator.local(self.project, "revoke", {})
        self.assertFalse(co.path(self.project).exists())

    def test_effort_expiry_and_absence(self):
        from agent_routes import models

        binding = self.policy.targets["one"]
        binding.mode = "choose"
        binding.levels = ["high", "low", "max"]
        co.approve(self.project, self.policy)
        self.node.effort = "high"
        with self.assertRaisesRegex(ValueError, "verified"):
            self.preview()
        rows = [{"id": "fixture-one", "source": "listing", "levels": ["high", "max"]}]
        with patch.object(models, "discover", return_value={"choices": rows, "reason": ""}):
            models.refresh_target("one")
        cap = server.routes_capabilities(self.project, "investigate")
        self.assertEqual(cap["destinations"][0]["selectable"], ["high"])
        self.assertNotIn("secret-fixture", str(cap))
        self.assertNotIn("profile", str(cap))
        preview = self.preview()
        self.node.effort = "low"
        with self.assertRaisesRegex(ValueError, "verified"):
            self.preview()
        self.node.effort = "high"
        with patch("time.time", return_value=1), self.assertRaisesRegex(Exception, "verified"):
            self.start(preview)
        rows[0]["id"] = "other"
        with patch.object(models, "discover", return_value={"choices": rows, "reason": ""}):
            models.refresh_target("one")
        with self.assertRaisesRegex(ValueError, "missing"):
            self.preview()
        self.launch.assert_not_called()

    def test_recipe_isolation_versions_and_analytics(self):
        from agent_routes import analytics, recipes

        self.policy.recipes = ["gradle"]
        co.approve(self.project, self.policy)
        preview = self.preview()
        handle = self.start(preview)
        state = self.work(handle)
        self.assertEqual(state["decision"]["sent"], "xhigh")
        self.assertEqual(state["decision"]["confirmed"], "unknown")
        self.start(preview)
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        result = analytics.snapshot()["accepted_results"][0]
        self.assertEqual(result["launches_by_group"], {"common": 1})
        self.assertEqual(result["duplicates_prevented"], 1)
        body = {
            "scope": "gradle",
            "when": "Changing a KMP module",
            "steps": "Select affected Gradle tasks",
            "verify": "Expand checks on a shared API change",
        }
        for bad in (
            "../outside",
            "https://internal",
            "token secret",
            "val x = 1",
            "curl endpoint",
            "foo(bar)",
            "echo hello",
        ):
            with self.assertRaises(ValueError):
                recipes.Recipe.model_validate({**body, "steps": bad})
        for i in range(2):
            recipe = recipes.Recipe.model_validate(body)
            for _ in range(2):
                server.routes_propose_recipe(handle["id"], 1, recipe)
            entry = recipes.inspect(self.project)["gradle"]
            self.assertEqual(len(entry["drafts"]), 1)
            recipes.decide(
                self.project,
                "approve",
                "gradle",
                draft=recipe.sha,
                body=body,
                enable={"clients": ["codex", "hermes"], "phases": ["investigate"]},
            )
            body["steps"] = "Use affected Gradle tasks"
        recipes.decide(self.project, "rollback", "gradle", version=1)
        with self.assertRaises(ValueError):
            recipes.selected(self.project, "gradle", "agy", "investigate")
        self.node.outcome = "Check verification"
        self.node.task_id = "checks"
        self.node.recipe = "gradle"
        plan = server.routes_preview(**self.args)
        self.assertEqual(plan["workers"][0]["recipe"]["version"], 1)
        self.assertNotIn("Select affected", str(plan))
        data = recipes.load(self.project)
        data["gradle"]["versions"][0]["body"]["steps"] = "Modified in place"
        config.write_json(recipes.path(self.project), data)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.preview()
        self.assertFalse((self.home / ".hermes").exists())

    def test_unknown_and_queue_cancel(self):
        import time

        co.approve(self.project, self.policy)
        handle = self.start()
        server.routes_cancel(handle["id"])
        self.assertEqual(self.work(handle)["state"], "cancelled")
        ownership.resolve(self.project, handle["id"], 1, "retry")
        next_handle = self.start(key="new")
        with patch("time.time", return_value=time.time() + 20):
            self.assertEqual(server.routes_workflow(self.project)["attempts"][-1]["state"], "unknown")
            with self.assertRaises(ValueError):
                self.preview()
            ownership.resolve(self.project, next_handle["id"], 2, "release")
        self.work(next_handle)
        self.assertFalse(self.started)

    def test_prepare_pin_and_cancel_after_launch(self):
        co.approve(self.project, self.policy)
        handle = self.start()
        original = permissions.resolve

        def changed(key, target, *, prepare=False):
            recipient = original(key, target, prepare=prepare)
            if prepare:
                recipient.fingerprint = "b" * 64
            return recipient

        with patch.object(permissions, "resolve", changed):
            state = self.work(handle)
        self.assertIn("recipient changed", state["error"])
        self.assertFalse(self.started)
        ownership.resolve(self.project, handle["id"], 1, "retry")
        following = self.start(key="second")
        with patch.object(jobs.clients, "run", side_effect=asyncio.CancelledError):

            @asynccontextmanager
            async def no_process(*args, **kwargs):
                yield None

            with patch.object(jobs.sandbox, "launch", no_process):
                self.work(following)
        self.assertEqual(server.routes_workflow(self.project)["attempts"][-1]["state"], "unknown")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.preview()

    def test_graph_policy_and_malicious_import(self):
        from agent_routes import coordinator, process

        fixture = json.loads((Path(__file__).parent / "fixtures/workflow.json").read_text())
        graph = process.Graph.model_validate(fixture["graph"])
        portable = graph.portable()
        local = [
            n.model_dump(include={"id", "outcome", "acceptance", "reads", "writes"}) for n in graph.nodes
        ]
        payload = {"template": portable, "bindings": ["one", "two"], "local": local, "id": "android"}
        restored = coordinator.local(self.project, "import", payload)
        self.assertFalse(co.path(self.project).exists())
        with self.assertRaises(ValueError):
            coordinator.local(self.project, "import", {**payload, "grants": {"host": "codex"}})
        with self.assertRaises(ValueError):
            coordinator.local(self.project, "import", {**payload, "bindings": ["three"]})
        graph = process.Graph.model_validate(restored["graph"])
        process.save(self.project, graph, {})
        self.policy.graph = graph.id
        co.approve(self.project, self.policy)
        result = server.routes_check_plan(self.project, graph, {"implementation": "one"}, ["contract"])
        self.assertEqual(result["nodes"][1]["state"], "ready")
        self.assertEqual(result["nodes"][1]["members"], ["one"])
        with (
            patch.object(permissions.discovery, "which", return_value=None),
            self.assertRaisesRegex(ValueError, "unavailable"),
        ):
            server.routes_check_plan(self.project, graph, {"implementation": "one"}, ["contract"])
        self.assertFalse(history.RUNS.exists())
        with self.assertRaises(ValueError):
            server.routes_check_plan(self.project, graph, {"tests": "other"}, [])
        n = graph.nodes[0]
        self.args.update(
            node=co.Node(
                workflow_id="w",
                task_id=n.id,
                owner="self",
                outcome=n.outcome,
                acceptance=n.acceptance,
                reason="coupled",
            ),
            members=None,
            route="coordinator",
        )
        preview = self.preview()
        process.save(self.project, graph, {"contract": [50, 50]})
        self.assertEqual(self.preview(), preview)
        graph.nodes[2].requires = ["implementation"]
        process.save(self.project, graph, {})
        with self.assertRaisesRegex(Exception, "consent"):
            self.start(preview)
        self.launch.assert_not_called()

    def test_cross_route_capacity_tree_and_legacy_fence(self):
        co.approve(self.project, self.policy)
        first = self.start()
        self.node.task_id = "compile"
        self.node.outcome = "KMP test verification"
        self.args.update(route="second", members=["two"])
        second = self.start(key="second")
        active = asyncio.Event()
        end = asyncio.Event()

        @asynccontextmanager
        async def hold(*args, **kwargs):
            async with self.fake(*args, **kwargs) as client:
                active.set()
                await end.wait()
                yield client

        async def exercise():
            with patch.object(jobs.sandbox, "launch", hold):
                one = asyncio.create_task(jobs.work(first["id"]))
                await asyncio.wait_for(active.wait(), 4)
                two = asyncio.create_task(jobs.work(second["id"]))
                await asyncio.sleep(0.45)
                self.assertEqual(history.status(second["id"])["queued"], 1)
                self.assertEqual(self.started, ["fixture-one"])
                server.routes_cancel(second["id"])
                end.set()
                await asyncio.wait_for(asyncio.gather(one, two), 5)
            self.assertEqual(history.status(second["id"])["workers"][0]["state"], "cancelled")
            self.assertEqual(self.started, ["fixture-one"])

        asyncio.run(exercise())

    def test_overlap_across_snapshots_and_unknown_native(self):
        co.approve(self.project, self.policy)
        self.args.update(
            route="coordinator",
            phase="implement",
            members=None,
            tasks=[jobs.Task(goal="private task", paths=["src"])],
            node=self.node.model_copy(update={"owner": "self", "writes": ["src"]}),
        )
        handle = self.start()
        self.file.write_text("changed")
        self.args.update(
            route="team",
            members=["one"],
            tasks=[jobs.Task(goal="another", paths=["src/F.kt"])],
            node=self.node.model_copy(
                update={"workflow_id": "elsewhere", "outcome": "KMP tests", "writes": ["src/F.kt"]}
            ),
        )
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.preview()
        server.routes_decide(self.project, handle["id"], 1, "self", "unknown")
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.preview()
        self.launch.assert_not_called()

    def test_hermes_login_recipe_channel(self):
        from agent_routes import clients

        target = config.Target(kind="hermes", name="Hermes", model="fixture-one", codex_login=True)
        self.settings.targets["one"] = target
        config.save(self.settings)
        config.write_json(
            self.home / "auth.json",
            {"tokens": {"access_token": "private-token", "account_id": "private-account"}},
        )
        self.policy.targets["one"].group = "chatgpt"
        self.policy.targets["two"].group = "chatgpt"
        self.policy.groups = {"chatgpt": 1}
        with patch.object(sys, "platform", "linux"), self.assertRaises(ValueError):
            co.approve(self.project, self.policy)
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(clients, "codex_home", return_value=self.home),
        ):
            co.approve(self.project, self.policy)
            data = server.routes_capabilities(self.project, "investigate")
            self.assertEqual({d["group"] for d in data["destinations"]}, {"chatgpt"})
            self.assertNotIn("private-", str(data))
            spec = {
                "target": target.worker_settings(),
                "task": self.args["tasks"][0].model_dump(),
                "recipe_text": "Use affected Gradle tasks",
            }
            text = jobs.prompt({"phase": "investigate"}, spec)
            self.assertIn(spec["recipe_text"], text)
            self.assertNotIn("private-", text)
            self.assertFalse((self.home / ".hermes").exists())

    def test_stdio_receipt_survives_restart(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        co.approve(self.project, self.policy)
        script = """
import os
from pathlib import Path
from agent_routes import config, history, server
config.CONFIG = Path.home() / "config.json"
history.RUNS = Path.home() / "runs"
server.server.run()
"""
        environment = {k: os.environ[k] for k in ("PATH", "PYTHONPATH") if k in os.environ}
        environment.update(
            HOME=str(self.home),
            CODEX_HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home),
            XDG_STATE_HOME=str(self.home),
        )
        params = StdioServerParameters(command=sys.executable, args=["-c", script], env=environment)
        args = {
            "project": self.project,
            "route": "coordinator",
            "phase": "investigate",
            "node": {**self.node.model_dump(), "owner": "self"},
            "tasks": [{"goal": "Check evidence"}],
        }

        async def exercise():
            receipts = []
            for _ in range(2):
                async with (
                    stdio_client(params) as streams,
                    ClientSession(*streams, read_timeout_seconds=8) as client,
                ):
                    await client.initialize()
                    status = await client.call_tool(
                        "routes_delivery", {"project": self.project, "workflow": "first"}
                    )
                    self.assertFalse(status.is_error, status)
                    self.assertEqual(json.loads(status.content[0].text)["status"], "not_configured")
                    names = {t.name for t in (await client.list_tools()).tools}
                    self.assertFalse({"coordinate", "routes_verify", "routes_refresh_quota"} & names)
                    if not receipts:
                        result = await client.call_tool("routes_preview", args)
                        self.assertFalse(result.is_error, result)
                        args.update(
                            preview_id=json.loads(result.content[0].text)["preview_id"],
                            request_id="stable",
                        )
                    result = await client.call_tool("routes_start", args)
                    self.assertFalse(result.is_error, result)
                    receipts.append(json.loads(result.content[0].text))
            self.assertEqual(receipts[0], receipts[1])
            self.assertEqual(len(ownership.load(self.project)["attempts"]), 1)

        asyncio.run(exercise())

    def test_check_actual_worker_copy_and_hidden_files(self):
        co.approve(self.project, self.policy)
        preview = self.preview()
        (self.file.parent / ".env.secret").write_text("private fixture")
        self.assertEqual(preview, self.preview())
        self.args.update(
            node=self.node.model_copy(update={"writes": ["tracked"]}),
            tasks=[jobs.Task(goal="private task", paths=["tracked"])],
            phase="implement",
        )
        handle = self.start()
        original = jobs.shutil.copytree

        def changed(source, dest, *args, **kwargs):
            result = original(source, dest, *args, **kwargs)
            self.assertFalse((Path(dest) / ".env.secret").exists())
            (Path(dest) / "tracked").write_text("different bytes")
            return result

        with patch.object(jobs.shutil, "copytree", changed):
            state = self.work(handle)
        self.assertEqual(state["state"], "failed")
        self.assertIn("differs from preview", state["error"])
        self.assertFalse(self.started)

    def test_changes_after_route_queue_are_stale(self):
        from contextlib import contextmanager

        from agent_routes import queueing

        co.approve(self.project, self.policy)
        handle = self.start()

        @contextmanager
        def admission(*args):
            def claim(active, waiting):
                self.file.write_text("changed after staging")
                return waiting

            yield claim

        with patch.object(queueing, "admission", admission):
            self.assertEqual(self.work(handle)["state"], "failed")
        self.assertFalse(self.started)
        self.assertEqual(server.routes_workflow(self.project)["attempts"][0]["state"], "stale")

    def test_manual_node_effort_order_and_review_change(self):
        self.settings.targets["one"].phase_effort = {"investigate": "medium"}
        self.settings.routes["team"].member_effort = {"one": {"investigate": "low"}}
        config.save(self.settings)
        co.approve(self.project, self.policy)
        preview = server.routes_preview(**self.args)
        self.assertEqual(preview["workers"][0]["computed"], "low")
        self.assertFalse(preview["follow_up"])
        self.assertNotIn("profile", str(preview))
        self.settings.routes["team"].review_policy = "always"
        config.save(self.settings)
        with self.assertRaisesRegex(Exception, "consent"):
            self.start(preview["preview_id"])
        self.launch.assert_not_called()

    def test_management_requires_real_local_grant(self):
        from agent_routes import coordinator

        self.settings.policies[self.project] = config.ProjectPolicy(hosts=["codex"])
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "grant"):
            co.approve(self.project, self.policy)
        self.assertFalse(co.path(self.project).exists())
        with self.assertRaises(ValueError):
            coordinator.local(self.project, "approve", {**self.policy.model_dump(), "target": "other"})
        with self.assertRaises(ValueError):
            co.Node.model_validate({**self.node.model_dump(), "model": "other", "host": "codex"})
        with self.assertRaises(ValueError):
            co.Node.model_validate({**self.node.model_dump(), "effort": "Ultra"})
        self.launch.assert_not_called()

    def test_group_capacity_shared_by_projects(self):
        other = str(self.home / "other")
        with ownership.locked(self.project), ownership.locked(other):
            with ownership.capacity(self.project, "common", self.policy) as first:
                self.assertTrue(first)
                with ownership.capacity(other, "common", self.policy) as second:
                    self.assertFalse(second)
            with ownership.capacity(other, "common", self.policy) as released:
                self.assertTrue(released)
