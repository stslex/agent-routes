"""One installed command across roots. No real accounts, projects or workers."""

import json
from pathlib import Path
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    command_access,
    config,
    jobs,
    models,
    ownership,
    panel,
    process,
    server,
    studio,
    workflows,
    workspace,
)
from agent_routes import (
    coordination as co,
)


class CommandAccessTest(CoordinationFixture):
    def setUp(self):
        super().setUp()
        self.settings.projects.clear()
        self.settings.access.clear()
        config.save(self.settings)
        self.folder = self.home / "standalone"
        self.folder.mkdir()
        (self.folder / "tracked").write_text("before\n")
        self.scope = command_access.PREFIX + "first"
        self.step = process.Step(
            id=self.node.task_id, phase="investigate", owners=["route"], alternatives=["one"],
            outcome=self.node.outcome, acceptance=self.node.acceptance,
        )
        self.install("first", [self.step])

    def install(self, name, steps):
        data = {"name": name, "graph": process.Graph(version=1, id=name, nodes=steps).model_dump()}
        if name in workflows.read().items:
            old = workflows.read().lookup(name)
            data.update(id=name, version=old.version)
        doc = workflows.editor("library-save", data)
        return workflows.editor("library-install", doc)

    def local(self, operation, **payload):
        return json.loads(panel.Session().handle({
            "action": "coordinate", "project": self.scope, "operation": operation, "payload": json.dumps(payload),
        }))

    def approve(self, host="codex", **limits):
        draft = self.local("overview")["policy"]
        self.assertEqual(draft["mode"], "commands")
        draft.update(host=host, routes=["team"], **limits)
        receipt = self.local("review-policy", policy=draft)
        self.assertEqual(receipt["project"], "$workflow-first")
        self.assertIn("any project", receipt["scope"])
        self.assertFalse(receipt["proposed"]["graph"])
        self.local("confirm-policy", policy=draft, stamp=receipt["stamp"])
        return receipt

    def choose(self, root):
        run = server.routes_workflow(str(root), "first", goal="private task")
        self.args["project"] = str(root)
        self.node.workflow_id = run["workflow_id"]
        return run

    def test_explicit_per_command_per_host_and_per_root(self):
        settings_bytes = config.CONFIG.read_bytes()
        self.install("other", [self.step])
        with self.assertRaises(ValueError):
            self.choose(self.project)
        self.approve()
        cap = server.routes_capabilities(self.project, "investigate")
        self.assertEqual(cap["mode"], "commands")
        self.assertEqual(cap["workflows"], ["first"])
        self.assertFalse(cap["destinations"])
        cap = server.routes_capabilities(self.project, "investigate", workflow="first")
        self.assertEqual([row["integration"] for row in cap["destinations"]], ["one"])
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project)
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "other", goal="private task")
        with self.assertRaises(ValueError):
            self.preview()  # A command ID alone is not a run.
        run = self.choose(self.project)
        git_proof = self.preview()
        self.assertEqual(run["source"], "git")
        other = self.choose(self.folder)
        self.assertNotEqual(run["workflow_id"], other["workflow_id"])
        self.assertNotEqual(git_proof, self.preview())
        with self.assertRaises(ValueError):
            server.routes_workflow(str(self.folder), "first", run_id=run["workflow_id"])
        with patch.object(server, "host", "agy"), self.assertRaises(ValueError):
            self.choose(self.folder)
        self.assertEqual(config.CONFIG.read_bytes(), settings_bytes)
        self.assertFalse(co.path(self.project).exists())
        self.assertFalse(server.routes_preview(**{k: v for k, v in self.args.items() if k != "node"})["allowed"])
        self.launch.assert_not_called()

    def test_folder_patch_review_and_isolation(self):
        self.check_patch_and_review("folder")
        self.assertFalse((self.folder / ".git").exists())

    def test_no_commit_patch_review_and_isolation(self):
        workspace.git(self.folder, "init", "--template=")
        self.check_patch_and_review("unborn")
        self.assertEqual(workspace.command_source(str(self.folder)), "unborn")

    def check_patch_and_review(self, source):
        self.step.phase = "implement"
        self.step.host_paths = True
        review = process.Step(
            id="check", phase="review", owners=["route"], alternatives=["two"],
            requires=[self.step.id], reviews=self.step.id, outcome="Review final tree", acceptance=self.step.acceptance,
        )
        self.install("first", [self.step, review])
        self.approve(calls=3)
        (self.folder / ".gitignore").write_text("ignored\n")
        (self.folder / "ignored").write_text("private fixture")
        (self.folder / ".env").write_text("private fixture")
        (self.folder / "link").symlink_to(self.file)
        self.choose(self.folder)
        self.args["phase"] = "implement"
        self.node.writes = self.args["tasks"][0].paths = ["tracked"]
        plan = server.routes_preview(**self.args)
        self.assertEqual(plan["source"], source)
        (self.folder / "ignored").write_text("changed")
        self.assertEqual(self.preview(), plan["preview_id"])
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        (self.folder / "tracked").write_text("after\n")
        server.routes_decide(str(self.folder), handle["id"], 1, "route", "accepted")
        self.node.task_id = "check"
        self.node.requires = review.requires
        self.node.reviews = review.reviews
        self.node.outcome = review.outcome
        self.node.writes = self.args["tasks"][0].paths = []
        self.args.update(phase="review", members=None)
        with self.assertRaisesRegex(ValueError, "no Git base"):
            server.routes_preview(**self.args, base="feature")
        check = server.routes_preview(**self.args)
        self.assertIn("Full filtered snapshot", check["review_scope"])
        self.assertEqual([r["integration"] for r in check["workers"]], ["two"])
        handle = self.start(key="review")
        prepare = jobs.prepare_snapshot
        captured = []

        def capture(batch, info):
            snapshot = prepare(batch, info)
            captured.append((batch / "changes.diff").read_text())
            return snapshot

        with patch.object(jobs, "prepare_snapshot", capture):
            self.assertEqual(self.work(handle)["state"], "done")
        diff, = captured
        self.assertIn("tracked", diff)
        self.assertNotIn("private fixture", diff)
        self.assertNotIn("b/link", diff)
        server.routes_decide(str(self.folder), handle["id"], 1, "route", "accepted")
        self.assertTrue(server.routes_delivery(str(self.folder), self.node.workflow_id))
        (self.folder / "followup").write_text("included\n")
        co.review_action(str(self.folder), self.node.workflow_id, handle["id"], 1)
        self.assertEqual(server.routes_preview(**self.args)["generation"], 2)

    def test_delegated_models_and_git_run_keep_the_approved_set(self):
        self.enterContext(patch.object(models, "evidence", return_value=(
            {"levels": ["medium", "high"]}, "fresh", "listed"
        )))
        self.settings.targets["one"].host_choice = True
        config.save(self.settings)
        self.step.effort, self.step.levels = "choose", ["medium", "high"]
        self.install("first", [self.step])
        receipt = self.approve()
        self.assertEqual(set(receipt["recipients"]), {"one", "one@fixture-two"})
        self.assertEqual(receipt["proposed"]["targets"]["one"]["levels"], self.step.levels)
        self.choose(self.project)
        cap = server.routes_capabilities(self.project, "investigate", workflow="first")
        self.assertEqual({d["model"] for d in cap["destinations"]}, {"fixture-one", "fixture-two"})
        self.node.effort = "medium"
        self.node.models = {"one": "outside"}
        with self.assertRaisesRegex(ValueError, "approved model"):
            self.preview()
        self.node.models = {"one": "fixture-two"}
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["fixture-two"])
        self.assertTrue(server.routes_status(handle["id"])["finished"])
        self.local("revoke")
        with self.assertRaisesRegex(ValueError, "Unknown run"):
            server.routes_status(handle["id"])

    def test_mac_alias_cannot_skip_a_registered_project(self):
        self.approve()
        alias = self.folder.with_name("STANDALONE")
        self.settings.projects[str(alias)] = False
        self.settings.policies[str(alias)] = config.ProjectPolicy(hosts=[])
        config.save(self.settings)
        with patch.object(workspace.sys, "platform", "darwin"):
            with self.assertRaisesRegex(ValueError, "registered project root"):
                self.choose(self.folder)
            self.assertEqual(command_access.block_path(alias), command_access.block_path(self.folder))

    def test_new_repository_and_changed_directory(self):
        workspace.git(self.folder, "init", "--template=")
        self.approve()
        run = self.choose(self.folder)
        self.assertEqual(run["source"], "unborn")
        self.assertTrue(self.preview())
        old = self.folder.with_name("old")
        self.folder.rename(old)
        self.folder.mkdir()
        (self.folder / "tracked").write_text("before\n")
        with self.assertRaises(ValueError):
            self.preview()
        self.assertNotEqual(run["workflow_id"], self.choose(self.folder)["workflow_id"])

    def test_any_project_does_not_authorize_automatic_work_or_disabled_routes(self):
        draft = self.local("overview")["policy"]
        draft.update(host="codex", routes=["team"], mode="auto")
        with self.assertRaisesRegex(ValueError, "installed command"):
            self.local("review-policy", policy=draft)
        self.settings.allow_all = True
        config.save(self.settings)
        with self.assertRaises(ValueError):
            self.choose(self.project)
        self.approve()
        self.choose(self.folder)
        self.settings.routes["team"].enabled = False
        config.save(self.settings)
        self.assertIn("enabled routes", self.local("overview")["status"])
        with self.assertRaisesRegex(ValueError, "enabled routes"):
            self.preview()
        self.launch.assert_not_called()

    def test_project_constraints_override_command_even_under_allow_all(self):
        self.approve()
        self.choose(self.project)
        self.settings.allow_all = True
        self.settings.projects[self.project] = False
        self.settings.policies[self.project] = config.ProjectPolicy(hosts=["codex"])
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "disabled in Projects"):
            self.choose(self.project)
        self.settings.policies[self.project] = config.ProjectPolicy(hosts=[])
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "off"):
            self.choose(self.project)
        self.settings.policies.clear()
        self.settings.access[self.project] = ["codex"]
        config.save(self.settings)
        co.approve(self.project, self.policy)
        with self.assertRaisesRegex(ValueError, "does not allow"):
            self.choose(self.project)
        studio.editor(self.project, "pause", {})
        with self.assertRaisesRegex(ValueError, "paused"):
            self.choose(self.project)
        studio.editor(self.project, "revoke", {})
        with self.assertRaisesRegex(ValueError, "off"):
            self.choose(self.project)
        studio.editor(self.project, "inherit-commands", {})
        self.choose(self.project)
        self.assertTrue(self.preview())
        config.atomic(co.path(self.project), "broken")
        with self.assertRaisesRegex(ValueError, "off"):
            self.choose(self.project)

    def test_private_alias_subtree_and_foreign_paths_rejected(self):
        self.approve()
        link = self.home / "alias"
        link.symlink_to(self.folder, target_is_directory=True)
        child = Path(self.project) / "child"
        child.mkdir()
        vault = self.home / ".ssh"
        vault.mkdir()
        for invalid in ("", "child", str(link), str(self.home), str(child), str(vault), str(self.folder) + "/.."):
            with self.subTest(root=invalid), self.assertRaises(ValueError):
                self.choose(invalid)
        self.launch.assert_not_called()

    def test_stale_review_changed_policy_and_revocation(self):
        receipt = self.approve()
        with self.assertRaisesRegex(ValueError, "changed"):
            self.local("confirm-policy", policy=receipt["proposed"], stamp=receipt["stamp"])
        self.choose(self.project)
        proof = self.preview()
        self.local("pause")
        with self.assertRaisesRegex(ValueError, "paused"):
            self.preview()
        self.local("resume")
        self.assertEqual(self.preview(), proof)
        self.settings.targets["one"].model = "updated"
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.preview()
        self.settings.targets["one"].model = "fixture-one"
        config.save(self.settings)
        self.local("revoke")
        with self.assertRaisesRegex(ValueError, "off"):
            self.preview()
        self.approve()
        with self.assertRaises(ValueError):
            self.preview()
        self.choose(self.project)
        self.step.acceptance = "New criterion"
        self.install("first", [self.step])
        self.assertIsNone(command_access.read("first"))
        with self.assertRaisesRegex(ValueError, "off"):
            self.choose(self.project)
        self.step.acceptance = self.node.acceptance
        self.install("first", [self.step])
        with self.assertRaisesRegex(ValueError, "off"):
            self.choose(self.project)
        self.approve()
        workflows.editor("library-delete", workflows.read().lookup("first").document())
        self.assertIsNone(command_access.read("first"))
        self.launch.assert_not_called()

    def test_revocation_before_snapshot_prevents_dispatch(self):
        self.approve()
        self.choose(self.folder)
        handle = self.start()
        self.local("revoke")
        with patch.object(workspace, "snapshot", side_effect=AssertionError):
            self.assertEqual(self.work(handle)["state"], "failed")
        self.assertFalse(self.started)

    def test_each_host_explicitly_authorizes_only_its_command(self):
        self.step.owners = ["self"]
        self.step.alternatives = []
        self.install("first", [self.step])
        self.args.update(route="coordinator", members=None)
        self.node.owner = "self"
        for host in co.HOST_CAPABILITIES:
            with self.subTest(host=host), patch.object(server, "host", host):
                self.approve(host)
                self.choose(self.folder)
                handle = self.start(key="test-" + host)
                server.routes_decide(str(self.folder), handle["id"], handle["generation"], "self", "ready")
                server.routes_decide(str(self.folder), handle["id"], handle["generation"], "self", "accepted")
                self.assertEqual(ownership.load(str(self.folder))["attempts"][-1]["host"], host)
        self.launch.assert_not_called()
