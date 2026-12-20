"""Offline launch and revocation tests with disposable provider profiles."""

import asyncio
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    __main__,
    clients,
    config,
    discovery,
    history,
    jobs,
    panel,
    permissions,
    proxy,
    relay,
    server,
)


class PermissionTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(config, HOME=home, CONFIG=home / "routes.json")
        )
        self.enterContext(patch.object(history, "RUNS", home / "runs"))
        self.enterContext(
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=True)
        )
        self.enterContext(patch.object(discovery, "which", return_value="/mock/client"))
        self.enterContext(patch.object(jobs, "launch_cli"))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        self.root = str(home / "project")
        (home / "project/.git").mkdir(parents=True)
        self.profile = discovery.hermes_profile(home, "work")
        self.profile.mkdir(parents=True)
        (self.profile / "config.yaml").write_text("""
model: {provider: custom:test, default: GLM}
providers:
  test:
    base_url: "${env:ENDPOINT}"
    key_env: TEST_KEY
""")
        self.endpoint("v1")
        self.settings = config.defaults()
        self.settings.projects[self.root] = True
        self.settings.tray = False
        self.args = (
            "work-mixed",
            self.root,
            "review",
            [jobs.Task(goal="private goal")],
        )
        self.choices = permissions.recipients(self.settings)
        self.policy = config.ProjectPolicy(
            hosts=["codex"],
            workers={k: v["fingerprint"] for k, v in self.choices.items()},
        )
        self.settings.policies[self.root] = self.policy
        config.save(self.settings)

    def endpoint(self, path):
        (self.profile / ".env").write_text(
            f"ENDPOINT=https://private.example/{path}\nTEST_KEY=secret-value\n"
        )

    def start(self):
        plan = server.routes_preview(*self.args)
        self.assertTrue(plan["allowed"], plan)
        return server.routes_start(*self.args, preview_id=plan["preview_id"])["id"]

    def test_preview_local_and_redacted(self):
        with (
            patch.object(jobs.workspace, "prepare") as copy,
            patch("subprocess.run") as process,
        ):
            plan = server.routes_preview(*self.args)
            copy.assert_not_called()
            process.assert_not_called()
        self.assertFalse(history.RUNS.exists())
        self.assertEqual(plan["count"], 2)
        self.assertEqual([w["effort"] for w in plan["workers"]], ["max", "xhigh"])
        self.assertEqual(plan["workers"][0]["budget"], "Unknown")
        self.assertIn("untracked", plan["read_scope"])
        self.assertIn("diff", plan["read_scope"])
        self.assertIn("private.example", self.choices["glm"]["label"])
        for secret in ("private.example", "secret-value", "private goal"):
            self.assertNotIn(secret, json.dumps(plan))
        self.assertNotIn("policies", server.routes_list())
        self.assertEqual(server.routes_list()["restricted_projects"], [self.root])
        desktop = panel.Session().handle(
            {
                "action": "preview",
                "route": "work-mixed",
                "project": self.root,
                "phase": "review",
                "host": "codex",
            }
        )
        self.assertTrue(desktop["allowed"])
        self.assertIn("GLM", desktop["summary"])
        self.assertIn("private.example", desktop["summary"])

    def test_mac_preview_rejects_changed_hermes_skill_access(self):
        with patch.object(sys, "platform", "darwin"):
            self.settings.policies.clear()
            config.save(self.settings)
            args = ("work-glm", self.root, "review", [jobs.Task(goal="check")])
            os.environ["AGENT_ROUTES_NO_PROFILE_SKILLS"] = "1"
            isolated = server.routes_preview(*args)
            self.assertTrue(isolated["allowed"], isolated)
            del os.environ["AGENT_ROUTES_NO_PROFILE_SKILLS"]
            with self.assertRaisesRegex(permissions.PlanError, "Plan changed"):
                jobs.start(*args, preview_id=isolated["preview_id"])

    def test_select_one_reviewer_checks_only_the_requested_grant_and_login(self):
        route = self.settings.routes["work-mixed"]
        route.review_mode = "specialized"
        route.review_roles = {"neon": "testing"}
        route.member_effort = {"neon": {"review": "medium"}}
        del self.policy.workers["glm"]
        config.save(self.settings)
        original = config.CONFIG.read_bytes()
        self.assertFalse(server.routes_preview(*self.args)["allowed"])
        self.assertFalse(server.routes_preview(*self.args, members=["glm"])["allowed"])
        with patch.object(permissions, "resolve", wraps=permissions.resolve) as resolve:
            plan = server.routes_preview(*self.args, members=["neon"])
            self.assertTrue(plan["allowed"], plan)
            self.assertEqual(plan["count"], 1)
            self.assertEqual(plan["workers"][0]["review_role"], "testing")
            self.assertEqual(plan["workers"][0]["effort"], "medium")
            run = server.routes_start(*self.args, members=["neon"], preview_id=plan["preview_id"])
            self.assertEqual(run["members"], ["neon"])
            self.assertEqual(run["count"], 1)
            worker, = jobs._prepare_group(run, [jobs.directory(run["id"], 1)])
            self.assertEqual(worker["spec"]["integration"], "neon")
            self.assertEqual([c.args[0] for c in resolve.call_args_list], ["neon"] * 3)
        self.assertEqual(config.CONFIG.read_bytes(), original)

    def test_selection_rejects_nonmembers_duplicates_and_missing_or_changed_preview(self):
        self.settings.policies.clear()
        config.save(self.settings)
        for invalid in ([], ["glm", "glm"], ["missing"]):
            self.assertFalse(server.routes_preview(*self.args, members=invalid)["allowed"])
        self.assertFalse(server.routes_preview("work-glm", *self.args[1:], members=["neon"])["allowed"])
        with self.assertRaisesRegex(server.ToolError, "preview_id"):
            server.routes_start(*self.args, members=["glm"])
        for selected, changed in ((["glm"], ["neon"]), (["glm"], None),
                                  (["glm", "neon"], None), (["glm", "neon"], ["neon", "glm"])):
            plan = server.routes_preview(*self.args, members=selected)
            self.assertTrue(plan["allowed"], plan)
            with self.assertRaisesRegex(server.ToolError, "Plan changed"):
                server.routes_start(*self.args, members=changed, preview_id=plan["preview_id"])
        self.assertFalse(history.RUNS.exists())

    def test_selected_implementation_preserves_followup_and_rechecks_after_enqueue(self):
        args = ("work-mixed", self.root, "implement", [jobs.Task(goal="edit", paths=["one"])])
        plan = server.routes_preview(*args, members=["glm"])
        self.assertEqual([r["integration"] for r in plan["reviewers"]], ["glm", "neon"])
        self.assertEqual(plan["review_policy"], "always")
        run = server.routes_start(*args, members=["glm"], preview_id=plan["preview_id"])
        self.assertEqual(run["reviewers"], plan["reviewers"])
        self.assertEqual(run["count"], 1)
        del self.policy.workers["glm"]
        config.save(self.settings)
        with self.assertRaisesRegex(permissions.PlanError, "disabled"):
            jobs._prepare_group(run, [jobs.directory(run["id"], 1)])

    def test_selected_implementation_warns_about_denied_required_reviewer_without_dispatch(self):
        del self.policy.workers["neon"]
        config.save(self.settings)
        task = jobs.Task(goal="private goal", paths=["one"])
        args = ("work-mixed", self.root, "implement", [task])
        with patch.object(jobs.workspace, "prepare") as stage, patch("subprocess.run") as process:
            plan = server.routes_preview(*args, members=["glm"])
            desktop = panel.preview(self.root, "work-mixed", "codex", "implement", members=["glm"])
            argv = ["agent-routes", "preview", "work-mixed", "--project", self.root, "--member", "glm"]
            with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
                __main__.main()
            stage.assert_not_called()
            process.assert_not_called()
        self.assertTrue(plan["allowed"])
        self.assertEqual(plan["count"], 1)
        future = plan["follow_up"]
        self.assertTrue(future["required"])
        self.assertEqual(future["count"], 2)
        self.assertEqual([r["blocked"] for r in future["reviewers"]], [False, True])
        self.assertIn("neon", future["blockers"][0])
        self.assertIn("quota", future["unchecked"])
        self.assertIn("Unknown", future["budgets"])
        self.assertIn("Review blocked", desktop["summary"])
        self.assertEqual(out.getvalue().strip(), desktop["summary"])
        for secret in ("private.example", "secret-value", "private goal"):
            self.assertNotIn(secret, json.dumps(plan))
        self.assertNotIn("follow_up", jobs.preview(*args, host="agy", members=["glm"]))
        self.assertFalse(server.routes_preview(*self.args)["allowed"])
        self.assertTrue(server.routes_preview(*self.args, members=["glm"])["allowed"])
        self.assertFalse(history.RUNS.exists())

    def test_followup_rechecks_changed_recipients_and_skips_optional_logins(self):
        args = ("work-mixed", self.root, "implement", [jobs.Task(goal="edit", paths=["one"])])
        clean = server.routes_preview(*args, members=["glm"])
        self.assertEqual(clean["follow_up"]["blockers"], [])
        self.assertNotIn("follow_up", server.routes_preview(*self.args))
        self.settings.targets["neon"].model = "new-model"
        config.save(self.settings)
        changed = server.routes_preview(*args, members=["glm"])
        self.assertTrue(changed["allowed"])
        self.assertIn("Recipient changed", changed["follow_up"]["blockers"][0])
        self.assertFalse(server.routes_preview(*self.args)["allowed"])
        self.settings.routes["work-mixed"].review_policy = "manual"
        config.save(self.settings)
        with patch.object(permissions, "resolve", wraps=permissions.resolve) as resolve:
            manual = server.routes_preview(*args, members=["glm"])
            self.assertEqual([c.args[0] for c in resolve.call_args_list], ["glm"])
        self.assertEqual(manual["follow_up"], {"required": False, "checked": False, "count": 0})
        self.assertFalse(history.RUNS.exists())

    def test_shared_investigation_only_with_explicit_members(self):
        args = ("work-mixed", self.root, "investigate", [jobs.Task(goal="check")])
        self.assertFalse(server.routes_preview(*args)["allowed"])
        members = ["neon", "glm"]
        plan = server.routes_preview(*args, members=members)
        self.assertTrue(plan["allowed"], plan)
        run = server.routes_start(*args, members=members, preview_id=plan["preview_id"])
        workers = jobs._prepare_group(run, [jobs.directory(run["id"], i) for i in (1, 2)])
        self.assertEqual([w["spec"]["integration"] for w in workers], members)
        self.assertEqual([w["spec"]["task"]["goal"] for w in workers], ["check", "check"])
        self.assertTrue(all(not w["spec"]["task"]["paths"] for w in workers))

    def test_assignments_and_plan_changes(self):
        task = jobs.Task(goal="fix", paths=["src"])
        args = ("work-mixed", self.root, "implement")
        blocked = server.routes_preview(*args, [task, task])
        self.assertIn("Overlapping", blocked["blockers"][0])
        self.assertEqual(blocked["review_policy"], "always")
        self.assertEqual(blocked["review_mode"], "independent")
        self.assertIn("After implementation", blocked["review"])
        self.assertEqual(len(blocked["reviewers"]), 2)
        self.assertIsNone(blocked["preview_id"])
        denied = jobs.preview(*args, [task, task], host="agy")
        self.assertFalse(denied["allowed"])
        self.assertEqual(denied["review"], "Review plan unavailable")
        self.assertNotIn("reviewers", denied)
        plan = server.routes_preview(*args, [task], competing=True)
        self.assertEqual(plan["workers"][0]["paths"], ["src"])
        self.assertEqual(plan["workers"][0]["effort"], "high")
        with self.assertRaisesRegex(server.ToolError, "preview_id"):
            server.routes_start(*self.args)
        with self.assertRaisesRegex(server.ToolError, "changed"):
            server.routes_start(*self.args, preview_id=plan["preview_id"])
        old = server.routes_preview(*self.args)
        self.settings.targets["glm"].deep = "low"
        config.save(self.settings)
        with self.assertRaisesRegex(server.ToolError, "integrations or effort"):
            server.routes_start(*self.args, preview_id=old["preview_id"])
        self.assertFalse(history.RUNS.exists())

    def test_preview_pins_manual_review_plan_across_both_launch_checks(self):
        route = self.settings.routes["work-mixed"]
        route.review_mode = "specialized"
        route.review_roles = {"glm": "testing"}
        self.settings.targets["glm"].phase_effort = {"implement": "low", "review": "medium"}
        config.save(self.settings)
        task = jobs.Task(goal="edit", paths=["file"])
        args = ("work-mixed", self.root, "implement", [task])
        first = server.routes_preview(*args, competing=True)
        self.assertEqual(first["review_policy"], "always")
        self.assertTrue(first["preview_id"])
        route.public_instructions = "Operator note"
        config.save(self.settings)
        self.assertEqual(server.routes_preview(*args, competing=True)["preview_id"], first["preview_id"])
        route.review_policy = "manual"
        config.save(self.settings)
        with self.assertRaisesRegex(server.ToolError, "review settings"):
            server.routes_start(*args, competing=True, preview_id=first["preview_id"])
        plan = server.routes_preview(*args, competing=True)
        self.assertEqual(plan["review_policy"], "manual")
        self.assertEqual(plan["review_mode"], "specialized")
        self.assertEqual(plan["reviewers"], [
            {"integration": "glm", "review_role": "testing", "effort": "medium"},
            {"integration": "neon", "review_role": None, "effort": "xhigh"},
        ])
        self.assertEqual(plan["workers"][0]["effort"], "low")
        self.assertIsNone(plan["workers"][0]["review_role"])
        run = server.routes_start(*args, competing=True, preview_id=plan["preview_id"])
        self.assertEqual(run["reviewers"], plan["reviewers"])
        self.assertEqual(run["review_policy"], "manual")
        self.assertEqual(jobs.launch_cli.call_count, 1)
        explicit = server.routes_preview(*self.args)
        self.assertTrue(explicit["allowed"])
        self.assertEqual(explicit["workers"][0]["review_role"], "testing")
        summary = panel.preview(self.root, "work-mixed", "codex", "implement")["summary"]
        for value in ("Only on request", "specialized", "testing", "medium", "full filtered diff"):
            self.assertIn(value, summary)
        key = self.start()
        route.review_roles["glm"] = "security"
        config.save(self.settings)
        with self.assertRaisesRegex(server.ToolError, "review settings"):
            server.routes_start(*self.args, preview_id=explicit["preview_id"])
        with self.assertRaisesRegex(permissions.PlanError, "review settings"):
            jobs._prepare_group(jobs.status(key), [jobs.directory(key, i) for i in (1, 2)])
        route.review_roles["glm"] = "testing"
        self.settings.targets["glm"].phase_effort["review"] = "high"
        config.save(self.settings)
        with self.assertRaisesRegex(server.ToolError, "effort"):
            server.routes_start(*args, competing=True, preview_id=plan["preview_id"])

    def test_changed_url_in_profile_and_new_profile_need_approval(self):
        old = server.routes_preview(*self.args)
        self.endpoint("v2")
        self.assertNotEqual(
            self.choices["glm"]["label"],
            permissions.recipients(self.settings)["glm"]["label"],
        )
        changed = server.routes_preview(*self.args)
        self.assertFalse(changed["allowed"])
        self.assertIsNone(changed["preview_id"])
        self.assertIn("glm · Recipient changed", changed["blockers"][0])
        with self.assertRaisesRegex(server.ToolError, "changed"):
            server.routes_start(*self.args, preview_id=old["preview_id"])
        self.endpoint("v1")
        self.settings.targets["second"] = self.settings.targets["glm"].model_copy()
        self.settings.routes["work-mixed"].members[0] = "second"
        config.save(self.settings)
        self.assertIn("disabled", server.routes_preview(*self.args)["blockers"][0])
        self.assertFalse(history.RUNS.exists())

    def test_recheck_all_after_snapshot(self):
        run = self.start()
        folder = jobs.directory(run)
        for path in folder.rglob("*.json"):
            self.assertNotIn("secret-value", path.read_text())

        def snapshot(*args):
            self.endpoint("v2")
            return "commit"

        with (
            patch.object(jobs.workspace, "prepare", snapshot),
            patch.object(jobs, "execute") as launch,
        ):
            asyncio.run(jobs.work(run))
            launch.assert_not_called()
        for worker in jobs.status(run)["workers"]:
            self.assertEqual(worker["state"], "failed")
            self.assertIn("Recipient changed", worker["error"])

    def test_approved_endpoint_is_used_after_preparation(self):
        run = self.start()
        info = history.read_json(jobs.directory(run) / "run.json")
        workers = jobs._prepare_group(info, [jobs.directory(run, i) for i in (1, 2)])
        self.endpoint("v2")
        self.assertEqual(workers[0]["credentials"][0].path, "/v1")

    def test_host_revocation_and_removal_cover_old_runs(self):
        run = self.start()
        self.policy.hosts = ["agy"]
        config.save(self.settings)
        with patch.object(server, "host", "agy"), self.assertRaises(ValueError):
            server.routes_status(run)
        for remove in (False, True):
            if remove:
                self.settings.projects.clear()
                self.settings.policies.clear()
                config.save(self.settings)
            self.assertEqual(server.routes_status()["runs"], [])
            self.assertEqual(server.routes_list()["projects"], {})
            self.assertFalse(server.routes_preview(*self.args)["allowed"])
            for call, args in (
                (server.routes_status, (run,)),
                (server.routes_result, (run, 1)),
                (server.routes_cancel, (run,)),
                (server.routes_propose_skill, (run, 1, "slug", "a", "b")),
                (asyncio.run, (server.routes_events(run),)),
            ):
                with self.assertRaisesRegex(ValueError, "Unknown run"):
                    call(*args)

    def test_project_editor_and_rename(self):
        renamed = config.edit_entry(
            self.settings,
            "targets",
            "glm",
            "renamed",
            self.settings.targets["glm"].model_dump(),
        )
        self.assertEqual(list(renamed.policies[self.root].workers), ["neon"])
        value = {"allow": True, "access": ["codex"], "policy": {}}
        restricted = panel.save(self.settings, "projects", self.root, "edit", value)
        self.assertFalse(restricted.host_allowed(self.root, "codex"))
        self.assertFalse(restricted.allows(self.root, "hermes"))
        legacy = panel.save(
            restricted, "projects", self.root, "edit", dict(value, policy=None)
        )
        self.assertTrue(legacy.allows(self.root, "hermes"))
        self.assertTrue(legacy.host_allowed(self.root, "codex"))
        removed = panel.save(legacy, "projects", self.root, "remove", {})
        self.assertFalse(removed.host_allowed(self.root, "codex"))

    def test_codex_login_identity(self):
        target = config.Target(kind="codex", name="Codex", model="demo")
        auth = clients.codex_home() / "auth.json"
        config.write_json(auth, {"OPENAI_API_KEY": "private"})
        api = permissions.resolve("test", target)
        self.assertEqual(api.budget, "OpenAI API")
        config.write_json(
            auth, {"tokens": {"access_token": "private", "account_id": "account"}}
        )
        login = permissions.resolve("test", target)
        self.assertEqual(login.auth, "ChatGPT login")
        self.assertNotEqual(api.fingerprint, login.fingerprint)
        self.assertIsNone(login.credentials)
        prepared = permissions.resolve("test", target, prepare=True)
        self.assertNotIn("private", repr(prepared))
        config.write_json(auth, {"OPENAI_API_KEY": "replacement"})
        self.assertEqual(
            json.loads(prepared.credentials)["tokens"]["account_id"], "account"
        )
        original = auth.rename(auth.with_suffix(".original"))
        auth.symlink_to(original)
        self.assertFalse(permissions.resolve("test", target, prepare=True).fingerprint)
        with (
            patch.object(sys, "platform", "darwin"),
            patch.dict(os.environ, {}, clear=True),
        ):
            result = server.routes_preview(*self.args)
            self.assertIn("GEMINI_API_KEY", str(result["blockers"]))
            choice = permissions.recipients(self.settings)["neon"]
            self.assertTrue(choice["fingerprint"])
            os.environ["GEMINI_API_KEY"] = "mock"
            self.assertEqual(
                choice["fingerprint"],
                permissions.recipients(self.settings)["neon"]["fingerprint"],
            )

    def test_mac_acp_google_preview_does_not_require_or_select_an_api_key(self):
        args = ("work-neon", self.root, "investigate", [jobs.Task(goal="Local check")])
        self.settings.policies.clear()
        config.save(self.settings)
        with (
            patch.object(sys, "platform", "darwin"),
            patch.dict(os.environ, {}, clear=True),
            patch("agent_routes.mac_sandbox.google_paths"),
        ):
            api = server.routes_preview(*args)
            self.assertFalse(api["allowed"])
            self.assertIn("Google login", str(api["blockers"]))
            self.assertFalse(config.load().targets["neon"].google_login)
            self.settings.targets["neon"].google_login = True
            config.save(self.settings)
            google = server.routes_preview(*args)
            self.assertTrue(google["allowed"], google["blockers"])
            self.assertEqual(google["workers"][0]["auth"], "Antigravity Google login")
            self.assertEqual(google["workers"][0]["budget"], "Google account")
            os.environ["GEMINI_API_KEY"] = "unused-fixture"
            self.assertEqual(server.routes_preview(*args), google)
            self.settings.targets["neon"].google_login = False
            config.save(self.settings)
            with self.assertRaises(permissions.PlanError):
                jobs.start(*args, preview_id=google["preview_id"])

    def test_editor_can_pin_known_endpoint_without_host_credentials(self):
        (self.profile / ".env").write_text("ENDPOINT=https://private.example/v1\n")
        choice = permissions.recipients(self.settings)["glm"]
        self.assertEqual(choice["fingerprint"], self.policy.workers["glm"])
        self.assertTrue(choice["issue"])
        self.assertFalse(server.routes_preview(*self.args)["allowed"])
        os.environ["TEST_KEY"] = "host-only"
        self.assertTrue(server.routes_preview(*self.args)["allowed"])
        self.assertIsNone(
            permissions.resolve("glm", self.settings.targets["glm"]).credentials
        )

    def test_unknown_root_does_not_disclose_a_symlink_destination(self):
        link = config.HOME / "alias"
        link.symlink_to(config.HOME / "private")
        for path in (str(link), "/invalid\x00"):
            result = server.routes_preview("work-glm", path, "review", self.args[-1])
            self.assertFalse(result["allowed"])
            self.assertNotIn(str(config.HOME / "private"), json.dumps(result))

    def test_stale_settings_and_orphaned_grants(self):
        self.policy.workers["removed"] = "a" * 64
        choices = permissions.recipients(self.settings, self.root)
        self.assertEqual(choices["removed"]["fingerprint"], "")
        self.assertNotIn("removed", permissions.recipients(self.settings))
        for corrupt in (False, True):
            if corrupt:
                config.CONFIG.write_text("{broken")
            result = panel.preview(
                self.root, "work-glm", "codex", "review", catalog=self.settings
            )
            self.assertFalse(result["allowed"])
            self.assertIn("settings", result["summary"].lower())

    def test_missing_profile_blocks_entire_route(self):
        (self.profile / "config.yaml").unlink()
        plan = server.routes_preview(*self.args)
        self.assertIn("missing", plan["blockers"][0])
        self.assertFalse(plan["allowed"])
        self.assertFalse(history.RUNS.exists())

    def test_default_profile_is_explicit_and_never_used_for_missing_named_profile(self):
        root = config.HOME / ".hermes"
        self.assertEqual(discovery.hermes_profile(config.HOME, "default"), root)
        settings = {"model": {"provider": "openai-api", "api_mode": "codex_responses",
                              "base_url": relay.OPENAI_API + "/", "default": "demo"}}
        config.write_json(root / "config.yaml", settings)
        (root / ".env").write_text("OPENAI_API_KEY=fixture-only\n")
        target = config.Target(name="Demo", kind="hermes", model="demo", profile="default")
        preview = permissions.resolve("demo", target)
        self.assertEqual(preview.budget, "OpenAI API")
        self.assertIsNone(preview.credentials)
        prepared = permissions.resolve("demo", target, prepare=True)
        self.assertIsInstance(prepared.credentials, relay.OpenAIResponses)
        self.assertEqual(prepared.fingerprint, preview.fingerprint)
        self.assertNotIn("fixture-only", repr(prepared))
        for change in ({"profile": "missing"}, {"model": "other"}):
            self.assertTrue(permissions.resolve("demo", target.model_copy(update=change)).issue)
        settings["model"]["base_url"] = "https://other.invalid/v1"
        config.write_json(root / "config.yaml", settings)
        self.assertFalse(permissions.resolve("demo", target, prepare=True).fingerprint)

    def test_responses_proxy_honors_no_proxy_and_rejects_nonlocal_servers(self):
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:8080"
        self.assertEqual(proxy.resolve("default", responses=True), ("127.0.0.1", 8080))
        os.environ["NO_PROXY"] = "api.openai.com"
        self.assertIsNone(proxy.resolve("default", responses=True))
        del os.environ["NO_PROXY"]
        os.environ["HTTPS_PROXY"] = "http://elsewhere.invalid:8080"
        with self.assertRaises(ValueError):
            proxy.resolve("default", responses=True)

    def test_native_openai_uses_openai_grant_and_selected_phase_effort(self):
        root = config.HOME / ".hermes"
        config.write_json(root / "config.yaml", {"model": {
            "provider": "openai-api", "api_mode": "codex_responses",
            "base_url": relay.OPENAI_API, "default": "gpt-5.2",
        }})
        os.environ["OPENAI_API_KEY"] = "fixture"
        self.settings.targets["api"] = config.Target(
            name="API", kind="hermes", profile="default", model="gpt-5.2"
        )
        self.settings.routes["api"] = config.Route(name="API", members=["api"])
        self.settings.policies.clear()
        args = ("api", self.root, "review", [jobs.Task(goal="review")])
        self.assertIn("Codex", jobs.preview(*args, catalog=self.settings)["blockers"][0])
        config.save(self.settings)
        with self.assertRaisesRegex(permissions.PlanError, "Codex"):
            jobs.start(*args)
        self.assertFalse(history.RUNS.exists())
        self.settings.access[self.root] = ["codex"]
        self.assertIn("effort", jobs.preview(*args, catalog=self.settings)["blockers"][0])
        task = jobs.Task(goal="edit", paths=["a.py"])
        self.assertTrue(jobs.preview("api", self.root, "implement", [task], catalog=self.settings)["allowed"])
        self.settings.targets["api"].deep = "high"
        self.assertTrue(jobs.preview(*args, catalog=self.settings)["allowed"])
        self.settings.access.clear()
        pin = permissions.recipients(self.settings)["api"]["fingerprint"]
        self.settings.policies[self.root] = config.ProjectPolicy(hosts=["codex"], workers={"api": pin})
        self.assertTrue(jobs.preview(*args, catalog=self.settings)["allowed"])

    def test_opencode_preview_defers_database_lookup_and_checks_endpoint(self):
        target = config.Target(kind="opencode", name="Test", model="office/test")
        entry = {
            "package": clients.COMPATIBLE,
            "models": {"test": {}},
            "settings": {"baseURL": "https://private.example/v1"},
        }
        config.write_json(clients.opencode_path(), {"providers": {"office": entry}})
        directory = discovery.data_home(config.HOME) / "opencode"
        config.write_json(
            directory / "auth.json", {"other": {"type": "api", "key": "other"}}
        )
        self.assertTrue(permissions.resolve("demo", target).issue)
        (directory / "opencode.db").touch()
        with patch.object(clients, "_key", return_value="secret") as auth:
            dest = permissions.resolve("demo", target)
            self.assertIn("unverified", dest.auth)
            auth.assert_not_called()
            prepared = permissions.resolve("demo", target, prepare=True)
            auth.assert_called_once_with("office")
        self.assertEqual(prepared.fingerprint, dest.fingerprint)
        entry["settings"]["baseURL"] = "https://changed.example/v1"
        config.write_json(clients.opencode_path(), {"providers": {"office": entry}})
        self.assertNotEqual(
            permissions.resolve("demo", target).fingerprint, dest.fingerprint
        )
        os.environ["AGENT_ROUTES_OPENCODE_CA"] = str(config.HOME / "missing")
        self.assertFalse(permissions.resolve("demo", target).fingerprint)
        del os.environ["AGENT_ROUTES_OPENCODE_CA"]
        entry["settings"]["apiKey"] = "$SECRET"
        config.write_json(clients.opencode_path(), {"providers": {"office": entry}})
        self.assertFalse(permissions.resolve("demo", target).fingerprint)

    def test_upgrades_old_generated_skill_only(self):
        path = config.HOME / ".agents/skills/work-glm/SKILL.md"
        config.atomic(path, config._skill_text("work-glm", preview=False))
        config.sync_skills()
        self.assertIn("routes_preview", path.read_text())
        self.assertIn("preview_id", path.read_text())
