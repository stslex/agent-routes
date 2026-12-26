"""Exercise desktop batches without installed clients or user settings."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, grants, jobs, panel, permissions, server, workspace


class BulkAccess(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json")
        )
        self.work = self.repo("work")
        self.personal = self.repo("personal")
        self.settings = config.defaults()
        self.settings.targets["api"] = config.Target(
            kind="hermes", name="API", model="sol", profile="personal"
        )
        self.settings.projects = {self.work: True, self.personal: False}
        self.settings.access = {self.work: ["host-opencode"], self.personal: ["codex"]}
        self.items = {
            "glm": permissions.Recipient(
                "Hermes profile key", "Unknown", "gateway", fingerprint="a" * 64
            ),
            "neon": permissions.Recipient(
                "Antigravity sign-in (system keyring)",
                "Unknown",
                "Google",
                fingerprint="b" * 64,
            ),
            "api": permissions.Recipient(
                "Hermes OpenAI API key",
                "OpenAI API",
                "OpenAI",
                openai_responses=True,
                fingerprint="c" * 64,
            ),
        }
        self.resolve = permissions.resolve
        self.resolver = self.enterContext(
            patch.object(permissions, "resolve", side_effect=lambda k, t: self.items[k])
        )
        self.enterContext(
            patch.object(
                grants.discovery, "which", side_effect=lambda k: shutil.which("git")
            )
        )
        start = self.enterContext(patch.object(jobs, "start"))
        self.addCleanup(start.assert_not_called)
        self.session = grants.Session()
        config.save(self.settings)
        self.pick = {
            "roots": [self.personal, self.work],
            "hosts": ["zcode"],
            "workers": [],
            "mode": "grant",
            "allow_unverified": True,
        }

    def repo(self, name):
        path = self.home / name
        path.mkdir(parents=True)
        workspace.git(path, "init")
        return str(path)

    def preview(self, **kw):
        return self.session.preview(self.settings, self.pick | kw)

    def apply(self, **kw):
        result = self.preview(**kw)
        return self.session.commit(self.settings, result["token"])

    def test_legacy_migration_preserves_pinned_route_without_base_model(self):
        self.settings.targets["glm"].model = ""
        self.settings.routes["work-glm"].member_models["glm"] = "bound"
        config.save(self.settings)
        after = self.apply()
        self.assertEqual(after.policies[self.work].workers.get("glm@bound"), "a" * 64)
        self.assertNotIn("glm", after.policies[self.work].workers)

    def test_bulk_edit_never_persists_temporary_allow_all_access(self):
        self.settings.allow_all = True
        config.save(self.settings)
        after = self.apply()
        self.assertTrue(after.allow_all)
        self.assertEqual(set(after.policies[self.personal].hosts), {"codex", "zcode"})
        self.assertEqual(set(after.policies[self.personal].workers), {"glm", "api"})
        self.assertNotIn("api", after.policies[self.work].workers)

    def test_scan_nested_aliases_and_future_roots(self):
        nested = self.repo("work/nested")
        alias = self.home / "alias"
        alias.symlink_to(self.work)
        (self.home / "bad/.git").mkdir(parents=True)
        before = config.CONFIG.read_bytes()
        scan = grants.scan(str(self.home))
        self.assertEqual(scan["roots"], sorted([nested, self.personal, self.work]))
        self.assertEqual(scan["skipped"], 1)
        self.assertEqual(grants.scan(str(alias))["roots"], sorted([nested, self.work]))
        with self.assertRaises(ValueError):
            self.preview(roots=[str(alias), self.work])
        preview = self.preview(roots=scan["roots"] + [nested], workers=["api"])
        self.assertEqual(preview["changed"], 3)
        new = self.repo("future")
        self.assertEqual(config.CONFIG.read_bytes(), before)
        updated = self.session.commit(self.settings, preview["token"])
        self.assertNotIn(new, updated.projects)
        self.assertEqual(updated.policies[nested].hosts, ["zcode"])
        self.assertEqual(updated.policies[nested].workers, {"api": "c" * 64})
        self.assertFalse(updated.host_allowed(nested, "codex"))

    def test_legacy_effective_grants_and_separate_host_worker_revoke(self):
        after = self.apply()
        self.assertEqual(set(after.policies[self.work].workers), {"glm", "neon"})
        self.assertEqual(set(after.policies[self.personal].workers), {"glm", "api"})
        self.assertEqual(
            set(after.policies[self.work].hosts), {"agy", "codex", "opencode", "zcode"}
        )
        self.assertEqual(self.settings.access, after.access)
        self.settings = after
        self.assertFalse(self.preview(include_restricted=True)["token"])
        revoked = self.apply(mode="revoke", hosts=["codex"], workers=["neon", "api"])
        self.assertTrue(revoked.host_allowed(self.work, "agy"))
        for policy in revoked.policies.values():
            self.assertNotIn("codex", policy.hosts)
            self.assertEqual(set(policy.workers), {"glm"})

    def test_no_op_revoke_leaves_unpinnable_legacy_access_in_place(self):
        self.items["neon"].fingerprint = ""
        plan = self.preview(roots=[self.work], mode="revoke")
        self.assertEqual(plan["changed"], 0)
        self.assertFalse(plan["token"])
        self.assertEqual(config.load(), self.settings)
        revoked = self.apply(
            roots=[self.work], mode="revoke", hosts=[], workers=["neon"]
        )
        self.assertIn(self.work, revoked.policies)
        self.assertTrue(revoked.host_allowed(self.work, "agy"))
        self.assertTrue(
            permissions.denial(revoked, self.work, "neon", self.items["neon"])
        )

    def test_existing_host_and_blocked_worker_do_not_migrate_legacy(self):
        self.items["glm"].issue = "Profile missing."
        plan = self.preview(hosts=["codex"], workers=["glm"])
        self.assertIn("Skipped workers · glm", plan["summary"])
        self.assertIn("Legacy access without a usable pin · glm", plan["summary"])
        self.assertEqual(plan["changed"], 0)
        self.assertFalse(plan["token"])

    def test_strict_edit_retains_inactive_switches(self):
        self.settings.policies[self.work] = config.ProjectPolicy()
        config.save(self.settings)
        after = self.apply(roots=[self.work], include_restricted=True)
        self.assertEqual(after.policies[self.work].hosts, ["zcode"])
        self.assertFalse(after.host_allowed(self.work, "agy"))
        del after.policies[self.work]
        self.assertTrue(after.host_allowed(self.work, "agy"))
        self.assertTrue(after.host_allowed(self.work, "opencode"))

    def test_default_preserves_exceptions_and_never_renews_a_stale_pin(self):
        self.settings.policies[self.work] = config.ProjectPolicy(
            workers={"glm": "d" * 64}
        )
        config.save(self.settings)
        pick = {"roots": [self.work], "workers": ["glm", "api"]}
        self.assertFalse(self.preview(**pick)["token"])
        preview = self.preview(**pick, include_restricted=True)
        self.assertIn("different pin", preview["summary"])
        after = self.session.commit(self.settings, preview["token"])
        self.assertEqual(
            after.policies[self.work].workers, {"glm": "d" * 64, "api": "c" * 64}
        )
        self.assertEqual(after.policies[self.work].hosts, ["zcode"])

    def test_missing_and_unverifiable_identities(self):
        new = self.repo("new")
        pick = {"roots": [new], "hosts": [], "workers": list(self.items)}
        self.items["neon"].fingerprint = ""
        self.items["glm"].issue = "Profile missing."
        preview = self.preview(**pick, allow_unverified=False)
        self.assertFalse(preview["token"])
        self.assertIn("Profile missing", preview["summary"])
        self.assertIn("Cannot pin", preview["summary"])
        after = self.apply(**pick)
        self.assertEqual(set(after.policies[new].workers), {"api"})

    def test_presets_are_local_pins_and_cannot_follow_changed_endpoints(self):
        self.settings = self.apply(workers=["glm"], save_as="work")
        self.settings = self.apply(
            workers=["api"], save_as="personal", include_restricted=True
        )
        self.assertIn(
            "Both Work and Personal", self.preview(workers=["glm", "api"])["summary"]
        )
        self.assertEqual(config.load().grant_groups["work"].workers, {"glm": "a" * 64})
        self.assertNotIn("grant_groups", server.routes_list())
        self.assertNotIn("gateway", config.CONFIG.read_text())
        self.items["glm"].fingerprint = "d" * 64
        with self.assertRaisesRegex(ValueError, "Saved destinations"):
            self.preview(group="work", workers=["glm"])

    def test_gateway_changed_on_disk_after_preview(self):
        profile = grants.discovery.hermes_profile(self.home, "work")
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("""
model: {provider: custom:test, default: GLM}
providers:
  test:
    base_url: "${env:ENDPOINT}"
    key_env: TEST_KEY
