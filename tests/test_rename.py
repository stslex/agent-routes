"""Desktop ID edits use a temporary catalog and skill directory."""

import fcntl
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

from agent_routes import config, history, jobs


class RenameTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.multiple(config, HOME=home, CONFIG=home / "config.json")
        )
        self.skills = home / ".agents/skills"
        self.settings = config.defaults()
        self.settings.projects["/repo"] = False
        self.settings.access["/repo"] = ["codex"]
        self.settings.routes["paused"] = config.Route(
            name="Paused", members=["neon", "glm"], enabled=False
        )
        config.save(self.settings)
        self.route = self.settings.routes["work-neon"].model_dump()
        self.target = self.settings.targets["neon"].model_dump()

    def test_integration_updates_all_positions_without_mutating_source(self):
        self.settings.routes["work-mixed"].review_roles = {"neon": "architecture"}
        updated = config.edit_entry(
            self.settings, "targets", "neon", "astra", dict(self.target, name="Astra")
        )
        self.assertEqual(list(updated.targets), ["glm", "astra"])
        self.assertEqual(updated.targets["astra"].name, "Astra")
        self.assertEqual(updated.routes["work-neon"].members, ["astra"])
        self.assertEqual(updated.routes["work-mixed"].members, ["glm", "astra"])
        self.assertEqual(updated.routes["work-mixed"].review_roles, {"astra": "architecture"})
        self.assertEqual(self.settings.routes["work-mixed"].review_roles, {"neon": "architecture"})
        self.assertEqual(updated.routes["paused"].members, ["astra", "glm"])
        self.assertFalse(updated.routes["paused"].enabled)
        self.assertEqual(updated.projects, {"/repo": False})
        self.assertEqual(updated.access, {"/repo": ["codex"]})
        self.assertEqual(self.settings.routes["paused"].members, ["neon", "glm"])

    def test_invalid_missing_and_duplicate_ids(self):
        before = self.settings.model_dump()
        for group, original, key, data in [
            ("routes", "work-neon", "paused", self.route),
            ("targets", "neon", " glm ", self.target),
            ("routes", "missing", "new", self.route),
            ("targets", "neon", "", self.target),
            ("routes", "work-neon", "../bad", self.route),
            ("routes", "work-neon", "new", dict(self.route, members=["missing"])),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                config.edit_entry(self.settings, group, original, key, data)
        self.assertEqual(self.settings.model_dump(), before)

    def test_first_save_materializes_missing_default_commands(self):
        edited = config.edit_entry(
            self.settings,
            "routes",
            "work-neon",
            "work-neon",
            dict(self.route, name="Review"),
        )
        config.save_catalog(edited, self.settings)
        self.assertTrue((self.skills / "work-neon/SKILL.md").is_file())
        self.assertFalse((self.skills / "paused").exists())

    def test_rename_does_not_rewrite_an_existing_run(self):
        with (
            patch.object(history, "RUNS", config.HOME / "runs"),
            patch.object(jobs.sandbox, "backend"),
            patch.object(jobs, "launch_cli"),
        ):
            run = jobs.start(
                "work-glm", "/repo", "investigate", [jobs.Task(goal="check")]
            )
            old = self.settings.routes["work-glm"].model_dump()
            updated = config.edit_entry(
                self.settings, "routes", "work-glm", "fast", old
            )
            config.save_catalog(updated, self.settings)
            self.assertEqual(history.status(run["id"]), run)
            self.assertEqual(config.load().projects, self.settings.projects)
            self.assertEqual(config.load().access, self.settings.access)

    def test_skill_rename_keeps_unrelated_files(self):
        config.sync_skills(self.settings)
        old = self.skills / "work-neon"
        (old / "notes").write_text("keep")
        unrelated = self.skills / "other/SKILL.md"
        config.atomic(unrelated, (old / "SKILL.md").read_text())
        new = self.skills / "work-neon-astra"
        updated = config.edit_entry(
            self.settings, "routes", old.name, new.name, self.route
        )
        config.save_catalog(updated, self.settings)
        self.assertIn('route="work-neon-astra"', (new / "SKILL.md").read_text())
        self.assertTrue((new / "agents/openai.yaml").is_file())
        self.assertFalse((old / "SKILL.md").exists())
        self.assertFalse((old / "agents/openai.yaml").exists())
        self.assertEqual((old / "notes").read_text(), "keep")
        self.assertTrue(unrelated.is_file())

    def test_failed_catalog_write_restores_old_skill_and_allows_retry(self):
        config.sync_skills(self.settings)
        old = self.skills / "work-neon/SKILL.md"
        before = old.read_bytes()
        updated = config.edit_entry(
            self.settings, "routes", "work-neon", "new", self.route
        )
        with (
            patch.object(config, "save", side_effect=OSError("read only")),
            self.assertRaises(OSError),
        ):
            config.save_catalog(updated, self.settings)
        self.assertEqual(config.load(), self.settings)
        self.assertEqual(old.read_bytes(), before)
        self.assertFalse((self.skills / "new").exists())
        config.save_catalog(updated, self.settings)
        self.assertIn("new", config.load().routes)

    def test_customized_skill_survives_rename_and_explicit_sync(self):
        config.sync_skills()
        old = self.skills / "work-neon/SKILL.md"
        source = old.read_bytes()
        new = config.edit_entry(self.settings, "routes", "work-neon", "new", self.route)
        for addition in (b"\nMy instructions\n", b"\xff"):
            old.write_bytes(source + addition)
            with self.assertRaisesRegex(ValueError, "edited skill"):
                config.save_catalog(new, self.settings)
            with self.assertRaisesRegex(ValueError, "edited skill"):
                config.sync_skills()
            self.assertEqual(config.load(), self.settings)
            self.assertEqual(old.read_bytes(), source + addition)
            self.assertFalse((self.skills / "new").exists())
        old.write_bytes(source)
        policy = old.parent / "agents/openai.yaml"
        policy.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "edited skill"):
            config.sync_skills()
        self.assertEqual(policy.read_bytes(), b"\xff")

    def test_legacy_template_and_yaml_scalar_ids(self):
        config.sync_skills()
        old = self.skills / "work-neon/SKILL.md"
        old.write_text(old.read_text().replace('name: "work-neon"', "name: work-neon"))
        settings = self.settings
        key = "work-neon"
        for new_key in ("null", "true", "on"):
            updated = config.edit_entry(settings, "routes", key, new_key, self.route)
            config.save_catalog(updated, settings)
            header = (self.skills / new_key / "SKILL.md").read_text().split("---", 2)[1]
            self.assertEqual(yaml.safe_load(header)["name"], new_key)
            self.assertFalse((self.skills / key).exists())
            key, settings = new_key, updated

    def test_upgrade_preview_template_to_compact_without_losing_manual_edits(self):
        skill = self.skills / "work-glm/SKILL.md"
        previous = config._skill_text("work-glm", compact=False)
        config.atomic(skill, previous)
        config.sync_skills()
        self.assertIn("compact=true", skill.read_text())
        self.assertIn("routes_preview", skill.read_text())
        modified = previous + b"\nKeep this note\n"
        config.atomic(skill, modified)
        with self.assertRaisesRegex(ValueError, "edited skill"):
            config.sync_skills()
        self.assertEqual(skill.read_bytes(), modified)

    def test_skill_upgrade_explains_selection_and_preserves_local_edits(self):
        skill = self.skills / "work-glm/SKILL.md"
        config.atomic(skill, config._skill_text("work-glm", follow_up=False))
        config.sync_skills()
        self.assertIn("required follow_up reviewers", skill.read_text())
        config.atomic(skill, config._skill_text("work-glm", queue=False))
        config.sync_skills()
        self.assertIn("Extra workers queue automatically", skill.read_text())
        old = config._skill_text("work-glm", selection=False)
        config.atomic(skill, old)
        config.sync_skills()
        self.assertIn("Omit members for the full team", skill.read_text())
        self.assertIn("competing=true", skill.read_text())
        edited = old + b"\nKeep this note\n"
        config.atomic(skill, edited)
        with self.assertRaisesRegex(ValueError, "edited skill"):
            config.sync_skills()
        self.assertEqual(skill.read_bytes(), edited)

    def test_enabling_allow_all_updates_existing_git_only_instructions(self):
        skill = self.skills / "work-glm/SKILL.md"
        config.atomic(skill, config._skill_text("work-glm", locations=False))
        custom = self.skills / "work-neon/SKILL.md"
        edited = config._skill_text("work-neon") + b"\nKeep this note\n"
        config.atomic(custom, edited)
        updated = self.settings.model_copy(update={"allow_all": True})
        config.save_catalog(updated, self.settings)
        self.assertIn("allow_all=true", skill.read_text())
        self.assertIn('project=""', skill.read_text())
        self.assertEqual(custom.read_bytes(), edited)
        with self.assertRaisesRegex(ValueError, "edited skill"):
            config.sync_skills()
        config.save_catalog(self.settings, updated)
        self.assertFalse(config.load().allow_all)

    def test_revoking_allow_all_works_even_with_a_broken_command(self):
        updated = self.settings.model_copy(update={"allow_all": True})
        config.save_catalog(updated, self.settings)
        skill = self.skills / "work-glm/SKILL.md"
        skill.unlink()
        self.assertTrue((skill.parent / "agents/openai.yaml").is_file())
        config.save_catalog(self.settings, updated)
        self.assertFalse(config.load().allow_all)
        self.assertFalse(skill.exists())

    def test_manual_policy_upgrades_compact_skill_and_protects_manual_edits(self):
        skill = self.skills / "work-glm/SKILL.md"
        old = config._skill_text("work-glm", policy=False)
        config.atomic(skill, old)
        updated = self.settings.model_copy(deep=True)
        updated.routes["work-glm"].review_policy = "manual"
        config.save_catalog(updated, self.settings)
        self.assertIn("review_policy", skill.read_text())
        self.assertIn("only if the user requests it", skill.read_text())
        self.assertNotIn("run relevant tests and start phase=review", skill.read_text())
        custom = old + b"\nKeep this note\n"
        config.atomic(skill, custom)
        with self.assertRaisesRegex(ValueError, "edited skill"):
            config.save_catalog(self.settings, updated)
        self.assertEqual(skill.read_bytes(), custom)
        self.assertEqual(config.load(), updated)

    def test_failed_enable_leaves_preexisting_empty_directory_usable(self):
        config.sync_skills()
        dest = self.skills / "paused"
        dest.mkdir()
        updated = self.settings.model_copy(deep=True)
        updated.routes["paused"].enabled = True
        with (
            patch.object(config, "save", side_effect=OSError("read only")),
            self.assertRaises(OSError),
        ):
            config.save_catalog(updated, self.settings)
        self.assertEqual(list(dest.iterdir()), [])
        config.save_catalog(updated, self.settings)
        self.assertTrue((dest / "SKILL.md").is_file())

    def test_sync_and_rename_lock_before_read_and_until_save(self):
        load, save = config.load, config.save
        lock = config.CONFIG.parent / ".catalog.lock"

        def assert_locked(function, *args):
            with lock.open("a") as probe, self.assertRaises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return function(*args)

        updated = config.edit_entry(
            self.settings, "routes", "work-neon", "new", self.route
        )
        with (
            patch.object(
                config, "load", side_effect=lambda: assert_locked(load)
            ) as read,
            patch.object(
                config, "save", side_effect=lambda s: assert_locked(save, s)
            ) as write,
        ):
            config.sync_skills()
            read.assert_called_once()
            config.save_catalog(updated, self.settings)
            write.assert_called_once()
        with self.assertRaisesRegex(ValueError, "another process"):
            config.save_catalog(self.settings, self.settings)

    def test_occupied_skill_blocks_rename_before_cleanup(self):
        config.sync_skills(self.settings)
        manual = self.skills / "manual/SKILL.md"
        config.atomic(manual, "user content")
        (self.skills / "alias").symlink_to(manual.parent)
        for key in ("manual", "alias"):
            for enabled in (True, False):
                updated = config.edit_entry(
                    self.settings,
                    "routes",
                    "work-neon",
                    key,
                    dict(self.route, enabled=enabled),
                )
                with self.assertRaises(ValueError):
                    config.save_catalog(updated, self.settings)
                self.assertEqual(manual.read_text(), "user content")
                self.assertTrue((self.skills / "work-neon/SKILL.md").is_file())

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
    def test_bridge_legacy_edit_rename_and_remove_original(self):
        from agent_routes.desktop import Panel

        config.save(self.settings)
        panel = Mock(spec=Panel)
        panel.settings = self.settings
        panel._update_entry = Panel._update_entry
        save = Panel.saveEntry
        self.assertEqual(save(panel, "routes", "work-neon", "edit", self.route), "")
        self.assertTrue(
            save(panel, "routes", "work-glm", "edit", self.route, "work-neon")
        )
        self.assertEqual(config.load(), self.settings)
        self.assertEqual(
            save(panel, "routes", "astra", "edit", self.route, "work-neon"), ""
        )
        self.assertNotIn("work-neon", config.load().routes)
        self.assertIn("astra", config.load().routes)
        self.assertEqual(save(panel, "routes", "work-glm", "remove", {}, "astra"), "")
        self.assertNotIn("astra", config.load().routes)
        self.assertIn("work-glm", config.load().routes)
