"""Portable preset contract with local catalogs, no provider calls or real skills."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, discovery, jobs, panel, presets, relay, server

FIXTURES = Path(__file__).with_name("fixtures")
TEXT = (FIXTURES / "portable-route.json").read_text()
KEY = "review-mixed"
MEMBERS = ["glm", "neon"]


class PresetTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json")
        )
        self.settings = config.defaults()
        self.settings.projects[str(self.home)] = False
        self.settings.policies[str(self.home)] = config.ProjectPolicy(hosts=["codex"])
        self.settings.targets["glm"].profile = "private-profile"
        config.save(self.settings)
        self.session = panel.Session()
        self.session.handle({"action": "load"})

    def test_preview_fixture_does_not_write_or_guess_bindings(self):
        before = config.CONFIG.read_bytes()
        reply = self.session.handle(
            {"action": "previewPreset", "text": TEXT, "bindings": []}
        )
        self.assertEqual(
            reply, json.loads((FIXTURES / "portable-preview.json").read_text())
        )
        self.assertEqual(config.CONFIG.read_bytes(), before)
        self.assertEqual(list(self.home.iterdir()), [config.CONFIG])

    def test_many_roles_can_share_one_slot(self):
        members = [f"member-{i}" for i in range(512)]
        for key in members:
            self.settings.targets[key] = self.settings.targets["glm"].model_copy()
        self.settings.routes[KEY] = config.Route(name="Team", members=members, limit=1)
        text = presets.export(self.settings, KEY)
        self.assertGreater(len(text), 65536)
        del self.settings.routes[KEY]
        config.save(self.settings)
        restored = presets.apply(self.settings, text, members).routes[KEY]
        self.assertEqual(restored.members, members)
        self.assertEqual(restored.limit, 1)

    def test_linux_mac_linux_round_trip_and_local_rename(self):
        original = json.loads(TEXT)
        # Simulate the Mac panel with unrelated local integration names, including a rename.
        for old, new in zip(MEMBERS, ["local-a", "local-b"], strict=True):
            self.session.handle(
                {
                    "action": "save",
                    "edit": {
                        "group": "targets",
                        "operation": "edit",
                        "key": new,
                        "original": old,
                        "data": self.settings.targets[old].model_dump(),
                    },
                }
            )
        catalog = self.session.handle(
            {"action": "importPreset", "text": TEXT, "bindings": ["local-a", "local-b"]}
        )
        route = catalog["routes"][KEY]
        self.assertFalse(route["enabled"])
        self.assertEqual(route["members"], ["local-a", "local-b"])
        self.assertFalse((self.home / ".agents/skills" / KEY).exists())
        self.session.handle(
            {
                "action": "save",
                "edit": {
                    "group": "targets",
                    "operation": "edit",
                    "key": "other",
                    "original": "local-b",
                    "data": catalog["targets"]["local-b"],
                },
            }
        )
        result = self.session.handle({"action": "exportPreset", "key": KEY})
        self.assertEqual(json.loads(result), original)
        self.assertEqual(config.load().routes[KEY].members, ["local-a", "other"])
        config.save(self.settings)
        back = presets.apply(self.settings, result, MEMBERS)
        self.assertEqual(json.loads(presets.export(back, KEY)), original)
        self.assertEqual(back.targets, self.settings.targets)
        self.assertEqual(back.policies, self.settings.policies)
        self.assertEqual(back.projects, self.settings.projects)
        self.assertEqual(back.access, self.settings.access)

    def test_export_is_allowlisted_for_legacy_and_repeated_roles(self):
        route = self.settings.routes["work-mixed"]
        route.name = "Confidential"
        for focus in ({}, {"glm": "testing", "neon": "testing"}):
            route.review_roles = focus
            text = presets.export(self.settings, "work-mixed")
            data = json.loads(text)
            self.assertEqual(set(data), set(json.loads(TEXT)))
            for local in (
                "private-profile",
                "Confidential",
                "glm",
                "neon",
                str(self.home),
                "codex",
            ):
                self.assertNotIn(local, text)
            self.assertEqual(
                [s["role"] for s in data["roles"]], [focus.get(k) for k in MEMBERS]
            )
            self.assertEqual(data["roles"][0]["effort"]["review"], "max")
            self.assertEqual(data["roles"][1]["effort"]["implement"], "xhigh")

    def test_notes_round_trip_as_plain_data_without_reaching_the_host(self):
        notes = "  <b>Operator only</b>\r\nПример\n"
        text = json.dumps(dict(json.loads(TEXT), public_instructions=notes))
        loaded = presets.apply(self.settings, text, MEMBERS)
        self.assertEqual(
            json.loads(presets.export(loaded, KEY))["public_instructions"], notes
        )
        self.assertIn(notes, presets.preview(self.settings, text, MEMBERS)["summary"])
        listed = server.routes_list()["routes"][KEY]
        self.assertNotIn("public_instructions", listed)
        self.assertEqual(listed["members"], MEMBERS)

    def test_import_never_generates_skills_or_bypasses_permissions(self):
        loaded = presets.apply(self.settings, TEXT, MEMBERS)
        self.assertFalse((self.home / ".agents").exists())
        self.assertEqual(config.load(), loaded)
        task = jobs.Task(goal="check")
        with self.assertRaisesRegex(ValueError, "disabled"):
            jobs.plan(loaded, self.home, KEY, "review", [task])
        loaded.routes[KEY].enabled = True
        with self.assertRaisesRegex(ValueError, "disabled"):
            jobs.plan(loaded, self.home, KEY, "review", [task])

    def test_effort_overrides_apply_to_all_phases_and_future_review_only_here(self):
        loaded = presets.apply(self.settings, TEXT, MEMBERS)
        loaded.routes[KEY].enabled = True
        loaded.policies.clear()
        loaded.projects[str(self.home)] = True
        (self.home / ".git").mkdir()
        tasks = [jobs.Task(goal="check", paths=[name]) for name in MEMBERS]
        with patch.object(jobs.sandbox, "backend"):
            view = jobs.preview(KEY, str(self.home), "implement", tasks, catalog=loaded)
        self.assertEqual([w["effort"] for w in view["reviewers"]], ["high", "xhigh"])
        for phase in ("implement", "investigate", "review"):
            work = (
                tasks
                if phase == "implement"
                else [jobs.Task(goal="check")] * (1 if phase == "review" else 2)
            )
            specs = jobs.plan(loaded, self.home, KEY, phase, work)
            self.assertEqual(
                [s["level"] for s in specs],
                [slot["effort"][phase] for slot in json.loads(TEXT)["roles"]],
            )
        self.assertEqual(
            [s["review_role"] for s in specs], ["correctness", "architecture"]
        )
        other = jobs.plan(loaded, self.home, "work-mixed", "review", work)
        self.assertEqual(other[0]["level"], "max")

    def reject(self, text=TEXT, bindings=MEMBERS, message=""):
        before = config.CONFIG.read_bytes()
        reply = presets.preview(self.settings, text, bindings)
        self.assertFalse(reply["ready"], reply)
        self.assertIn(message, reply["summary"])
        with self.assertRaises(ValueError):
            presets.apply(self.settings, text, bindings)
        self.assertEqual(config.CONFIG.read_bytes(), before)

    def test_reject_incomplete_duplicate_unknown_and_incompatible_bindings(self):
        for bindings in (
            [],
            ["glm"],
            ["glm", ""],
            ["glm", "glm"],
            ["unknown", "glm"],
            [1, 2],
        ):
            with self.subTest(bindings=bindings):
                self.reject(bindings=bindings)
        self.settings.targets["glm"] = config.Target(
            name="Codex", kind="codex", model="model"
        )
        self.reject(TEXT.replace('"medium"', '"max"'), message="xhigh")

    def test_responses_profile_rejects_max_without_loading_keys(self):
        target = self.settings.targets["glm"]
        target.model = "gpt-5.2"
        target.deep = "xhigh"
        profile = discovery.hermes_profile(self.home, target.profile)
        config.write_json(
            profile / "config.yaml",
            {
                "model": {
                    "provider": "openai-api",
                    "api_mode": "codex_responses",
                    "default": target.model,
                    "base_url": relay.OPENAI_API,
                }
            },
        )
        config.save(self.settings)
        with patch.object(relay, "dotenv_values", side_effect=AssertionError):
            self.reject(
                TEXT.replace('"review": "high"', '"review": "max"'), message="xhigh"
            )
            self.assertTrue(presets.preview(self.settings, TEXT, MEMBERS)["ready"])

    def test_incompatible_target_edit_identifies_the_route_and_member(self):
        loaded = presets.apply(
            self.settings, TEXT.replace('"medium"', '"max"'), MEMBERS
        )
        with self.assertRaises(ValueError) as error:
            config.edit_entry(
                loaded,
                "targets",
                "glm",
                "glm",
                {
                    "kind": "codex",
                    "name": "Codex",
                    "model": "model",
                },
            )
        message = error.exception.errors()[0]["msg"]
        self.assertIn(KEY, message)
        self.assertIn("glm", message)
        self.assertIn("xhigh", message)
        self.assertNotIn("input_value", message)

    def test_reject_unknown_fields_versions_and_ambiguous_documents(self):
        for text in (
            "x" * 65537,
            "{",
            "[" * 10000,
            "null",
            TEXT.replace('"limit": 2', '"limit": 2, "limit": 1'),
            TEXT.replace('"role":', '"profile": "local", "role":'),
            TEXT.replace('"implement":', '"endpoint": "remote", "implement":'),
            TEXT.replace('"review": "high"', '"unknown": "high"'),
            *[
                json.dumps(dict(json.loads(TEXT), **change))
                for change in (
                    {"version": 2},
                    {"version": True},
                    {"version": "1"},
                    {"version": 1.0},
                    {"id": "../other"},
                    {"id": " review-mixed "},
                    {"enabled": True},
                    {"access": {}},
                    {"limit": 0},
                    {"limit": 2**31},
                    {"limit": "2"},
                    {"roles": []},
                    {"public_instructions": "a" * 4001},
                )
            ],
        ):
            with self.subTest(text=text[:50]):
                self.reject(text)
        self.reject(
            TEXT.replace('"version":', '"profile": "test", "version":'),
            message="Unknown field",
        )

    def test_conflicts_and_concurrent_changes(self):
        self.reject(TEXT.replace(KEY, "work-mixed"), message="review_mode")
        skill = self.home / ".agents/skills" / KEY
        skill.mkdir(parents=True)
        self.reject(message="local skill")
        skill.rmdir()
        self.assertTrue(presets.preview(self.settings, TEXT, MEMBERS)["ready"])
        changed = config.load()
        changed.tray = False
        config.save(changed)
        with self.assertRaisesRegex(ValueError, "changed"):
            presets.apply(self.settings, TEXT, MEMBERS)
        self.assertEqual(config.load(), changed)

    def test_old_catalog_format_is_preserved_until_needed(self):
        routes = json.loads(config.CONFIG.read_text())["routes"]
        for route in routes.values():
            self.assertNotIn("member_effort", route)
            self.assertNotIn("public_instructions", route)
        loaded = presets.apply(self.settings, TEXT, MEMBERS)
        after = json.loads(config.CONFIG.read_text())["routes"]
        self.assertEqual(after.pop(KEY), loaded.routes[KEY].model_dump())
        self.assertEqual(routes, after)

    def test_legacy_panel_cannot_erase_imported_settings(self):
        loaded = presets.apply(self.settings, TEXT, MEMBERS)
        for field in ("member_effort", "public_instructions"):
            route = loaded.routes[KEY].model_dump()
            del route[field]
            with self.assertRaisesRegex(ValueError, "Update the panel"):
                panel.save(loaded, "routes", KEY, "edit", route)
        self.assertEqual(config.load(), loaded)