""")
        env = profile / ".env"
        env.write_text(
            "ENDPOINT=https://test.example/private-path\nTEST_KEY=synthetic-secret\n"
        )
        self.resolver.side_effect = self.resolve
        plan = self.preview(roots=[self.repo("new")], workers=["glm"], save_as="work")
        self.assertIn("test.example", plan["summary"])
        self.assertNotIn("synthetic-secret", plan["summary"])
        self.assertNotIn("private-path", plan["summary"])
        env.write_text(
            "ENDPOINT=https://test.example/another-path\nTEST_KEY=synthetic-secret\n"
        )
        with self.assertRaisesRegex(ValueError, "destinations changed"):
            self.session.commit(self.settings, plan["token"])
        self.assertEqual(config.load(), self.settings)

    def test_many_roots_one_write_no_worker(self):
        roots = [self.repo(f"group/project-{n}") for n in range(50)]
        pick = {
            "roots": roots,
            "hosts": list(grants.HOSTS),
            "workers": list(self.items),
        }
        with patch.object(config, "save", wraps=config.save) as save:
            after = self.apply(**pick)
            save.assert_called_once()
            self.assertEqual(set(after.policies), set(roots))
            for policy in after.policies.values():
                self.assertEqual(set(policy.hosts), set(grants.HOSTS))
                self.assertEqual(set(policy.workers), set(self.items))
            self.settings = after
            self.assertFalse(self.preview(**pick, include_restricted=True)["token"])
            save.assert_called_once()

    def test_approval_is_local_single_use_and_rechecked_under_lock(self):
        preview = self.preview()
        token = preview["token"]
        with self.assertRaises(ValueError):
            grants.Session().commit(self.settings, token)
        with self.assertRaises(ValueError):
            self.session.commit(self.settings, "wrong")
        before = config.CONFIG.read_bytes()
        self.items["api"] = permissions.Recipient(
            "API", "OpenAI API", "other", fingerprint="f" * 64
        )
        with self.assertRaises(ValueError):
            self.session.commit(self.settings, token)
        self.assertEqual(config.CONFIG.read_bytes(), before)
        token = self.preview()["token"]
        concurrent = self.settings.model_copy(deep=True)
        concurrent.routes["work-mixed"].members.append("api")
        config.save(concurrent)
        with self.assertRaises(ValueError):
            self.session.commit(self.settings, token)
        self.assertEqual(config.load(), concurrent)

    def test_repository_replaced_after_preview(self):
        token = self.preview()["token"]
        Path(self.personal).rename(self.home / "original")
        self.repo("personal")
        with self.assertRaises(ValueError):
            self.session.commit(self.settings, token)
        self.assertEqual(config.load(), self.settings)

    def test_undo_refuses_changed_recipients_or_settings(self):
        token = self.preview()["token"]
        after = self.session.commit(self.settings, token)
        with self.assertRaises(ValueError):
            self.session.commit(after, token)
        self.items["api"].fingerprint = "e" * 64
        with self.assertRaises(ValueError):
            self.session.commit(after, token, undo=True)
        self.items["api"].fingerprint = "c" * 64
        after.tray = not after.tray
        config.save(after)
        with self.assertRaises(ValueError):
            self.session.commit(after, token, undo=True)
        self.assertEqual(config.load(), after)

    def test_panel_fixture_apply_undo_and_session_reload(self):
        engine = panel.Session()
        before = engine.handle({"action": "load"})
        selection = self.pick | {"roots": [self.work], "workers": ["api"]}
        record = engine.handle({"action": "previewGrants", "selection": selection})
        fixture = json.loads(
            (Path(__file__).with_name("fixtures") / "grant-preview.json").read_text()
        )
        self.assertEqual(
            record
            | {
                "token": "test",
                "summary": record["summary"].replace(self.work, "/work"),
            },
            fixture,
        )
        saved = engine.handle({"action": "applyGrants", "token": record["token"]})
        self.assertIn("api", saved["policies"][self.work]["workers"])
        self.assertEqual(
            engine.handle({"action": "undoGrants", "token": record["token"]}), before
        )
        record = engine.handle({"action": "previewGrants", "selection": selection})
        engine.handle({"action": "load"})
        with self.assertRaises(ValueError):
            engine.handle({"action": "applyGrants", "token": record["token"]})

    def test_failure_does_not_partially_save(self):
        before = config.CONFIG.read_bytes()
        token = self.preview()["token"]
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.session.commit(self.settings, token)
        self.assertEqual(config.CONFIG.read_bytes(), before)
