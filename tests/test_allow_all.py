"""Ordinary launches with no project enrollment, using a local fake worker."""

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    config,
    coordination,
    jobs,
    models,
    panel,
    retry,
    server,
    workspace,
)


class AllowAllTest(CoordinationFixture):
    def setUp(self):
        super().setUp()
        self.folder = self.home / "External code"
        self.folder.mkdir()
        self.ordinary = {k: v for k, v in self.args.items() if k != "node"}
        self.enterContext(patch.object(models, "discover", return_value={"choices": [], "reason": ""}))

    def switch(self, enabled=True):
        self.settings.allow_all = enabled
        config.save(self.settings)

    def start_ordinary(self, **overrides):
        args = self.ordinary | overrides
        plan = server.routes_preview(**args)
        self.assertTrue(plan["allowed"], plan)
        self.assertNotIn("private task", json.dumps(plan))
        return server.routes_start(**args, preview_id=plan["preview_id"])

    def test_explicit_override_preserves_restrictions_and_managed_policy(self):
        self.settings.policies[self.project] = config.ProjectPolicy()
        self.switch(False)
        stored = json.loads(config.CONFIG.read_text())
        self.assertNotIn("allow_all", stored)
        self.assertNotIn("allow_all_session", stored)
        for project in (self.project, str(self.folder), ""):
            self.assertFalse(server.routes_preview(**(self.ordinary | {"project": project}))["allowed"])
        self.switch()
        for host in ("codex", "agy", "opencode", "zcode"):
            with self.subTest(host=host), patch.object(server, "host", host):
                catalog = server.routes_list()
                self.assertTrue(catalog["allow_all"])
                self.assertNotIn(self.project, catalog["projects"])
                self.assertEqual(catalog["restricted_projects"], [])
                run = self.start_ordinary()
                self.assertEqual(server.routes_status(run["id"])["host"], host)
                self.assertEqual(self.work(run)["state"], "done")
        with self.assertRaisesRegex(ValueError, "grant Codex"):
            coordination.approve(self.project, self.policy)
        self.assertEqual(len(server.routes_status()["runs"]), 1)
        self.switch(False)
        self.assertEqual(server.routes_status()["runs"], [])
        self.assertFalse(server.routes_preview(**self.ordinary)["allowed"])
        self.assertEqual(config.load().policies[self.project], config.ProjectPolicy())

    def test_project_editor_checks_saved_grants_while_cli_and_mcp_use_current_mode(self):
        self.settings.policies[self.project] = config.ProjectPolicy()
        self.switch()
        session = panel.Session()
        session.handle({"action": "load"})
        sample = {"project": self.project, "route": "team", "host": "codex", "phase": "investigate"}
        self.assertFalse(session.handle({"action": "preview", **sample})["allowed"])
        self.assertFalse(panel.preview(**sample, catalog=self.settings)["allowed"])
        self.assertTrue(panel.preview(**sample)["allowed"])
        self.assertTrue(server.routes_preview(**self.ordinary)["allowed"])

    def test_unregistered_git_diff_and_clean_checkout_review(self):
        self.settings.projects.clear()
        self.settings.access.clear()
        self.switch()
        full = self.start_ordinary(phase="review", base=":snapshot", members=None)
        self.assertEqual(full["source"], "git")
        self.work(full)
        self.assertEqual(server.routes_status(full["id"])["completed"], 2)
        self.file.write_text("changed\n")
        run = self.start_ordinary(phase="review")
        self.assertEqual(self.work(run)["state"], "done")
        self.assertGreater(server.routes_result(run["id"], 1)["diff_bytes"], 0)
        self.assertEqual(config.load().projects, {})

    def test_git_checkout_below_generated_directory_remains_available(self):
        project = self.home / "build" / "example"
        project.mkdir(parents=True)
        workspace.git(project, "init")
        (project / "example").write_text("ok")
        self.settings.projects[str(project)] = False
        self.settings.access[str(project)] = ["codex"]
        self.switch(False)
        self.assertTrue(server.routes_preview(**(self.ordinary | {"project": str(project)}))["allowed"])
        self.switch()
        run = self.start_ordinary(project=str(project))
        self.assertEqual(self.work(run)["state"], "done")

    def test_private_stores_and_other_workers_cannot_be_selected(self):
        data = self.home / "data"
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=str(data)))
        store = data / "opencode"
        (store / "sessions").mkdir(parents=True)
        (store / "auth.json").write_text("private fixture")
        (store / "opencode.db").write_text("private fixture")
        alias = self.home / "alias"
        alias.symlink_to(store)
        paths = [store, alias, store.parent, store / "sessions"]
        if (data / "OPENCODE").exists():
            paths.append(data / "OPENCODE")
        for prefix in (workspace.MAC_WORKER_PREFIX, workspace.LINUX_WORKER_PREFIX):
            root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp", prefix=prefix))).resolve()
            (root / "project").mkdir()
            paths.extend([root, root / "project"])
        self.switch()
        for path in paths:
            with self.subTest(path=path):
                plan = server.routes_preview(**(self.ordinary | {"project": str(path)}))
                self.assertFalse(plan["allowed"])
                self.assertIn("private paths", str(plan["blockers"]))

    def test_folder_review_filters_private_ignored_nested_and_linked_files(self):
        self.switch()
        root = self.folder
        (root / "src").mkdir()
        (root / "src/.gitignore").write_text("local.txt\n")
        (root / "src/local.txt").write_text("hidden")
        (root / ".env").write_text("hidden")
        (root / "link").symlink_to(self.file)
        (root / "embedded").mkdir()
        workspace.git(root / "embedded", "init")
        (root / "embedded/code").write_text("hidden")
        mirror = root / "mirror"
        workspace.git(root, "init", "--bare", "--template=", str(mirror))
        (mirror / "objects" / "marker").write_text("hidden")
        (root / ".gitignore").write_text("mirror/HEAD\n")
        (root / "src/example.py").write_text("print(42)\n")
        captured = []
        original = jobs.execute

        async def inspect(job, info):
            captured.append((job.parent / "changes.diff").read_text())
            await original(job, info)

        args = self.ordinary | {"project": str(root), "phase": "review", "members": None}
        with patch.object(workspace, "git", side_effect=AssertionError):
            self.assertIn("empty tree", server.routes_preview(**args)["read_scope"])
            self.assertFalse(server.routes_preview(**args, base="main")["allowed"])
            for path in (mirror, mirror / "objects"):
                self.assertFalse(server.routes_preview(**(args | {"project": str(path)}))["allowed"])
        with patch.object(jobs, "execute", inspect):
            run = self.start_ordinary(**args)
            self.assertEqual(run["source"], "folder")
            self.assertEqual(self.work(run)["state"], "done")
        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0], captured[1])
        self.assertIn("+print(42)", captured[0])
        for marker in ("hidden", "a/link", "a/.env", "a/embedded", "a/mirror"):
            self.assertNotIn(marker, captured[0])
        self.assertFalse((root / ".git").exists())
        self.assertFalse((jobs.directory(run["id"]) / "source").exists())

    def test_empty_parent_marker_and_invalid_repository(self):
        self.switch()
        marker = self.home / ".git"
        marker.mkdir()
        self.assertEqual(workspace.source_kind(str(self.folder)), "folder")
        (marker / "HEAD").write_text("broken")
        args = self.ordinary | {"project": str(self.folder)}
        preview = server.routes_preview(**args)
        self.assertFalse(preview["allowed"])
        self.assertIn("Invalid Git metadata", str(preview))

    def test_worktree_and_empty_intermediate_marker_keep_real_boundary(self):
        tree = self.home / "tree"
        workspace.git(self.project, "worktree", "add", "--detach", str(tree))
        (tree / "one/.git").mkdir(parents=True)
        child = tree / "one/two"
        child.mkdir()
        self.assertEqual(workspace.source_kind(str(tree)), "git")
        self.assertEqual(workspace.source_kind(str(child)), "subfolder")
        self.assertEqual(workspace.containing_repo(child), tree)

    def test_subfolder_excludes_siblings_and_obeys_parent_ignores(self):
        self.switch()
        root = Path(self.project)
        sub = root / "lib"
        sub.mkdir()
        (root / ".gitignore").write_text("lib/ignored\n")
        (sub / "ignored").write_text("private")
        (sub / "example").write_text("ok")
        run = self.start_ordinary(project=str(sub), phase="review")
        self.assertEqual(run["source"], "subfolder")
        batch = self.home / "prepared"
        batch.mkdir()
        jobs.prepare_snapshot(batch, run)
        self.assertEqual({p.name for p in (batch / "source").iterdir()}, {"example", ".agent-routes.diff"})
        self.assertEqual(self.work(run)["state"], "done")

    def test_subfolder_shares_managed_checkout_lock_in_both_directions(self):
        sub = Path(self.project) / "lib"
        sub.mkdir()
        (sub / "code").write_text("ok")
        coordination.approve(self.project, self.policy)
        self.switch()
        run = self.start_ordinary(project=str(sub))
        self.assertEqual(run["checkout"], self.project)
        with self.assertRaisesRegex(server.ManagedRefusal, "ordinary run"):
            self.preview()
        self.assertEqual(self.work(run)["state"], "done")
        managed = self.start()
        with self.assertRaisesRegex(server.ToolError, "Managed work"):
            self.start_ordinary(project=str(sub))
        self.assertEqual(self.work(managed)["state"], "done")

    def test_folder_implementation_produces_a_patch_and_keeps_source_intact(self):
        self.settings.routes["team"].review_policy = "always"
        self.switch()
        target = self.folder / "tracked"
        target.write_text("original\n")
        args = {
            "phase": "implement", "project": str(self.folder),
            "tasks": [jobs.Task(goal="private task", paths=["tracked"])],
        }
        plan = server.routes_preview(**(self.ordinary | args))
        self.assertEqual(plan["follow_up"]["blockers"], [])
        run = self.start_ordinary(**args)
        self.assertEqual(self.work(run)["state"], "done")
        result = server.routes_result(run["id"], 1)
        self.assertEqual(result["files"], ["tracked"])
        self.assertIn("-original", Path(result["patch"]).read_text())
        self.assertEqual(target.read_text(), "original\n")
        args["tasks"] = [jobs.Task(goal="private task", paths=[".env"])]
        self.assertFalse(server.routes_preview(**(self.ordinary | args))["allowed"])

    def test_prompt_only_review_never_snapshots_cwd_and_can_retry(self):
        self.settings.projects.clear()
        self.settings.access.clear()
        self.switch()
        args = self.ordinary | {"project": "", "phase": "review"}
        self.assertIn("No local files", server.routes_preview(**args)["read_scope"])
        prompts = []

        async def fail(job, info):
            prompts.append(jobs.prompt(info, info["spec"]))
            self.assertEqual(list((job.parent / "source").iterdir()), [])
            raise ValueError("fixture failure")

        with patch.object(jobs, "execute", fail):
            run = self.start_ordinary(**args)
            self.assertEqual(self.work(run)["state"], "failed")
        self.assertNotIn(".agent-routes.diff", prompts[0])
        self.assertIn("private task", prompts[0])
        request = (run["id"], 1, args["tasks"][0])
        ticket = retry.preview(*request)
        self.assertTrue(ticket["allowed"], ticket)
        self.assertIn("No local files", ticket["read_scope"])
        child = retry.confirm(*request, ticket["preview_id"], confirmed=True)
        self.assertEqual(child["project"], "")
        self.assertEqual(self.work(child)["state"], "done")
        self.assertEqual(server.routes_result(child["id"], 1, compact=True)["finding_count"], 0)

    def test_delegation_and_login_checks_without_a_project(self):
        self.settings.targets["one"].host_choice = True
        self.switch()
        for project in ("", str(self.folder)):
            self.assertIn("fixture-two", server.routes_list(project)["host_options"]["one"])
        choice = {"one": {"model": "fixture-two", "effort": "medium"}}
        run = self.start_ordinary(project="", choices=choice)
        self.assertEqual(self.work(run)["state"], "done")
        (self.home / "auth.json").unlink()
        plan = server.routes_preview(**(self.ordinary | {"project": "", "choices": choice}))
        self.assertFalse(plan["allowed"])
        self.assertIn("login", str(plan["blockers"]))

    def test_mode_change_invalidates_preview_and_queued_dispatch(self):
        before = server.routes_preview(**self.ordinary)
        self.switch()
        with self.assertRaisesRegex(server.ToolError, "Plan changed"):
            server.routes_start(**self.ordinary, preview_id=before["preview_id"])
        with self.assertRaisesRegex(server.ToolError, "preview_id"):
            server.routes_start(**self.ordinary)
        plan = server.routes_preview(**self.ordinary)
        run = self.start_ordinary()
        real_dispatch = jobs._dispatch

        async def revoke(*args):
            self.switch(False)
            await real_dispatch(*args)

        with patch.object(jobs, "_dispatch", revoke):
            worker = self.work(run)
        self.assertEqual(worker["state"], "failed")
        self.assertIn("changed while queued", worker["error"])
        self.assertEqual(self.started, [])
        with self.assertRaisesRegex(server.ToolError, "Plan changed"):
            server.routes_start(**self.ordinary, preview_id=plan["preview_id"])

    def test_reenabling_does_not_revive_old_global_previews_or_waiters(self):
        self.switch()
        plan = server.routes_preview(**self.ordinary)
        session = config.load().allow_all_session
        self.assertTrue(session)
        self.assertNotIn(session, json.dumps(server.routes_list()))
        self.switch()
        self.assertEqual(config.load().allow_all_session, session)
        run = server.routes_start(**self.ordinary, preview_id=plan["preview_id"])
        real_dispatch = jobs._dispatch

        async def reactivate(*args):
            self.switch(False)
            self.switch()
            await real_dispatch(*args)

        with patch.object(jobs, "_dispatch", reactivate):
            worker = self.work(run)
        self.assertEqual(worker["state"], "failed")
        self.assertIn("changed while queued", worker["error"])
        self.assertEqual(self.started, [])
        with self.assertRaisesRegex(server.ToolError, "Plan changed"):
            server.routes_start(**self.ordinary, preview_id=plan["preview_id"])
        self.assertEqual(self.work(self.start_ordinary())["state"], "done")

    def test_invalid_or_changed_source_never_falls_back_to_copying_a_folder(self):
        self.switch()
        private = self.home / ".ssh"
        private.mkdir()
        for path in ("/", "relative", self.home, self.file, private, self.home / "missing"):
            with self.subTest(path=path):
                self.assertFalse(server.routes_preview(**(self.ordinary | {"project": str(path)}))["allowed"])
        args = self.ordinary | {"project": str(self.folder)}
        plan = server.routes_preview(**args)
        run = self.start_ordinary(**args)
        workspace.git(self.folder, "init")
        with self.assertRaisesRegex(server.ToolError, "Plan changed"):
            server.routes_start(**args, preview_id=plan["preview_id"])
        self.assertEqual(self.work(run)["state"], "failed")
        self.assertEqual(self.started, [])
