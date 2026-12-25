"""Exercise the actual Qt Quick editor and worker detail without user settings."""

import fcntl
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history, jobs, panel


class PreferencesSaveTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(config, HOME=home, CONFIG=home / "config.json"))
        self.project = str(home / "project")
        self.settings = config.defaults()
        self.settings.projects[self.project] = False
        self.settings.access[self.project] = ["opencode"]
        self.settings.policies[self.project] = config.ProjectPolicy(
            hosts=["codex"], workers={"neon": "0" * 64}
        )
        config.save(self.settings)
        self.data = {"name": "Routes", "timeout_minutes": 45, "tray": False}

    def test_allow_all_save_preserves_grants_and_older_preferences_edits(self):
        self.assertFalse(config.load().allow_all)
        enabled = panel.save(
            self.settings, "preferences", "", "edit", {**self.data, "allow_all": True}
        )
        self.assertTrue(config.load().allow_all)

        legacy = panel.save(
            enabled, "preferences", "", "edit", {**self.data, "name": "Renamed"}
        )
        self.assertTrue(config.load().allow_all)
        self.assertEqual(config.load().name, "Renamed")
        self.assertEqual(config.load().timeout_minutes, 45)
        self.assertFalse(config.load().tray)

        disabled = panel.save(
            legacy, "preferences", "", "edit", {**self.data, "allow_all": False}
        )
        self.assertFalse(config.load().allow_all)
        for saved in (enabled, legacy, disabled, config.load()):
            self.assertEqual(saved.projects, self.settings.projects)
            self.assertEqual(saved.access, self.settings.access)
            self.assertEqual(saved.policies, self.settings.policies)

    def test_route_copies_do_not_overwrite_targets_or_duplicate_grants(self):
        draft = {"name": "Copies", "members": ["neon", "neon-2"], "copies": {"neon-2": "neon"}}
        with self.assertRaises(ValueError):
            panel.save(self.settings, "routes", "copies", "add", dict(draft, limit=0))
        with self.assertRaises(ValueError):
            panel.save(self.settings, "routes", "copies", "add", dict(draft, copies={"neon": "glm"}))
        with self.assertRaises(ValueError):
            panel.save(self.settings, "routes", "copies", "add",
                       dict(draft, members=[" glm "], copies={" glm ": "neon"}))
        self.assertEqual(config.load(), self.settings)
        saved = panel.save(self.settings, "routes", "copies", "add", draft)
        self.assertEqual(saved.targets["neon-2"], saved.targets["neon"])
        self.assertEqual(saved.policies, self.settings.policies)
        self.assertNotIn("copies", saved.routes["copies"].model_dump())

    def test_allow_all_save_rejects_non_booleans(self):
        from pydantic import ValidationError

        for value in ("true", "false", 1, 0, None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                panel.save(
                    self.settings, "preferences", "", "edit", {**self.data, "allow_all": value}
                )
        self.assertEqual(config.load(), self.settings)


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
class PanelTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QApplication

        from agent_routes.desktop import Panel

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json"))
        self.enterContext(
            patch.multiple(history, STATE=self.home / "state", RUNS=self.home / "runs")
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "QT_QPA_PLATFORM": "offscreen",
                    "QT_QUICK_BACKEND": "software",
                    "XDG_CONFIG_HOME": str(self.home),
                    "XDG_CACHE_HOME": str(self.home / "cache"),
                },
            )
        )
        settings = config.defaults()
        settings.tray = False
        config.save(settings)
        self.app = QApplication.instance() or QApplication([])
        self.panel = Panel()
        # Normal navigation tests start as a returning user.
        self.panel._appearance.setValue("setupAssistantSeen", True)
        self.panel.show()
        self.addCleanup(self.close_panel)
        self.root = self.panel.view.rootObject()
        self.editor = self.root.findChild(QObject, "editor")
        self.slug = self.editor.findChild(QObject, "slug")
        self.label = self.editor.findChild(QObject, "label")
        self.app.processEvents()

    def test_allow_all_toggle_updates_projects_with_no_saved_projects(self):
        self.click("nav-preferences")
        self.click("library-add")
        toggle = self.find_item("allow-all", self.editor)
        self.assertFalse(toggle.property("checked"))
        self.click_in_form("allow-all")
        self.assertTrue(toggle.property("checked"))
        self.assertFalse(config.load().allow_all)
        self.click("editor-save")
        self.assertTrue(config.load().allow_all)
        self.assertEqual(self.find_item("library-value-preferences-allow_all").property("text"), "On")

        self.click("nav-projects")
        self.assertEqual(config.load().projects, {})
        intro = self.find_item("library-intro")
        self.assertTrue(intro.isVisible())
        self.assertIn("Allow all is on.", intro.property("text"))

        self.click("nav-preferences")
        self.click("library-add")
        self.assertTrue(toggle.property("checked"))
        self.click_in_form("allow-all")
        self.click("editor-save")
        self.assertFalse(config.load().allow_all)
        self.click("nav-projects")
        self.assertIn("Register the exact Git root", intro.property("text"))

    def test_model_picker_reuses_listing_and_tracks_palette(self):
        from PySide6.QtCore import QObject, Qt
        from PySide6.QtTest import QTest

        from agent_routes import models

        config.write_json(self.home / "cache/ryoku/colors.json", {
            "surface": "#16191f", "surfaceContainerLowest": "#101215", "onSurface": "#eceef1",
            "primary": "#a2c6fc", "onPrimary": "#0a2850",
        })
        with patch("agent_routes.desktop.sys.platform", "linux"):
            self.panel.refresh_colors()
        self.panel.settings.targets["tester"] = config.Target(name="Saved", kind="codex", model="two")
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.setProperty("page", 2)
        self.root.edit("tester")
        rows = [models._choice(key, "listing") for key in ("one", "two")]
        with patch.object(models, "_codex", return_value=rows) as probe:
            self.editor.requestModelRefresh()
            for _ in range(100):
                if not self.editor.property("modelsLoading"):
                    break
                QTest.qWait(20)
            self.root.edit("tester")
            QTest.qWait(300)
            picker = self.editor.findChild(QObject, "model-picker")
            self.assertEqual(picker.property("selectedId"), "two")
            self.assertEqual(picker.property("count"), 2)
            self.assertIn("Cached", self.editor.property("modelReason"))
            self.assertEqual(self.find_item("model-picker-two", picker).property("contentItem").property("color").name(), "#eceef1")
            self.assertEqual(picker.property("background").property("color").name(), "#101215")
            picker.forceActiveFocus()
            QTest.keyClick(self.panel.view, Qt.Key_Home)
            self.assertEqual(picker.property("selectedId"), "one")
            probe.assert_awaited_once()

    def test_optional_model_and_host_choice_round_trip(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        self.panel.resize(870, 540)
        self.click("nav-targets")
        self.root.edit("")
        self.click_in_form("client-Codex")
        self.slug.setProperty("text", "later")
        self.label.setProperty("text", "Later")
        self.assertEqual(self.find_item("model", self.editor).property("text"), "")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.assertEqual(config.load().targets["later"].model, "")
        self.root.edit("glm")
        self.click_in_form("clear-model")
        self.assertTrue(self.find_item("unbound-model-note").isVisible())
        self.click_in_form("integration-host-choice")
        self.assertFalse(self.find_item("effort-implement").isVisible())
        self.assertTrue(self.find_item("refresh-models").isVisible())
        self.editor.setProperty("codexLogin", True)
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        target = config.load().targets["glm"]
        self.assertEqual(target.model, "")
        self.assertTrue(target.host_choice)
        self.assertTrue(target.codex_login)
        self.assertEqual(target.level("review"), "xhigh")
        self.click("nav-routes")
        self.root.edit("work-mixed")
        self.click_in_form("route-inspect-glm")
        self.assertFalse(self.find_item("route-effort-glm").isVisible())
        self.editor.setMemberModel("glm", "fixed")
        self.editor.setMemberEffort("glm", "review", "medium")
        self.assertTrue(self.find_item("route-effort-glm").isVisible())
        self.click_in_form("route-inspect-neon")
        self.assertIsNone(self.find_item("route-inspector-glm"))
        self.click_in_form("route-host-choice")
        self.assertIsNone(self.find_item("route-inspector-neon"))
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        route = config.load().routes["work-mixed"]
        self.assertTrue(route.host_choice)
        self.assertEqual(route.member_models, {"glm": "fixed"})
        self.assertEqual(route.member_effort, {"glm": {"review": "medium"}})
        self.root.edit("work-mixed")
        self.assertTrue(self.editor.property("routeHostChoice"))
        self.find_item("route-host-choice").forceActiveFocus()
        QTest.keyClick(self.panel.view, Qt.Key_Space)
        self.assertFalse(self.editor.property("routeHostChoice"))
        self.click_in_form("route-inspect-glm")
        self.assertEqual(self.find_item("route-level-glm-review").property("displayText"), "medium")
        self.editor.commit(False)
        self.assertFalse(config.load().routes["work-mixed"].host_choice)

    def test_route_model_rows_visible_add_inherit_and_persist(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from agent_routes import models

        self.panel.resize(1020, 795)
        for key in ("alpha", "beta"):
            self.panel.settings.targets[key] = config.Target(name=key, kind="codex", model="model-" + key)
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        with patch.object(models, "_codex", return_value=[models._choice("fresh", "listing")]) as probe:
            self.root.setProperty("page", 2)
            QTest.qWait(70)
            self.assertIn("model-beta", self.find_item("library-models-alpha").property("text"))
            self.root.edit("alpha")
            self.click_in_form("model-picker-model-beta")
            self.assertEqual(self.find_item("model-picker").property("selectedId"), "model-beta")
            self.editor.setProperty("shown", False)
            QTest.qWait(260)
            self.click("nav-routes")
            self.root.edit("work-mixed")
            QTest.qWait(100)
            probe.assert_not_awaited()
            self.click_in_form("member-toggle-alpha")
            for _ in range(100):
                if not self.qml_value(self.root, "refreshing"):
                    break
                QTest.qWait(20)
            probe.assert_awaited_once()
            for key in ("alpha", "beta"):
                choices = self.qml_value(self.root, "listings")[key]["choices"]
                self.assertIn("fresh", [row["id"] for row in choices])
            self.click_in_form("route-inspect-alpha")
            picker = self.find_item("route-model-alpha")
            picker.forceActiveFocus()
            QTest.keyClick(self.panel.view, Qt.Key_End)
            self.app.processEvents()
            self.assertEqual(self.qml_value(self.editor, "memberModels"), {"alpha": "model-beta"})
            self.assertEqual(self.qml_value(self.editor, "members")[-1], "alpha")
            level = self.find_item("route-level-alpha-review", self.editor)
            self.assertEqual(level.property("displayText"), "Use xhigh")
            self.editor.commit(False)
            self.assertEqual(self.editor.property("issue"), "")
            saved = config.load()
            self.assertEqual(saved.routes["work-mixed"].member_models, {"alpha": "model-beta"})
            self.assertEqual(saved.targets["alpha"].model, "model-alpha")
            self.root.edit("work-mixed")
            self.click_in_form("route-inspect-alpha")
            self.find_item("route-model-alpha").forceActiveFocus()
            QTest.keyClick(self.panel.view, Qt.Key_Home)
            self.app.processEvents()
            self.assertEqual(self.qml_value(self.editor, "memberModels"), {})
            picker = self.find_item("route-model-alpha")
            picker.forceActiveFocus()
            QTest.keyClick(self.panel.view, Qt.Key_End)
            self.app.processEvents()
            self.click_in_form("member-toggle-alpha")
            self.assertEqual(self.qml_value(self.editor, "memberModels"), {})
            self.editor.commit(False)
            self.assertEqual(config.load().routes["work-mixed"].member_models, {})

    def test_pending_refresh_is_shared_and_preserves_a_manual_model(self):
        from threading import Event

        from PySide6.QtTest import QTest

        from agent_routes import models

        started, release = Event(), Event()

        async def listing():
            started.set()
            release.wait(5)
            return [models._choice("new", "listing")]

        for key in ("first", "second"):
            self.panel.settings.targets[key] = config.Target(name=key, kind="codex")
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.click("nav-routes")
        self.root.edit("work-glm")
        with patch.object(models, "_codex", side_effect=listing) as probe:
            try:
                self.editor.toggle("first")
                self.assertTrue(started.wait(2))
                self.editor.toggle("second")
                self.editor.setMemberModel("second", "manual")
                self.editor.toggle("first")
                # A different workflow candidate can be saved while discovery is running.
                self.panel.settings = self.panel.settings.model_copy(deep=True)
                self.panel.settings.targets["other"] = config.Target(name="Other", kind="hermes")
                self.panel.catalogChanged.emit()
                self.assertEqual(set(self.qml_value(self.root, "refreshing")), {"first", "second"})
            finally:
                release.set()
            for _ in range(100):
                if not self.panel._refreshing:
                    break
                QTest.qWait(20)
            probe.assert_awaited_once()
            self.assertFalse(self.qml_value(self.root, "refreshing"))
            self.assertEqual(self.qml_value(self.editor, "memberModels"), {"second": "manual"})
            self.assertEqual(self.qml_value(self.editor, "members"), ["glm", "second"])
            rows = self.qml_value(self.root, "listings")["second"]["choices"]
            self.assertIn("new", [row["id"] for row in rows])

    def test_route_duplicate_integrations_are_independent_and_saved_atomically(self):
        from PySide6.QtTest import QTest

        self.panel.resize(1020, 795)
        settings = self.panel.settings
        settings.targets["glm-2"] = config.Target(kind="hermes", name="Reserved")
        settings.targets["constructor"] = config.Target(kind="hermes", name="Valid ID")
        config.save(settings)
        self.panel.catalogChanged.emit()
        self.click("nav-routes")
        self.root.edit("work-glm")
        self.editor.toggle("constructor")
        self.editor.duplicateMember("constructor")
        self.assertIn("constructor-2", self.qml_value(self.editor, "members"))
        self.editor.toggle("constructor-2")
        self.editor.toggle("constructor")
        self.click_in_form("member-copy-glm")
        QTest.qWait(60)
        self.assertEqual(self.qml_value(self.editor, "members"), ["glm", "glm-3"])
        self.assertIsNotNone(self.find_item("route-inspector-glm-3", self.editor))
        self.assertNotIn("glm-3", config.load().targets)
        self.editor.setMemberModel("glm", "one")
        self.editor.setMemberModel("glm-3", "two")
        self.editor.setMemberEffort("glm-3", "review", "medium")
        self.editor.duplicateMember("glm-3")
        self.editor.toggle("glm-4")
        self.editor.move(1, -1)
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        saved = config.load()
        self.assertNotIn("glm-4", saved.targets)
        self.assertEqual(saved.targets["glm-3"], settings.targets["glm"])
        self.assertEqual(saved.targets["glm-2"].name, "Reserved")
        route = saved.routes["work-glm"]
        self.assertEqual(route.members, ["glm-3", "glm"])
        self.assertEqual(route.member_effort, {"glm-3": {"review": "medium"}})
        self.assertEqual(route.member_models, {"glm-3": "two", "glm": "one"})
        scoped = saved.for_route("work-glm")
        self.assertEqual([scoped.targets[k].model for k in route.members], ["two", "one"])

    def test_workflow_delivery(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import coordination, workspace

        repo = self.home / "repo"
        repo.mkdir()
        workspace.git(repo, "init", "--template=")
        workspace.git(
            repo,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "base",
        )
        project = str(repo)
        self.panel.settings.projects[project] = False
        self.panel.settings.access[project] = ["codex"]
        config.save(self.panel.settings)
        coordination.approve(
            project,
            coordination.Policy(
                version=1,
                host="codex",
                mode="manual",
                workflow="try",
                routes=[],
                targets={},
                groups={},
            ),
        )
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.setProperty("tab", 3)
        editor.setProperty("root", project)
        QTest.qWait(120)

        def item(key):
            return self.find_item("delivery-" + key, editor.property("contentItem"))

        def submit(key):
            item(key).clicked.emit()
            end = time.monotonic() + 8
            while time.monotonic() < end:
                # The Python worker needs the GIL between Git subprocesses.
                time.sleep(0.01)
                self.app.processEvents()
                if not editor.property("working"):
                    return
            self.fail("Delivery panel timeout")

        self.assertEqual(item("workflow").property("text"), "try")
        submit("open")
        self.assertIn(
            "not_configured",
            item("status").property("text"),
            editor.property("feedback"),
        )
        submit("add")
        for k, v in (
            ("id", "original"),
            ("text", "Keep old data"),
            ("intent", "Upgrade"),
        ):
            item(k).setProperty("text", v)
        submit("save")
        self.assertIn(
            "blocked", item("status").property("text"), editor.property("feedback")
        )
        self.assertFalse(history.RUNS.exists())
        editor.close()

    def test_default_colors_resolve_collisions_and_respect_overrides(self):
        names = ["opencode", "claude", "hermes", "gemini"]
        self.panel.settings.targets = {
            key: config.Target(name=key, kind="codex", model="model") for key in names
        }
        self.panel.catalogChanged.emit()
        self.root.setProperty("page", 4)
        self.app.processEvents()

        def index(key):
            return self.find_item("color-target:" + key, self.root).property("index")

        self.assertEqual(index("claude"), 3)
        self.assertEqual(index("opencode"), 4)
        self.assertEqual(len({index(key) for key in names}), len(names))
        self.panel.setOwnerColor("target:gemini", 3)
        self.assertNotEqual(index("claude"), 3)
        self.panel.setOwnerColor("target:gemini", -1)
        self.assertEqual(index("claude"), 3)
        self.assertEqual(self.panel.ownerColors, {})

    def test_setup_only_on_first_visible_panel_and_reopen_from_preferences(self):
        from PySide6.QtCore import QObject, Qt
        from PySide6.QtTest import QTest

        from agent_routes.desktop import Panel

        self.panel.hide()
        self.panel._appearance.remove("setupAssistantSeen")
        before = config.CONFIG.read_bytes()
        with patch("agent_routes.hosts.detect", return_value=[]) as detect:
            first = Panel()
            self.addCleanup(first.deleteLater)
            self.addCleanup(first.hide)
            popup = first.view.rootObject().findChild(QObject, "setup-assistant")
            self.assertFalse(popup.property("visible"))
            detect.assert_not_called()
            first.show()
            QTest.qWait(60)
            self.assertTrue(popup.property("opened"))
            detect.assert_called_once()
            QTest.keyClick(first.view, Qt.Key_Escape)
            QTest.qWait(40)
            self.assertFalse(popup.property("visible"))
            first.hide()
            first.show()
            self.assertFalse(popup.property("visible"))
            first.hide()
            self.panel.show()
            self.assertTrue(self.panel._appearance.value("setupAssistantSeen", type=bool))
            second = self.root.findChild(QObject, "setup-assistant")
            self.assertFalse(second.property("visible"))
            self.click("nav-preferences")
            self.click("setup-open")
            self.assertTrue(second.property("opened"))
            second.close()
        self.assertEqual(config.CONFIG.read_bytes(), before)

    def test_setup_recovery_keeps_damaged_config_out_of_editor(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes.desktop import Panel

        self.panel.hide()
        config.CONFIG.write_text("{broken")
        recovery = Panel()
        self.addCleanup(recovery.deleteLater)
        self.addCleanup(recovery.hide)
        recovery.show()
        root = recovery.view.rootObject()
        self.assertIsNone(root.findChild(QObject, "editor"))
        root.openSetup()
        QTest.qWait(50)
        popup = root.findChild(QObject, "setup-assistant")
        content = popup.property("contentItem")
        summary = self.find_item("setup-summary", content)
        self.assertFalse(summary.property("checked"))
        self.assertFalse(summary.isEnabled())
        self.find_item("setup-setup", content).click()
        self.app.processEvents()
        prompt = self.find_item("setup-prompt", content).property("text")
        self.assertIn("agent-routes doctor", prompt)
        self.assertNotIn("Local summary", prompt)
        self.assertEqual(config.CONFIG.read_text(), "{broken")

    def test_setup_edits_and_copies_only_the_selected_prompt(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        self.panel.settings.projects[str(self.home)] = False
        config.save(self.panel.settings)
        before = config.CONFIG.read_bytes()
        self.panel.resize(870, 540)
        self.root.setProperty("page", 4)
        self.app.clipboard().setText("untouched")
        self.click("setup-open")
        popup = self.root.findChild(QObject, "setup-assistant")
        content = popup.property("contentItem")

        def find(name):
            return self.find_item("setup-" + name, content)

        def press(name):
            QTest.qWait(50)
            button = find(name)
            self.assertTrue(button.isVisible() and button.isEnabled(), name)
            pos = button.mapToScene(QPointF(button.width() / 2, button.height() / 2))
            QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, pos.toPoint())
            self.app.processEvents()

        self.assertEqual(find("host").property("displayText"), "Help me choose")
        press("language-ru")
        self.assertEqual(find("host").property("displayText"), "Помоги выбрать")
        find("host").setProperty("currentIndex", 3)
        find("project").setProperty("currentIndex", 1)
        press("workflow")
        prompt = find("prompt")
        self.assertIn("OpenCode 2 (opencode)", prompt.property("text"))
        self.assertIn("Координация выключена", prompt.property("text"))
        self.assertIn("routes_check_plan", prompt.property("text"))
        self.assertNotIn(str(self.home), prompt.property("text"))
        self.assertEqual(self.app.clipboard().text(), "untouched")
        prompt.setProperty("text", "Проверь только сборку <test>.")
        press("copy")
        self.assertEqual(self.app.clipboard().text(), "Проверь только сборку <test>.")
        self.assertTrue(popup.property("copied"))
        prompt.setProperty("text", "  ")
        self.assertFalse(popup.property("copied"))
        self.assertFalse(find("copy").isEnabled())
        press("back")
        press("summary")
        self.assertFalse(find("project").isEnabled())
        for scenario in ("routes", "setup", "mcp"):
            press(scenario)
            self.assertIn("OpenCode 2 (opencode)", prompt.property("text"))
            self.assertNotIn("Локальная сводка", prompt.property("text"))
            press("back")
        press("close")
        self.assertFalse(popup.property("visible"))
        self.assertEqual(prompt.property("text"), "")
        self.assertEqual(config.CONFIG.read_bytes(), before)
        self.assertFalse(history.RUNS.exists())

    def test_appearance_is_local_and_preserves_template_values(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        from agent_routes.desktop import Panel

        self.root.setProperty("page", 4)
        self.click("settings-language-ru")
        self.assertEqual(self.panel.language, "ru")
        self.assertEqual(self.qml_value(self.root, "pages")[1], "Маршруты")
        self.click("color-self")
        QTest.qWait(120)
        swatch = self.find_item("color-self-13", self.panel.view.quickWindow().contentItem())
        self.assertTrue(swatch.isVisible())
        point = swatch.mapToScene(QPointF(swatch.width() / 2, swatch.height() / 2))
        QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, point.toPoint())
        QTest.qWait(40)
        self.assertEqual(self.panel.ownerColors, {"self": 13})
        other = Panel()
        try:
            self.assertEqual(other.language, "ru")
            self.assertEqual(other.ownerColors, {"self": 13})
        finally:
            other.close()
            other.deleteLater()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.request("demo", "{}")
        editor.select(1)
        QTest.qWait(80)

        def item(key):
            return self.find_item("workflow-" + key, editor.property("contentItem"))

        self.assertEqual(item("phase").property("displayText"), "Реализация")
        self.assertEqual(item("section-1").property("text"), "Исполнители")
        self.panel.setLanguage("en")
        self.panel.setOwnerColor("self", -1)
        self.app.processEvents()
        self.assertEqual(item("phase").property("displayText"), "Implementation")
        self.assertEqual(self.panel.ownerColors, {})
        fixture = json.loads((Path(__file__).parent / "fixtures/workflow.json").read_text())
        self.assertEqual(self.qml_value(editor, "document"), fixture)
        editor.close()

    def test_removal_confirmation_follows_language_and_preserves_id(self):
        self.root.setProperty("page", 2)
        self.root.edit("glm")
        self.panel.setLanguage("ru")
        self.app.processEvents()
        button = self.find_item("editor-remove")
        self.assertEqual(button.property("text"), "Удалить")
        self.click("editor-remove")
        warning = self.find_item("editor-warning")
        self.assertEqual(warning.property("text"), "Удалить glm из настроек?")
        self.assertEqual(button.property("text"), "Подтвердить удаление")
        self.panel.setLanguage("en")
        self.app.processEvents()
        self.assertEqual(warning.property("text"), "Remove glm from your settings?")
        self.assertEqual(button.property("text"), "Confirm removal")

    def test_unbound_workflow_candidates_share_the_palette_without_collisions(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        self.enterContext(patch("agent_routes.models._codex", return_value=[]))
        self.panel.settings.targets = {"claude": config.Target(name="Saved", kind="codex", model="one")}
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.addNode()
        editor.pinModel("claude", "")
        editor.pinModel("opencode", "")
        content = editor.property("contentItem")
        self.find_item("workflow-node-panel", content).setProperty("section", 1)
        QTest.qWait(120)
        self.assertEqual(self.find_item("color-target:claude", content).property("index"), 3)
        self.assertEqual(self.find_item("color-target:opencode", content).property("index"), 4)
        self.assertEqual(self.panel.ownerColors, {})
        self.panel.setOwnerColor("target:opencode", 3)
        self.app.processEvents()
        self.assertEqual(self.find_item("color-target:claude", content).property("index"), 3)
        editor.close()

    def test_workflow_viewport_and_layout_do_not_rewrite_steps(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        self.panel.resize(1160, 770)
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.request("demo", "{}")
        QTest.qWait(120)

        def item(key):
            return self.find_item("workflow-" + key, editor.property("contentItem"))

        def center(key):
            obj = item(key)
            return obj.mapToScene(QPointF(obj.width() / 2, obj.height() / 2)).toPoint()

        def drag(origin, dx, dy):
            end = origin + QPointF(dx, dy).toPoint()
            QTest.mousePress(self.panel.view, Qt.LeftButton, Qt.NoModifier, origin)
            QTest.mouseMove(self.panel.view, end, 30)
            QTest.mouseRelease(self.panel.view, Qt.LeftButton, Qt.NoModifier, end)
            QTest.qWait(40)

        board = item("board")
        before = self.qml_value(editor, "document")
        self.assertFalse(board.property("horizontal"))
        self.assertEqual(item("agents-implementation").property("text"), "1 agent")
        self.assertEqual(item("agents-contract").property("text"), "")
        self.assertGreater(center("node-tests").y(), center("node-contract").y())
        initial = center("node-contract")
        drag(item("viewport").mapToScene(QPointF(28, 48)).toPoint(), 24, 16)
        self.assertAlmostEqual(center("node-contract").x() - initial.x(), 24, delta=1)
        self.assertAlmostEqual(center("node-contract").y() - initial.y(), 16, delta=1)
        zoom = editor.property("zoom")
        anchor = QPointF(60, 90)
        world = (anchor - board.property("camera")) / zoom
        board.zoomAt(zoom * 1.2, anchor, world)
        self.assertAlmostEqual(editor.property("zoom"), zoom * 1.2)
        self.assertLess((board.property("camera") + world * editor.property("zoom") - anchor).manhattanLength(), .1)
        board.setProperty("horizontal", True)
        editor.fit()
        QTest.qWait(40)
        self.assertGreater(center("node-tests").x(), center("node-contract").x())
        self.assertEqual(self.qml_value(editor, "document"), before)
        drag(center("node-implementation"), 10, 20)
        moved = self.qml_value(editor, "document")
        self.assertIn("implementation", moved["layout"])
        self.assertEqual(moved["graph"], before["graph"])
        board.arrange()
        self.assertEqual(self.qml_value(editor, "document"), before)
        editor.undo()
        self.assertEqual(self.qml_value(editor, "document"), moved)
        editor.undo()
        self.assertEqual(self.qml_value(editor, "document"), before)
        # The inspector can select a step far outside a panned viewport.
        board.setProperty("camera", QPointF(-2400, -1800))
        scale = editor.property("zoom")
        editor.select(2)
        QTest.qWait(40)
        viewport = item("viewport")
        self.assertTrue(viewport.contains(viewport.mapFromScene(center("node-tests"))))
        self.assertEqual(editor.property("zoom"), scale)
        self.assertEqual(self.qml_value(editor, "document"), before)
        editor.close()

    def test_clicking_a_port_only_arms_a_connection(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.addNode()
        editor.addNode()
        d = self.qml_value(editor, "document")
        d["layout"] = {"task-1": [100, 100], "task-2": [100, 216]}
        editor.setProperty("document", self.panel.view.engine().toScriptValue(d))
        editor.select(0)
        QTest.qWait(120)
        output = self.find_item("workflow-out-task-1", editor.property("contentItem"))
        where = output.mapToScene(QPointF(output.width() / 2, output.height() / 2))
        QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, where.toPoint())
        QTest.qWait(40)
        self.assertEqual(editor.property("source"), "task-1")
        self.assertEqual(self.qml_value(editor, "document"), d)
        editor.close()

    def test_wire_drop_prefers_the_visible_card_at_coincident_inputs(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        for _ in range(3):
            editor.addNode()
        doc = self.qml_value(editor, "document")
        doc["layout"] = {"task-1": [32, 32], "task-2": [32, 210], "task-3": [32, 210]}
        editor.setProperty("document", self.panel.view.engine().toScriptValue(doc))

        def port(name):
            item = self.find_item("workflow-" + name, editor.property("contentItem"))
            return item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()

        for selected, expected in ((2, 2), (1, 1), (0, 2)):
            editor.select(selected)
            QTest.qWait(70)
            origin, end = port("out-task-1"), port("in-task-3")
            QTest.mousePress(self.panel.view, Qt.LeftButton, Qt.NoModifier, origin)
            QTest.mouseMove(self.panel.view, end, 30)
            QTest.mouseRelease(self.panel.view, Qt.LeftButton, Qt.NoModifier, end)
            nodes = self.qml_value(editor, "document")["graph"]["nodes"]
            self.assertEqual(nodes[expected]["requires"], ["task-1"])
            self.assertEqual(nodes[3 - expected]["requires"], [])
            editor.undo()
        editor.close()

    def test_workflow_library_no_project_draft_reopen_and_delete(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import workflows

        self.panel.setLanguage("ru")
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(45)
            action = self.find_item("workflow-" + name, content)
            self.assertTrue(action and action.isVisible() and action.isEnabled(), name)
            action.clicked.emit()

        self.assertTrue(editor.property("browsing"))
        self.assertFalse(editor.property("root"))
        press("new")
        editor.addNode()
        library = self.find_item("workflow-library", content)
        library.setProperty("name", "Моя проверка")
        press("save")
        notice = editor.property("feedback")
        self.assertIn("Черновик сохранён", notice)
        self.assertIn("Узел · task-1 · Опишите ожидаемый результат", notice)
        self.assertIn("критерии приёмки", notice)
        self.assertNotIn("ValidationError", notice)
        self.assertEqual(editor.property("savedID"), "moya-proverka")
        editor.close()
        self.root.openWorkflow()
        press("open-moya-proverka")
        self.assertEqual(library.property("name"), "Моя проверка")
        self.assertEqual(self.qml_value(editor, "past"), [])
        editor.change("outcome", "Check outcome")
        editor.change("acceptance", "Check evidence")
        updated = self.qml_value(editor, "document")
        editor.setProperty("root", str(self.home))
        editor.setProperty("root", "")
        self.assertEqual(self.qml_value(editor, "document"), updated)
        press("save")
        self.assertFalse(workflows.editor("library-load", {"id": "moya-proverka"})["draft"])
        press("back")
        press("command-moya-proverka")
        self.assertTrue(workflows.editor("library-list", {})["items"][0]["installed"])
        press("delete-moya-proverka")
        QTest.qWait(45)
        editor.findChild(QObject, "workflow-cancel").clicked.emit()
        self.assertTrue(workflows.read().items)
        press("delete-moya-proverka")
        QTest.qWait(45)
        editor.findChild(QObject, "workflow-confirm").clicked.emit()
        self.assertFalse(workflows.read().items)
        editor.close()

    def test_workflow_library_preserves_graph_and_clears_project_drafts(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import coordination, workflows

        self.panel.settings.projects[str(self.home)] = False
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(50)
            self.find_item("workflow-" + name, content).clicked.emit()

        press("demo")
        press("back")
        editor.findChild(QObject, "workflow-cancel").clicked.emit()
        self.assertFalse(editor.property("browsing"))
        press("save")
        self.assertFalse(editor.property("root"))
        self.assertIsNone(self.find_item("workflow-bind", content))
        self.assertIsNone(self.find_item("workflow-project", content))
        press("tab-2")
        self.find_item("workflow-access-project", content).activated.emit(1)
        self.assertEqual(editor.property("root"), str(self.home))
        self.assertEqual(self.qml_value(editor, "policy")["mode"], "commands")
        press("mode-auto")
        self.assertFalse(coordination.path(str(self.home)).exists())
        press("back")
        press("demo")
        self.assertEqual(editor.property("root"), "")
        self.assertIsNone(self.qml_value(editor, "policy"))
        press("save")
        self.assertEqual(set(workflows.read().items), {"android", "android-2"})
        press("tab-4")
        document = self.qml_value(editor, "document")
        editor.setProperty("root", str(self.home))
        editor.setProperty("root", "")
        self.assertEqual(editor.property("tab"), 4)
        self.assertEqual(self.qml_value(editor, "document"), document)
        editor.close()

    def test_any_project_approval_is_specific_to_an_installed_command(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import process, server, workflows

        root = self.home / "sample"
        root.mkdir()
        (root / "notes").write_text("Example")
        step = process.Step(
            id="read", outcome="Open notes", acceptance="Confirm", phase="investigate", owners=["self"]
        )
        graph = process.Graph(version=1, id="notes", nodes=[step])
        workflows.editor("library-save", {"name": "Notes", "graph": graph.model_dump()})
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(40)
            self.find_item("workflow-" + name, content).clicked.emit()

        press("open-notes")
        self.assertFalse(editor.property("canUseAnyProject"))
        press("install")
        press("tab-2")
        self.assertTrue(editor.property("canUseAnyProject"))
        self.find_item("workflow-access-project", content).activated.emit(1)
        QTest.qWait(40)
        self.assertTrue(editor.property("anyProject"))
        self.assertFalse(self.find_item("workflow-mode", content).isVisible())
        press("host-opencode")
        press("inspect")
        self.assertIn("$workflow-notes", self.find_item("workflow-policy-preview", content).property("text"))
        with patch.object(server, "host", "opencode"):
            with self.assertRaises(ValueError):
                server.routes_workflow(str(root), "notes", goal="Read notes")
            press("approve")
            self.assertEqual(server.routes_workflow(str(root), "notes", goal="Read notes")["source"], "folder")
            press("revoke")
            with self.assertRaises(ValueError):
                server.routes_workflow(str(root), "notes", goal="Read notes")
        press("tab-3")
        self.assertEqual(editor.property("root"), "")
        self.assertFalse(config.load().projects)
        editor.close()

    def test_installed_commands_require_explicit_project_consent_and_revocation_clears_plan(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import coordination, process, server

        self.panel.resize(1160, 770)
        root = str(self.home)
        self.panel.settings.projects[root] = False
        self.panel.settings.access[root] = ["codex"]
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        step = process.Step(
            id="read", outcome="Open notes", acceptance="Confirm", phase="investigate", owners=["self"]
        )
        process.save(root, process.Graph(version=1, id="notes", nodes=[step]), {})
        policy = coordination.Policy(version=1, host="codex", mode="manual", workflow="notes",
                                     graph="notes", targets={}, groups={}, routes=[])
        coordination.approve(root, policy)
        consent = coordination.access(root, "codex")[2]
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(45)
            action = self.find_item("workflow-" + name, content)
            self.assertTrue(action and action.isVisible() and action.isEnabled(), name)
            action.clicked.emit()

        press("open-notes")
        press("install")
        press("tab-2")
        self.find_item("workflow-access-project", content).activated.emit(1)
        press("inspect")
        self.assertIn("Project template", self.find_item("workflow-policy-preview", content).property("text"))
        press("approve")
        self.assertEqual(coordination.access(root, "codex")[2], consent)
        press("mode-commands")
        press("inspect")
        self.assertIn("Installed commands only", self.find_item("workflow-policy-preview", content).property("text"))
        press("approve")
        self.assertEqual(server.routes_workflow(root, "notes", goal="Read notes")["template"]["id"], "notes")
        press("tab-1")
        editor.check(True)
        self.assertTrue(self.qml_value(editor, "simulation")["bound_to_policy"])
        press("tab-2")
        press("revoke")
        self.assertIsNone(self.qml_value(editor, "simulation"))
        with self.assertRaises(ValueError):
            server.routes_workflow(root, "notes", goal="Read notes")
        editor.close()

    def test_workflow_host_paths_are_optional_and_undo_restores_fixed_paths(self):
        from PySide6.QtCore import QObject

        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.addNode()
        editor.change("phase", "implement")
        editor.change("writes", ["src"])
        control = editor.findChild(QObject, "workflow-path-mode")
        self.assertIsNotNone(control)
        control.picked.emit("Host chooses paths")
        step = self.qml_value(editor, "document")["graph"]["nodes"][0]
        self.assertTrue(step["host_paths"])
        self.assertEqual(step["writes"], [])
        editor.undo()
        step = self.qml_value(editor, "document")["graph"]["nodes"][0]
        self.assertNotIn("host_paths", step)
        self.assertEqual(step["writes"], ["src"])
        editor.redo()
        editor.change("phase", "investigate")
        self.assertNotIn("host_paths", self.qml_value(editor, "document")["graph"]["nodes"][0])
        editor.close()

    def test_workflow_effort_reset_and_delegated_model_label(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.addNode()
        editor.change("owners", ["self", "route"])
        editor.change("alternatives", ["glm"])
        editor.change("effort", "fixed")
        editor.change("owners", ["self"])
        step = self.qml_value(editor, "document")["graph"]["nodes"][0]
        self.assertEqual(step["effort"], "inherit")
        self.assertEqual(step["levels"], [])
        editor.undo()
        self.assertEqual(self.qml_value(editor, "document")["graph"]["nodes"][0]["effort"], "fixed")
        editor.setProperty("tab", 1)
        editor.check(False)
        self.assertIn("task-1", editor.property("feedback"))
        row = {"task": "task-1", "state": "ready", "missing": [], "members": ["glm"], "models": {},
               "host_options": {"glm": {"model-a": ["high"], "model-b": ["low"]}}}
        editor.setProperty("simulation", {"nodes": [row]})
        QTest.qWait(70)
        label = self.find_item("workflow-models-task-1", editor.property("contentItem")).property("text")
        for expected in ("Host choice", "model-a", "High", "model-b", "Low"):
            self.assertIn(expected, label)
        self.assertNotIn("undefined", label)
        editor.close()

    def test_workflow_editor_connections(self):
        from PySide6.QtCore import QObject

        settings = config.load()
        settings.projects[str(self.home)] = False
        config.save(settings)
        self.panel.settings = settings
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.request("demo", "{}")
        self.app.processEvents()

        def value():
            return editor.property("document").toVariant()

        fixture = json.loads((Path(__file__).parent / "fixtures/workflow.json").read_text())
        self.assertEqual(value(), fixture)
        editor.link("implementation", "tests", "")
        self.assertIn("implementation", value()["graph"]["nodes"][2]["requires"])
        editor.link("implementation", "race", "tests")
        self.assertEqual(value()["graph"]["nodes"][2]["requires"], ["contract"])
        editor.unlink("implementation", "race")
        self.assertEqual(value(), fixture)
        editor.undo()
        self.assertNotEqual(value(), fixture)
        editor.redo()
        editor.request("save", json.dumps(value()))
        self.assertEqual(editor.property("feedback"), "Saved locally")
        editor.unlink("contract", "tests")
        editor.request("load", "{}")
        self.assertEqual(value()["graph"], fixture["graph"])
        editor.close()

    def test_workflow_empty_integration_accepts_exact_model(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        self.panel.resize(1160, 770)
        self.panel.settings.targets["glm"].model = ""
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.request("demo", "{}")
        QTest.qWait(120)

        def item(key):
            return self.find_item("workflow-" + key, editor.property("contentItem"))

        item("add").clicked.emit()
        item("section-1").clicked.emit()
        self.app.processEvents()
        exact = item("exact-glm")
        self.assertTrue(exact.isVisible())
        exact.setProperty("text", "manual")
        item("pin-glm").clicked.emit()
        node = self.qml_value(editor, "document")["graph"]["nodes"][-1]
        self.assertEqual(node["models"], {"glm": "manual"})
        self.assertEqual(node["alternatives"], ["glm"])
        self.assertEqual(config.load().targets["glm"].model, "")
        item("copy-glm").clicked.emit()
        QTest.qWait(60)
        self.assertIn("glm-2", config.load().targets, editor.property("feedback"))
        item("exact-glm-2").setProperty("text", "other")
        item("pin-glm-2").clicked.emit()
        node = self.qml_value(editor, "document")["graph"]["nodes"][-1]
        self.assertEqual(node["alternatives"], ["glm", "glm-2"])
        self.assertEqual(node["models"], {"glm": "manual", "glm-2": "other"})
        self.assertEqual(config.load().targets["glm-2"], config.load().targets["glm"])

    def test_workflow_native_fields_ports_and_policy(self):
        from PySide6.QtCore import QObject, QPointF, Qt
        from PySide6.QtTest import QTest

        from agent_routes import coordination

        self.panel.resize(1160, 770)
        self.panel.settings.projects[str(self.home)] = False
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        editor.request("demo", "{}")
        QTest.qWait(120)
        self.assertGreater(editor.property("zoom"), .5)

        def item(key):
            return self.find_item("workflow-" + key, editor.property("contentItem"))

        def press(key):
            control = item(key)
            self.assertTrue(control.isVisible(), key)
            point = control.mapToScene(QPointF(control.width() / 2, control.height() / 2))
            QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, point.toPoint())
            QTest.qWait(45)

        def drag(start, end):
            QTest.mousePress(self.panel.view, Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(self.panel.view, end, 30)
            QTest.mouseRelease(self.panel.view, Qt.LeftButton, Qt.NoModifier, end)
            QTest.qWait(35)

        def graph():
            return self.qml_value(editor, "document")["graph"]

        def center(key):
            control = item(key)
            return control.mapToScene(QPointF(control.width() / 2, control.height() / 2)).toPoint()

        drag(center("out-implementation"), center("in-tests"))
        self.assertIn("implementation", graph()["nodes"][2]["requires"])
        editor.undo()
        press("node-contract")
        press("outcome")
        QTest.keyClick(self.panel.view, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.panel.view, "Check public contract")
        self.assertEqual(graph()["nodes"][0]["outcome"], "Check public contract")
        press("node-id")
        QTest.keyClick(self.panel.view, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.panel.view, "api")
        QTest.keyClick(self.panel.view, Qt.Key_Return)
        self.assertEqual(graph()["nodes"][1]["requires"], ["api"])
        self.assertEqual(graph()["nodes"][2]["requires"], ["api"])
        press("tab-1")
        press("check")
        self.assertEqual(self.qml_value(editor, "simulation")["nodes"][0]["state"], "ready")
        self.assertFalse(coordination.path(str(self.home)).exists())
        press("tab-2")
        item("access-project").activated.emit(1)
        QTest.qWait(60)
        press("mode-auto")
        self.assertEqual(self.qml_value(editor, "policy")["mode"], "auto")
        press("mode-manual")
        press("policy-model-glm-GLM")
        self.assertEqual(self.qml_value(editor, "policy")["targets"]["glm"]["model"], "GLM")
        press("policy-model-glm-inherit")
        self.assertNotIn("model", self.qml_value(editor, "policy")["targets"]["glm"])
        press("include")
        press("target-glm")
        press("include")
        self.assertEqual(self.qml_value(editor, "policy")["targets"]["glm"]["phases"], ["investigate"])
        press("include")
        press("inspect")
        self.assertTrue(self.qml_value(editor, "inspection"), editor.property("feedback"))
        self.panel.setLanguage("ru")
        self.app.processEvents()
        preview = self.find_item("workflow-policy-preview", editor.property("contentItem")).property("text")
        self.assertIn("Сохранено сейчас", preview)
        self.assertIn("Предлагаемые правила", preview)
        self.assertIn("весь отфильтрованный проект", preview)
        self.assertIn(str(self.home), preview)
        self.panel.setLanguage("en")
        self.assertFalse(coordination.path(str(self.home)).exists())
        press("approve")
        self.assertEqual(coordination.access(str(self.home), "codex")[1].mode, "manual")
        for index in (3, 4, 5, 6, 0):
            press("tab-" + str(index))
        press("add")
        self.assertEqual(graph()["nodes"][-1]["owners"], ["self"])
        press("section-1")
        press("node-model-glm-GLM")
        self.assertEqual(graph()["nodes"][-1]["models"], {"glm": "GLM"})
        self.assertEqual(graph()["nodes"][-1]["alternatives"], ["glm"])
        editor.undo()
        self.assertNotIn("models", graph()["nodes"][-1])
        editor.redo()
        press("owners-route")
        self.assertEqual(graph()["nodes"][-1]["owners"], ["self"])
        self.assertNotIn("models", graph()["nodes"][-1])
        press("owners-route")
        self.assertEqual(graph()["nodes"][-1]["owners"], ["self", "route"])
        editor.close()

    def test_workflow_worker_access_stays_in_draft(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import coordination, linux_sandbox

        root = str(self.home)
        self.panel.settings.projects[root] = True
        self.panel.settings.targets = {
            "writer": config.Target(kind="hermes", name="Writer", model="model-a", profile="example"),
            "reader": config.Target(kind="agy", name="Reader", model="model-b"),
        }
        self.panel.settings.routes = {"pair": config.Route(name="Example", members=["writer", "reader"])}
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(40)
            item = self.find_item("workflow-" + name, content)
            self.assertTrue(item and item.isVisible(), name)
            item.clicked.emit()
            QTest.qWait(40)

        def targets():
            return self.qml_value(editor, "policy")["targets"]

        press("new")
        press("tab-2")
        self.find_item("workflow-access-project", content).activated.emit(1)
        press("target-writer")
        press("include")
        press("profile-skills")
        self.assertTrue(targets()["writer"]["profile_skills"])
        press("target-reader")
        press("include")
        self.assertFalse(self.find_item("workflow-profile-skills", content).isVisible())
        with patch.object(linux_sandbox, "verify_account", return_value="a" * 64) as status:
            press("verify-account")
            for _ in range(100):
                if not editor.property("working"):
                    break
                QTest.qWait(15)
            status.assert_awaited_once()
        self.assertEqual(targets()["reader"]["keyring_account"], "a" * 64)
        self.assertNotIn("keyring_account", targets()["writer"])
        self.assertNotIn("profile_skills", targets()["reader"])
        self.assertFalse(coordination.path(root).exists())
        editor.close()

    def test_workflow_host_selection_preview_reopen_and_instructions(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        from agent_routes import coordination, ownership

        self.panel.resize(1160, 770)
        root = str(self.home)
        self.panel.settings.projects[root] = False
        self.panel.settings.policies[root] = config.ProjectPolicy(hosts=["opencode"])
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")

        def press(name):
            QTest.qWait(50)
            control = self.find_item("workflow-" + name, content)
            self.assertTrue(control and control.isVisible(), name)
            control.clicked.emit()
            QTest.qWait(40)

        press("new")
        press("tab-2")
        self.find_item("workflow-access-project", content).activated.emit(1)
        QTest.qWait(60)
        # Single allowed host (opencode) is preselected — never silently Codex
        self.assertEqual(self.qml_value(editor, "policy")["host"], "opencode")
        press("mode-manual")
        press("inspect")
        preview_en = self.find_item("workflow-policy-preview", content).property("text")
        self.assertIn("OpenCode 2", preview_en)
        self.panel.setLanguage("ru")
        self.app.processEvents()
        preview_ru = self.find_item("workflow-policy-preview", content).property("text")
        self.assertIn("OpenCode 2", preview_ru)
        self.assertIn("Ведущий", preview_ru)
        self.panel.setLanguage("en")
        press("approve")
        self.assertEqual(coordination.local_host(root), "opencode")
        self.assertIn("OpenCode 2", self.find_item("workflow-status", content).property("text"))

        # Tab 6 (Host): non-Codex hides attach/detach and never writes ~/.codex/AGENTS.md
        press("tab-6")
        press("instructions-host-opencode")
        press("preview-instructions")
        self.assertIsNotNone(self.find_item("workflow-instruction-install", content))
        self.assertIsNone(self.find_item("workflow-instruction-attach", content))
        press("instruction-install")
        self.assertTrue((self.home / ".agents/skills/route-coordinator-v1/SKILL.md").is_file())
        self.assertFalse((self.home / ".codex").exists())

        # Reopen editor and verify opencode persists
        editor.close()
        self.root.openWorkflow()
        editor = self.root.findChild(QObject, "workflow-editor")
        content = editor.property("contentItem")
        press("new")
        press("tab-2")
        self.find_item("workflow-access-project", content).activated.emit(1)
        QTest.qWait(60)
        self.assertEqual(self.qml_value(editor, "policy")["host"], "opencode")
        self.assertIn("OpenCode 2", self.find_item("workflow-status", content).property("text"))

        # Project with multiple granted hosts leaves draft host empty, resets hybrid->managed on switch,
        # and shows both current and proposed hosts when changing a saved host
        self.panel.settings.policies[root] = config.ProjectPolicy(hosts=["codex", "opencode"])
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        press("host-codex")
        press("native-hybrid")
        self.assertEqual(self.qml_value(editor, "policy")["native"], "hybrid")
        press("host-opencode")
        self.assertEqual(self.qml_value(editor, "policy")["native"], "managed")
        press("host-codex")
        journal = ownership.load(root)
        journal["attempts"].append({
            "handle": "0123456789abcdef", "host": "opencode", "owner": "self",
            "generation": 2, "state": "reserved",
        })
        ownership.save(root, journal)
        press("inspect")
        switch_preview = self.find_item("workflow-policy-preview", content).property("text")
        self.assertIn("OpenCode 2", switch_preview)
        self.assertIn("Codex", switch_preview)
        self.assertIn("Active reservations will remain after the host change.", switch_preview)
        self.assertIn("OpenCode 2 · 0123456789abcdef · Attempt 2 · Reserved", switch_preview)
        self.panel.setLanguage("ru")
        self.app.processEvents()
        switch_ru = self.find_item("workflow-policy-preview", content).property("text")
        self.assertIn("После смены ведущего агента", switch_ru)
        self.assertIn("Попытка 2 · Зарезервировано", switch_ru)
        self.panel.setLanguage("en")
        press("revoke")
        self.assertEqual(self.qml_value(editor, "policy")["host"], "")

        # Project with zero granted hosts leaves draft host empty (never defaults to Codex)
        self.panel.settings.policies[root] = config.ProjectPolicy(hosts=[])
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.assertTrue(self.qml_value(editor, "overview")["commandsBlocked"])
        press("inherit-commands")
        self.assertFalse(self.qml_value(editor, "overview")["commandsBlocked"])
        press("block-commands")
        self.assertTrue(self.qml_value(editor, "overview")["commandsBlocked"])
        self.assertEqual(self.qml_value(editor, "policy")["host"], "")
        press("inspect")
        self.assertIn("Choose one coordinating host", editor.property("feedback"))
        editor.close()

    def test_bulk_access_review_apply_and_undo(self):
        from PySide6.QtTest import QTest

        from agent_routes import workspace

        self.panel.resize(870, 540)
        project = self.home / "repo"
        project.mkdir()
        workspace.git(project, "init")
        self.panel.settings.projects[str(project)] = False
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        before = config.CONFIG.read_bytes()
        self.click("nav-projects")
        self.click("bulk-open")
        self.click("bulk-everything")
        self.click("bulk-host-opencode")
        self.click("bulk-preview")
        bulk = self.find_item("bulk")

        def finish():
            end = time.monotonic() + 3
            while bulk.property("busy") and time.monotonic() < end:
                QTest.qWait(20)
            self.assertFalse(bulk.property("busy"))
            self.assertFalse(bulk.property("error"), bulk.property("message"))

        finish()
        self.assertEqual(config.CONFIG.read_bytes(), before)
        report = self.find_item("bulk-report").property("text")
        self.assertIn("zcode", report, bulk.property("message"))
        self.assertIn("glm", report)
        self.assertIn("neon", report)
        self.click("bulk-apply")
        finish()
        self.assertTrue(config.load().host_allowed(str(project), "zcode"))
        self.assertFalse(config.load().host_allowed(str(project), "opencode"))
        self.click("bulk-undo")
        finish()
        self.assertEqual(config.CONFIG.read_bytes(), before)

    def test_preset_bridge_matches_shared_panel_fixture(self):
        fixtures = Path(__file__).with_name("fixtures")
        text = (fixtures / "portable-route.json").read_text()
        expected = json.loads((fixtures / "portable-preview.json").read_text())
        self.assertEqual(self.panel.previewPreset(text, []), expected)
        bindings = ["neon", "glm"]
        self.assertTrue(self.panel.previewPreset(text, bindings)["ready"])
        self.assertEqual(self.panel.importPreset(text, bindings), "")
        self.assertEqual(json.loads(self.panel.exportPreset("review-mixed")), json.loads(text))
        self.assertFalse(self.panel.catalog["routes"]["review-mixed"]["enabled"])
        self.assertFalse(self.panel.previewPreset(text, bindings)["ready"])
        self.assertTrue(self.panel.importPreset(text, bindings))

    def test_preset_copy_preview_bind_edit_and_enable(self):
        from PySide6.QtTest import QTest

        self.panel.resize(870, 540)
        notes = "Keep\u00a0spaces\u2028and\u2029separators"
        self.panel.settings.routes["work-mixed"].public_instructions = notes
        config.save(self.panel.settings)
        self.click("nav-routes")
        self.click("routes-export-preset")
        self.click("export-route-work-mixed")
        self.click("export-copy")
        clipboard = self.app.clipboard()
        data = json.loads(clipboard.text())
        self.assertEqual(data["public_instructions"], notes)
        data["id"] = "imported"
        self.click("presets-tab-import")
        clipboard.setText(json.dumps(data, ensure_ascii=False))
        self.click("import-paste")
        self.click("import-preview-button")
        create = self.find_item("import-apply")
        self.assertFalse(create.isEnabled())
        self.click("binding-role-0-glm")
        self.click("binding-role-1-glm")
        self.assertFalse(create.isEnabled())
        self.click("binding-role-1-neon")
        self.assertTrue(create.isEnabled())
        self.assertIn(notes, self.find_item("import-preview-summary").property("text"))
        # A text edit discards the previous bindings and the ready result.
        self.find_item("import-json").setProperty("text", json.dumps(data, indent=2))
        QTest.qWait(80)
        self.assertFalse(create.isEnabled())
        self.find_item("presets-form").setProperty("contentY", 0)
        self.click("import-preview-button")
        self.click("binding-role-0-glm")
        self.click("binding-role-1-neon")
        self.click("import-apply")
        imported = config.load().routes["imported"]
        self.assertFalse(imported.enabled)
        self.root.edit("imported")
        self.click_in_form("route-enabled")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        imported.enabled = True
        self.assertEqual(config.load().routes["imported"], imported)
        self.assertEqual(json.loads(self.panel.exportPreset("imported")), data)

    def test_preset_keyboard_paste_and_late_skill_conflict(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        self.click("nav-routes")
        self.click("routes-import-preset")
        QTest.qWait(260)
        value = json.loads((Path(__file__).with_name("fixtures") / "portable-route.json").read_text())
        value["public_instructions"] = "One\u00a0two\u2028three"
        self.app.clipboard().setText(json.dumps(value, ensure_ascii=False))
        entry = self.find_item("import-json")
        entry.forceActiveFocus()
        QTest.keyClick(self.panel.view, Qt.Key_V, Qt.ControlModifier)
        self.assertEqual(json.loads(entry.property("text")), value)
        self.click("import-preview-button")
        self.click("binding-role-0-glm")
        self.click("binding-role-1-neon")
        (self.home / ".agents/skills/review-mixed").mkdir(parents=True)
        self.click("import-apply")
        self.assertFalse(self.find_item("import-apply").isEnabled())
        self.assertFalse(self.find_item("import-preview-status").isVisible())
        self.assertTrue(self.find_item("presets-issue").property("text"))
        self.assertNotIn("review-mixed", config.load().routes)

    def close_panel(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def find_item(self, name, root=None):
        items = [self.root if root is None else root]
        while items:
            item = items.pop()
            if item.objectName() == name:
                return item
            items.extend(item.childItems())
        return None

    def qml_value(self, obj, name):
        value = obj.property(name)
        return value.toVariant() if hasattr(value, "toVariant") else value

    def click(self, name):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtTest import QTest

        QTest.qWait(260)
        item = self.find_item(name)
        if item is not None:
            self.assertTrue(item.isVisible() and item.isEnabled(), name)
            center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
            QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, center.toPoint())
            self.app.processEvents()
            return
        self.fail(f"Button missing: {name}")

    def click_in_form(self, name):
        from PySide6.QtCore import QObject, QPointF
        from PySide6.QtTest import QTest

        QTest.qWait(60)
        self.app.processEvents()
        form = self.editor.findChild(QObject, "editor-form")
        fields = self.editor.findChild(QObject, "editor-fields")
        target = self.find_item(name, form)
        self.assertIsNotNone(target, f"Form control missing: {name}")
        pos = target.mapToItem(fields, QPointF(0, 0))
        max_y = max(0.0, float(form.property("contentHeight")) - float(form.height()))
        desired = min(
            max_y, max(0.0, pos.y() - float(form.height()) / 2 + float(target.height()) / 2)
        )
        form.setProperty("contentY", desired)
        self.app.processEvents()
        self.click(name)

    def test_host_buttons(self):
        from agent_routes import hosts

        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".codex"),
            "OPENCODE_CONFIG": str(self.home / "opencode.jsonc")}))
        self.enterContext(patch.object(hosts.discovery, "which", return_value="/usr/bin/test"))
        self.enterContext(patch.object(hosts, "launcher", return_value="/bin/agent-routes"))
        self.click("nav-hosts")
        self.assertEqual(len(self.panel.mcpHosts), 4)
        for row in self.panel.mcpHosts:
            self.assertEqual(row["state"], "available")
            self.assertFalse(Path(row["path"]).exists())
            self.click("install-" + row["id"])
            self.assertTrue(Path(row["path"]).is_file())
        self.click("refresh-hosts")
        self.assertEqual({row["state"] for row in self.panel.mcpHosts}, {"installed"})
        self.assertEqual(config.load().projects, {})

    def test_worker_and_project_buttons(self):
        self.click("nav-targets")
        self.root.edit("")
        self.click("client-Z.ai")
        self.slug.setProperty("text", "zai")
        # A plan example cannot decide the billing source on behalf of the user.
        self.assertEqual(self.find_item("model", self.editor).property("text"), "")
        self.editor.chooseModel("zai-coding-plan/glm-5.4")
        self.editor.commit(False)
        self.assertEqual(self.panel.settings.targets["zai"].kind, "zai")
        self.assertEqual(self.panel.settings.targets["zai"].model, "zai-coding-plan/glm-5.4")
        self.assertEqual(self.panel.settings.targets["zai"].effort, "default")
        repo = self.home / "demo"
        (repo / ".git").mkdir(parents=True)
        self.click("nav-projects")
        with patch.object(self.panel, "chooseProject", return_value=str(repo)):
            self.root.edit("")
        self.click("grant-opencode")
        self.editor.commit(False)
        self.assertFalse(self.panel.settings.projects[str(repo)])
        self.assertEqual(self.panel.settings.access[str(repo)], ["opencode"])
        self.assertFalse(self.panel.settings.host_allowed(str(repo), "opencode"))

    def test_project_policy_and_preview(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        repo = self.home / "demo"
        (repo / ".git").mkdir(parents=True)
        self.click("nav-projects")
        with patch.object(self.panel, "chooseProject", return_value=str(repo)):
            self.root.edit("")
        self.click("strict-policy")
        self.click("policy-host-codex")
        form = self.editor.findChild(QObject, "editor-form")
        form.setProperty("contentY", 170)
        self.click("policy-worker-neon")
        self.editor.commit(False)
        policy = config.load().policies[str(repo)]
        self.assertEqual(policy.hosts, ["codex"])
        self.assertEqual(list(policy.workers), ["neon"])
        self.root.edit(str(repo))
        QTest.qWait(260)
        form.setProperty("contentY", form.property("contentHeight") - form.height())
        self.click("preview-route-work-neon")
        with patch.object(jobs.discovery, "which", return_value="agy"):
            self.click("check-route")
        summary = self.editor.findChild(QObject, "preview-summary")
        self.assertIn("gemini-4-neon", summary.property("text"))
        self.assertFalse(history.RUNS.exists())
        self.editor.setProperty("previewHost", "agy")
        self.editor.checkRoute()
        self.assertIn("Blocked", summary.property("text"))
        QTest.qWait(80)
        form.setProperty("contentY", 0)
        self.click("strict-policy")
        self.editor.commit(False)
        self.assertNotIn(str(repo), config.load().policies)

    def test_drawer_does_not_close_on_header_click(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        self.root.setProperty("page", 1)
        self.root.edit("work-neon")
        self.label.setProperty("text", "Unsaved edit")
        QTest.qWait(310)
        QTest.mouseClick(
            self.panel.view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(self.panel.view.width() - 210, 30),
        )
        self.assertTrue(self.editor.property("shown"))
        self.assertEqual(self.label.property("text"), "Unsaved edit")
        QTest.mouseClick(
            self.panel.view,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            QPoint(30, 30),
        )
        self.assertFalse(self.editor.property("shown"))

    def test_tray_availability_changes_while_idle(self):
        self.panel.settings.tray = True
        with (
            patch(
                "agent_routes.desktop.QSystemTrayIcon.isSystemTrayAvailable",
                side_effect=[False, True, False],
            ),
            patch.object(self.panel.tray, "setVisible") as visible,
        ):
            self.panel.refresh()
            self.panel.refresh()
            visible.assert_called_with(True)
            self.panel.refresh()
            visible.assert_called_with(False)
        self.panel.settings.tray = False

    def test_create_route_and_rename_integration(self):
        self.enterContext(patch("agent_routes.models.agy_probe.discover", return_value={"choices": [], "reason": ""}))
        config.atomic(history.STATE / "show", "routes")
        self.panel.refresh()
        self.assertEqual(self.root.property("page"), 1)
        self.assertFalse((history.STATE / "show").exists())
        self.root.edit("")
        self.slug.setProperty("text", "test-route")
        self.label.setProperty("text", "Trial")
        self.editor.toggle("neon")
        self.editor.toggle("glm")
        self.editor.move(1, -1)
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.assertEqual(config.load().routes["test-route"].members, ["glm", "neon"])
        self.assertTrue((self.home / ".agents/skills/test-route/SKILL.md").is_file())
        self.root.setProperty("page", 2)
        self.root.edit("glm")
        self.label.setProperty("text", "Reviewer")
        self.editor.commit(False)
        self.assertEqual(config.load().targets["glm"].name, "Reviewer")
        self.root.setProperty("page", 1)
        self.root.edit("test-route")
        self.editor.commit(True)
        self.assertIn("test-route", config.load().routes)
        self.editor.commit(True)
        self.assertNotIn("test-route", config.load().routes)

    def test_many_route_integrations_with_independent_concurrency(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        self.panel.resize(870, 540)
        settings = self.panel.settings
        ids = [f"integration-{i:02}" for i in range(12)]
        settings.targets.update({
            key: config.Target(name="Shared display name", kind="hermes", model="test")
            for key in ids
        })
        config.save(settings)
        self.panel.catalogChanged.emit()
        self.click("nav-routes")
        self.click("library-add")
        self.slug.setProperty("text", "many-integrations")
        self.label.setProperty("text", "Many integrations")
        limit = self.find_item("route-limit-input")
        self.assertEqual(limit.property("text"), "2")

        for key in ids[:7]:
            self.editor.toggle(key)
        self.click_in_form("route-member-search-input")
        QTest.keyClicks(self.panel.view, ids[-1])
        self.app.processEvents()
        self.assertIsNotNone(self.find_item("route-inspect-" + ids[0], self.editor))
        self.assertIsNone(self.find_item("member-toggle-" + ids[7], self.editor))
        self.click_in_form("member-toggle-" + ids[-1])
        self.click_in_form("member-up-" + ids[-1])
        order = [*ids[:6], ids[-1], ids[6]]
        self.assertEqual(self.qml_value(self.editor, "members"), order)
        self.assertEqual(limit.property("text"), "2")

        self.click_in_form("route-limit-input")
        QTest.keyClick(self.panel.view, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.panel.view, "1")
        self.click("editor-save")
        self.assertEqual(self.editor.property("issue"), "")
        route = config.load().routes["many-integrations"]
        self.assertEqual(route.members, order)
        self.assertEqual(route.limit, 1)
        value = "library-value-routes-many-integrations"
        self.assertEqual(self.find_item(value).property("text"), "Max 1 concurrent worker")
        members = self.find_item("library-members-many-integrations")
        self.assertEqual(members.property("text"), "8 integrations")
        queue = self.find_item("library-queue-many-integrations")
        self.assertIn("wait in a queue", queue.property("text"))

        self.root.edit("many-integrations")
        self.assertEqual(self.find_item("route-member-search-input").property("text"), "")
        self.assertEqual(limit.property("text"), "1")
        for invalid in ("", "0", "1.5", "2147483648"):
            with self.subTest(invalid=invalid):
                limit.setProperty("text", invalid)
                self.editor.commit(False)
                self.assertIn("1 to 2147483647", self.editor.property("issue"))
                self.assertEqual(config.load().routes["many-integrations"].limit, 1)

        self.click_in_form("route-limit-input")
        QTest.keyClick(self.panel.view, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(self.panel.view, "2147483647")
        self.click("editor-save")
        self.assertEqual(self.editor.property("issue"), "")
        saved = config.load().routes["many-integrations"]
        self.assertEqual(saved.members, order)
        self.assertEqual(saved.limit, 2147483647)
        summary = self.find_item(value)
        self.assertEqual(summary.property("text"), "Max 2147483647 concurrent workers")
        self.assertFalse(summary.property("truncated"))
        self.root.edit("many-integrations")
        self.assertEqual(limit.property("text"), "2147483647")

    def test_change_route_and_target_ids_in_editor(self):
        config.sync_skills(self.panel.settings)
        self.root.setProperty("page", 1)
        self.root.edit("work-neon")
        self.slug.setProperty("text", "work-neon-astra")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        skills = self.home / ".agents/skills"
        self.assertFalse((skills / "work-neon").exists())
        self.assertIn('route="work-neon-astra"', (skills / "work-neon-astra/SKILL.md").read_text())
        self.root.setProperty("page", 2)
        self.root.edit("neon")
        self.slug.setProperty("text", "new-neon")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.assertEqual(config.load().routes["work-neon-astra"].members, ["new-neon"])
        self.assertEqual(config.load().routes["work-mixed"].members, ["glm", "new-neon"])

    def test_duplicate_and_project_permission(self):
        self.root.setProperty("page", 1)
        self.root.edit("")
        self.slug.setProperty("text", "work-glm")
        self.label.setProperty("text", "Changed")
        self.editor.commit(False)
        self.assertIn("already", self.editor.property("issue"))
        self.assertEqual(config.load().routes["work-glm"].name, "GLM")
        self.root.setProperty("page", 3)
        (self.home / ".git").mkdir()
        with patch(
            "agent_routes.desktop.QFileDialog.getExistingDirectory", return_value=str(self.home)
        ):
            self.root.edit("")
        self.editor.commit(False)
        self.assertEqual(config.load().projects, {str(self.home): False})
        self.root.setProperty("page", 4)
        self.root.edit("")
        self.label.setProperty("text", "Agents")
        self.editor.commit(False)
        self.assertEqual(self.panel.windowTitle(), "Agents")

    def test_analytics_and_decisions_refresh_only_on_request(self):
        from PySide6.QtTest import QTest

        from agent_routes import analytics

        self.panel.resize(870, 540)
        with patch.object(analytics, "display", wraps=analytics.display) as display:
            self.click("open-analytics")
            QTest.qWait(260)
            self.assertTrue(self.find_item("analytics-empty").isVisible())
            self.panel.refresh()
            self.app.processEvents()
            self.assertEqual(display.call_count, 1)
            self.click("analytics-close")

        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-mixed", self.home, "review", [jobs.Task(goal="private")])
        key = run["id"]
        report = json.dumps([{
            "severity": "medium", "path": "file.py", "line": 2,
            "risk": "<b>Risk</b>", "evidence": "Details", "reproduction": "Steps",
        }])
        for i in (1, 2):
            folder = jobs.directory(key, i)
            config.write_json(folder / "result.json", {"report": report})
            jobs.event(folder, "state", state="done")
        self.panel.refresh()
        self.app.processEvents()
        self.find_item("monitor").setProperty("selection", f"{key}/1")
        self.click("tab-report")
        self.assertIn("<b>Risk</b>", self.find_item("finding-label-0").property("text"))
        self.click("finding-0-confirmed")
        self.assertTrue(self.find_item("finding-0-confirmed").property("primary"))
        self.assertIn("Details", self.find_item("worker-report").property("text"))
        self.click("open-analytics")
        QTest.qWait(260)
        self.assertEqual(self.find_item("analytics-row-label-0-0").property("text"), "work-mixed")
        detail = "analytics-row-detail-0-0"
        self.assertIn("Confirmed 1", self.find_item(detail).property("text"))
        finding = self.panel.inspect(key, 1)["findings"][0]
        self.assertEqual(self.panel.setFinding(key, 1, finding["id"], "unchecked"), "")
        self.panel.refresh()
        self.app.processEvents()
        self.assertIn("Confirmed 1", self.find_item(detail).property("text"))
        self.click("analytics-refresh")
        self.assertIn("Confirmed 0", self.find_item(detail).property("text"))

    def test_action_error_visible_until_dismissed_and_keeps_context(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        self.panel.setLanguage("ru")
        text = "<b>Diagnostic</b>\n" + "details " * 150
        self.root.showError("Could not stop the worker", "Hermes #1", text)
        QTest.qWait(60)
        popup = self.root.findChild(QObject, "action-error")
        self.assertTrue(popup.property("visible"))
        self.assertIn("остановить", popup.property("title"))
        detail = self.find_item("action-error-detail", popup.property("contentItem"))
        self.assertEqual(detail.property("text"), "Hermes #1\n\n" + text)
        self.assertGreater(detail.width(), 100)
        self.find_item("action-error-dismiss", popup.property("contentItem")).clicked.emit()
        self.assertFalse(popup.property("visible"))

    def test_activity_error_shows_worker_next_step_and_raw_diagnostic(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest

        self.panel.settings.projects[str(self.home)] = True
        config.save(self.panel.settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-mixed", self.home, "review", [jobs.Task(goal="private")])
        key = run["id"]
        diagnostic = "OpenAI API · HTTP 403. unsupported_country_region_territory."
        jobs.event(jobs.directory(key, 1), "state", state="failed", error=diagnostic, blocked_requests=2)
        self.panel.setLanguage("ru")
        self.panel.refresh()
        monitor = self.root.findChild(QObject, "monitor")
        monitor.setProperty("selection", f"{key}/1")
        QTest.qWait(100)
        self.assertTrue(self.find_item("worker-error-card").isVisible())
        self.assertIn("регионе", self.find_item("worker-error-title").property("text"))
        self.assertIn("#1", self.find_item("worker-error-context").property("text"))
        self.assertIn("выберите", self.find_item("worker-error-action").property("text"))
        self.assertEqual(self.find_item("worker-error-raw").property("text"), diagnostic)
        self.assertIn("2", self.find_item("worker-blocked-requests").property("text"))
        self.assertIn("Стоимость", self.find_item("attemptSummary").property("text"))
        self.assertIn("Предпросмотр", self.find_item("retryWorker").property("text"))
        self.click("retryWorker")
        self.assertIn("Дождитесь", self.find_item("retrySummary").property("text"))
        self.assertTrue(monitor.property("canStopRun"))
        self.assertFalse(monitor.property("canStopWorker"))
        self.find_item("worker-error-open-action").clicked.emit()
        self.assertEqual(self.root.property("page"), 2)
        jobs.event(jobs.directory(key, 2), "state", state="interrupted")
        self.root.setProperty("page", 0)
        self.panel.refresh()
        monitor.setProperty("selection", f"{key}/2")
        QTest.qWait(75)
        self.assertIn("итогового статуса", self.find_item("worker-error-title").property("text"))
        self.assertFalse(self.find_item("worker-error-copy").isVisible())
        self.assertFalse(self.find_item("worker-error-raw").isVisible())

    def test_review_hidden_until_all_finish(self):
        from PySide6.QtCore import QObject

        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start(
                "work-mixed", self.home, "review", [jobs.Task(goal="private", title="Review tests")]
            )
        key = run["id"]
        worker = jobs.directory(key, 1)
        jobs.event(worker, "tool", tool="read", files=["folder/x"], status="done")
        jobs.event(worker, "state", state="done")
        config.write_json(worker / "result.json", {"report": "Findings", "files": []})
        self.panel.refresh()
        self.app.processEvents()
        progress = self.root.findChild(QObject, "workerProgress")
        self.assertIsNotNone(progress)
        self.assertEqual(self.panel.workers[0]["task"], "Review tests")
        self.assertTrue(
            all(row["locked"] and not row["review_incomplete"] for row in self.panel.workers)
        )
        self.assertEqual(progress.property("text"), "1 of 2 workers done")
        self.assertNotIn("report", self.panel.inspect(key, 1))
        self.assertEqual(self.panel.perform(key, 2, "stop"), "")
        self.assertTrue((jobs.directory(key, 2) / "cancel").exists())
        jobs.event(jobs.directory(key, 2), "state", state="cancelled")
        # Select the successful worker before the next timer tick. The report
        # and its warning must unlock together even while the list is stale.
        monitor = self.root.findChild(QObject, "monitor")
        monitor.setProperty("selection", f"{key}/1")
        self.app.processEvents()
        inspected = self.panel.inspect(key, 1)
        self.assertEqual(inspected["report"], "Findings")
        self.assertTrue(inspected["review_incomplete"])
        self.assertFalse(inspected["locked"])
        self.assertEqual(progress.property("text"), "1 of 2 reviewers completed successfully")
        self.panel.refresh()
        self.app.processEvents()
        self.assertTrue(
            all(not row["locked"] and row["review_incomplete"] for row in self.panel.workers)
        )
        self.assertEqual(progress.property("text"), "1 of 2 reviewers completed successfully")
        self.assertEqual(self.panel.workers[0]["steps"], [])
        self.assertEqual(self.panel.inspect(key, 1)["report"], "Findings")
        jobs.event(worker, "state", proposal="pending")
        partial = self.panel.inspect(key, 1)
        self.assertEqual(partial["report"], "Findings")
        self.assertEqual(partial["issue"], "Skill draft unavailable")
        self.assertEqual(partial["steps"][0]["file"], "x")
        (worker / "result.json").write_text("broken")
        self.assertEqual(self.panel.inspect(key, 1)["steps"], partial["steps"])

    def test_long_incomplete_review_keeps_report_reachable(self):
        self.panel.resize(870, 540)
        self.panel.timer.stop()
        run = "0123456789abcdef"
        detail = {
            "count": 64, "completed": 1, "review_incomplete": True, "report": "Response",
            "missingReviewers": ", ".join(f"Long reviewer name {n} (cancelled)" for n in range(63)),
        }
        with patch("agent_routes.desktop.operations.inspect", return_value=detail):
            self.panel._rows = [{
                "key": run + "/1", "run": run, "worker": 1, "name": "First", "task": "Review",
                "state": "done", "live": False, "phase": "review", "started": time.time(),
            }]
            self.panel.historyChanged.emit()
            self.app.processEvents()
            self.click("tab-report")
            self.assertTrue(self.find_item("missingReviewers").property("truncated"))
            self.assertGreater(self.find_item("inspector-scroll").height(), 40)
            self.assertEqual(self.find_item("worker-report").property("text"), "Response")

    def test_queued_worker_presentation_and_cancellation(self):
        from agent_routes.desktop import badge

        self.panel.resize(870, 540)
        self.panel.timer.stop()
        run = "0123456789abcdef"
        base = {
            "run": run, "live": True, "phase": "implement", "count": 2, "completed": 0,
            "name": "Test integration", "started": time.time(),
        }
        active = {**base, "key": f"{run}/1", "worker": 1, "state": "working", "task": "First task"}
        queued = {**base, "key": f"{run}/2", "worker": 2, "state": "queued", "task": "Second task"}
        with (
            patch("agent_routes.desktop.operations.inspect", return_value={"count": 2, "completed": 0}),
            patch.object(jobs, "cancel") as cancel,
        ):
            with patch("agent_routes.desktop.badge", wraps=badge) as draw:
                self.panel._rows = [queued]
                self.panel._refresh_workers()
                self.assertEqual(draw.call_args.args[0], 0)
                self.assertEqual(draw.call_args.args[3], 1)
                self.assertIn("0 running · 1 queued", self.panel.tray.toolTip())
                self.panel._rows = [active, queued]
                self.panel._refresh_workers()
                self.assertEqual(draw.call_args.args[0], 1)
                self.assertIn("1 running · 1 queued", self.panel.tray.toolTip())
            self.panel.historyChanged.emit()
            self.click(f"activity-worker-{run}/2")
            self.assertEqual(self.find_item("activity-group-0").property("text"), "1 running · 1 queued")
            self.assertTrue(self.find_item(f"activity-state-{run}/2").property("text").startswith("Queued"))
            self.assertEqual(self.find_item("workerState").property("text"), "Queued")
            note = self.find_item("workerQueueNote")
            self.assertTrue(note.isVisible())
            self.assertEqual(note.property("text"), "Waiting for a worker slot")
            self.assertFalse(self.find_item("retrySummary").isVisible())
            self.assertTrue(self.find_item("stopRun").isVisible())
            stop = self.find_item("stopWorker")
            self.assertEqual(stop.property("text"), "Cancel queued worker")
            self.click("stopWorker")
            cancel.assert_not_called()
            self.assertEqual(stop.property("text"), "Confirm cancellation")
            self.click("stopWorker")
            cancel.assert_called_once_with(run, 2)

            self.panel._rows = [active, {**queued, "live": False, "state": "cancelled"}]
            self.panel.historyChanged.emit()
            self.app.processEvents()
            self.assertFalse(stop.isVisible())
            self.assertIn("Cancelled", self.find_item("workerState").property("text"))
            self.click(f"activity-worker-{run}/1")
            self.assertEqual(stop.property("text"), "Stop worker")

    def test_older_active_worker_survives_newer_finished_runs(self):
        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        self.enterContext(patch.object(jobs, "launch_cli"))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        base = int(time.time()) - 100

        def start(index):
            stamp = base + index
            with patch.object(jobs.time, "time", return_value=stamp):
                run = jobs.start("work-glm", self.home, "investigate", [jobs.Task(goal="check")])
            batch = jobs.directory(run["id"])
            os.utime(batch / "run.json", (stamp, stamp))
            os.utime(history.RUNS, (stamp, stamp))
            return batch

        old = start(0)
        lock = self.enterContext((old / "running").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        jobs.event(old / "1", "state", state="working")
        newer = []
        for i in range(1, 27):
            batch = start(i)
            jobs.event(batch / "1", "state", state="done")
            newer.insert(0, batch.name)
            if i >= 24:
                self.panel.refresh()
                self.app.processEvents()
                rows = self.panel.workers
                self.assertEqual([row["run"] for row in rows], [old.name, *newer[:25]])
                self.assertTrue(rows[0]["live"])
                self.assertEqual(self.root.property("running"), 1)
                self.assertEqual(self.panel.tray.toolTip(), "Agent Routes · 1 running")

        self.click("stopWorker")
        self.assertFalse((old / "1/cancel").exists())
        self.click("stopWorker")
        self.assertTrue((old / "1/cancel").exists())
        self.assertFalse(any((jobs.directory(rid, 1) / "cancel").exists() for rid in newer))

        jobs.event(old / "1", "state", state="cancelled")
        self.panel.refresh()
        self.assertEqual([row["run"] for row in self.panel.workers], newer[:25])
        self.assertEqual(self.root.property("running"), 0)
        self.assertEqual(self.panel.tray.toolTip(), "Agent Routes · 0 running")

    def test_proposal_decisions_refresh_immediately(self):
        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        (self.home / ".hermes/profiles/work").mkdir(parents=True)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            tasks = [jobs.Task(goal="check")] * 3
            key = jobs.start("work-glm", self.home, "investigate", tasks)["id"]
        for number in (1, 2, 3):
            jobs.event(jobs.directory(key, number), "state", state="done")
        self.panel.refresh()
        for number in (1, 2, 3):
            jobs.propose(key, number, f"draft-{number}", "Reusable procedure", "Check the diff.")
        config.atomic(history.STATE / "show", "panel")
        self.panel.refresh()
        self.assertEqual([w["proposal"] for w in self.panel.workers], ["pending"] * 3)
        self.assertEqual(self.panel.perform(key, 1, "accept"), "")
        self.assertEqual(self.panel.perform(key, 2, "reject"), "")
        jobs.decide(key, 3, False)  # Another client decided before the panel refreshed.
        self.assertIn("already reviewed", self.panel.perform(key, 3, "accept"))
        self.assertEqual([w["proposal"] for w in self.panel.workers], ["saved", "dismissed", "dismissed"])

    @patch("sys.platform", "linux")
    def test_shell_palette_tracks_changes(self):
        config.write_json(
            self.home / "cache/ryoku/colors.json", {"primary": "#787878", "bad": "broken"}
        )
        self.panel.refresh_colors()
        self.assertEqual(self.panel.colors, {"primary": "#787878"})
        config.write_json(self.home / "ryoku/shell.json", {"themePalette": {"primary": "#929292"}})
        self.panel.refresh_colors()
        self.assertEqual(self.panel.colors, {"primary": "#929292"})
        with patch("sys.platform", "darwin"):
            self.panel.refresh_colors()
            self.assertEqual(self.panel.colors, {})

    def test_activity_tokens_are_distinct_from_context(self):
        from PySide6.QtCore import QObject

        self.panel.resize(870, 540)
        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            key = jobs.start("work-glm", self.home, "investigate", [jobs.Task(goal="check")])["id"]
        worker = jobs.directory(key, 1)
        jobs.event(worker, "usage", used=42000, size=200000)
        self.panel.refresh()
        self.app.processEvents()
        summary = self.root.findChild(QObject, "workerTokensSummary")
        context = self.root.findChild(QObject, "workerContext")
        self.assertTrue(summary.isVisible())
        self.assertEqual(summary.property("text"), "—")
        self.assertEqual(context.property("text"), "Context   42,000 / 200,000")

        jobs.event(
            worker, "tokens", turn=1, input_tokens=125400, output_tokens=14820,
            cached_input_tokens=98300, reasoning_output_tokens=0,
        )
        self.panel.refresh()
        self.app.processEvents()
        self.assertEqual(
            summary.property("text"), "125,400 in (98,300 cached)  ·  14,820 out (0 reasoning)"
        )
        self.assertFalse(summary.property("truncated"))
        jobs.event(worker, "tokens", turn=2, input_tokens=0)
        jobs.event(worker, "state", state="failed")
        self.panel.refresh()
        self.app.processEvents()
        self.assertEqual(summary.property("text"), "Partial  ·  125,400 in  ·  14,820 out")
        self.assertEqual(context.property("text"), "Context   42,000 / 200,000")

    def test_route_review_policy_mode_and_roles(self):
        self.panel.resize(870, 540)
        self.click("nav-routes")
        self.root.edit("work-mixed")
        self.app.processEvents()
        self.assertEqual(self.editor.property("reviewPolicy"), "always")
        self.assertEqual(self.editor.property("reviewMode"), "independent")
        self.assertEqual(self.qml_value(self.editor, "reviewRoles"), {})

        self.click_in_form("review-policy-manual")
        self.assertEqual(self.editor.property("reviewPolicy"), "manual")
        self.click_in_form("review-mode-specialized")
        self.assertEqual(self.editor.property("reviewMode"), "specialized")
        self.click_in_form("route-inspect-glm")
        self.click_in_form("member-role-glm-security")
        self.click_in_form("route-inspect-neon")
        self.click_in_form("member-role-neon-testing")
        self.assertEqual(
            self.qml_value(self.editor, "reviewRoles"),
            {"glm": "security", "neon": "testing"},
        )

        # Reordering and toggling review mode retain assigned roles.
        self.click_in_form("member-down-glm")
        self.assertEqual(self.qml_value(self.editor, "members"), ["neon", "glm"])
        self.assertEqual(
            self.qml_value(self.editor, "reviewRoles"),
            {"glm": "security", "neon": "testing"},
        )
        self.click_in_form("review-mode-independent")
        self.click_in_form("review-mode-specialized")
        self.assertEqual(
            self.qml_value(self.editor, "reviewRoles"),
            {"glm": "security", "neon": "testing"},
        )

        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        route = config.load().routes["work-mixed"]
        self.assertEqual(route.members, ["neon", "glm"])
        self.assertEqual(route.review_policy, "manual")
        self.assertEqual(route.review_mode, "specialized")
        self.assertEqual(route.review_roles, {"glm": "security", "neon": "testing"})

        self.app.processEvents()
        detail = self.find_item("library-detail-routes-work-mixed")
        describe = self.find_item("library-describe-routes-work-mixed")
        self.assertIsNotNone(detail)
        self.assertIsNotNone(describe)
        self.assertIn("Manual", detail.property("text"))
        self.assertIn("Specialized", detail.property("text"))
        self.assertIn("Antigravity (Testing)", describe.property("text"))
        self.assertIn("Hermes (Security)", describe.property("text"))

        # General clears a role and removing a member removes dangling role entries.
        self.root.edit("work-mixed")
        self.click_in_form("route-inspect-neon")
        self.click_in_form("member-role-neon-general")
        self.click_in_form("member-toggle-glm")
        self.assertEqual(self.qml_value(self.editor, "members"), ["neon"])
        self.assertEqual(self.qml_value(self.editor, "reviewRoles"), {})
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        updated = config.load().routes["work-mixed"]
        self.assertEqual(updated.members, ["neon"])
        self.assertEqual(updated.review_roles, {})

    def test_integration_proxy_editor(self):
        self.panel.resize(870, 540)
        self.click("nav-targets")
        self.root.edit("glm")
        self.app.processEvents()
        network = self.find_item("relay-network", self.editor)
        address = self.find_item("relay-proxy", self.editor)
        self.assertEqual(network.property("value"), "Default")
        self.assertFalse(address.isVisible())
        self.click_in_form("relay-network-Proxy")
        self.assertTrue(address.isVisible())
        self.editor.commit(False)
        self.assertIn("proxy", self.editor.property("issue"))
        address.setProperty("text", "http://user:private@localhost:3128")
        self.editor.commit(False)
        self.assertTrue(self.editor.property("issue"))
        self.assertNotIn("private", self.editor.property("issue"))
        self.assertEqual(config.load().targets["glm"].proxy, "default")
        address.setProperty("text", " @work ")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.assertEqual(config.load().targets["glm"].proxy, "@work")
        self.app.processEvents()
        self.assertIn("@work", self.find_item("library-detail-targets-glm").property("text"))

        self.root.edit("glm")
        self.app.processEvents()
        self.assertEqual(address.property("text"), "@work")
        self.click_in_form("relay-network-Direct")
        self.assertFalse(address.isVisible())
        self.editor.commit(False)
        self.assertEqual(config.load().targets["glm"].proxy, "direct")
        self.root.edit("glm")
        self.click_in_form("client-Codex")
        self.assertFalse(network.isVisible())
        self.click_in_form("client-OpenCode")
        self.assertTrue(network.isVisible())
        self.assertEqual(network.property("value"), "Default")

    def test_target_phase_effort_and_client_rules(self):
        from PySide6.QtCore import QObject

        self.panel.resize(870, 540)
        self.click("nav-targets")
        self.root.edit("glm")
        self.app.processEvents()
        impl = self.find_item("effort-implement", self.editor)
        inv = self.find_item("effort-investigate", self.editor)
        rev = self.find_item("effort-review", self.editor)
        self.assertEqual(impl.property("value"), "high")
        self.assertEqual(inv.property("value"), "max")
        self.assertEqual(rev.property("value"), "max")

        self.click_in_form("effort-implement-medium")
        self.click_in_form("effort-investigate-low")
        self.click_in_form("effort-review-xhigh")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        target = config.load().targets["glm"]
        self.assertEqual(
            target.phase_effort,
            {"implement": "medium", "investigate": "low", "review": "xhigh"},
        )
        self.assertEqual(target.effort, "high")
        self.assertEqual(target.deep, "max")

        self.app.processEvents()
        detail = self.find_item("library-detail-targets-glm")
        self.assertIsNotNone(detail)
        self.assertEqual(detail.property("text"), "Build medium · Investigate low · Review xhigh")
        self.assertFalse(detail.property("truncated"))

        # Switching clients resets invalid selections while preserving valid ones.
        self.root.edit("")
        self.click_in_form("client-OpenCode")
        self.assertEqual(impl.property("value"), "default")
        self.assertEqual(inv.property("value"), "default")
        self.assertEqual(rev.property("value"), "default")
        self.click_in_form("effort-investigate-medium")
        self.click_in_form("effort-review-max")
        self.click_in_form("client-Codex")
        self.assertEqual(impl.property("value"), "high")
        self.assertEqual(inv.property("value"), "medium")
        self.assertEqual(rev.property("value"), "xhigh")
        self.slug.setProperty("text", "codex-test")
        self.editor.findChild(QObject, "model").setProperty("text", "gpt-5")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        codex = config.load().targets["codex-test"]
        self.assertEqual(codex.kind, "codex")
        self.assertEqual(
            codex.phase_effort,
            {"implement": "high", "investigate": "medium", "review": "xhigh"},
        )

        self.root.edit("codex-test")
        self.click_in_form("client-Z.ai")
        self.assertFalse(impl.isVisible())
        self.assertEqual(impl.property("value"), "default")
        self.assertEqual(inv.property("value"), "default")
        self.assertEqual(rev.property("value"), "default")
        self.click_in_form("client-Hermes")
        self.assertTrue(impl.isVisible())
        self.assertEqual(impl.property("value"), "high")
        self.assertEqual(inv.property("value"), "max")
        self.assertEqual(rev.property("value"), "max")

    def test_editing_one_phase_preserves_other_fallbacks(self):
        self.root.setProperty("page", 2)
        self.root.edit("glm")
        self.click_in_form("effort-investigate-medium")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        target = config.load().targets["glm"]
        self.assertEqual(target.phase_effort, {"investigate": "medium"})
        self.assertEqual((target.effort, target.deep), ("high", "max"))
        self.root.edit("glm")
        self.label.setProperty("text", "Updated")
        self.editor.commit(False)
        self.assertEqual(config.load().targets["glm"].phase_effort, {"investigate": "medium"})
        self.root.edit("glm")
        self.click_in_form("client-OpenCode")
        for phase in ("implement", "investigate", "review"):
            self.assertEqual(self.find_item("effort-" + phase, self.editor).property("value"), "default")

    def test_inspector_shows_review_role_and_scope(self):
        from PySide6.QtCore import QObject

        self.panel.resize(870, 540)
        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        settings.routes["work-mixed"].review_mode = "specialized"
        settings.routes["work-mixed"].review_roles = {"glm": "security"}
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start(
                "work-mixed", self.home, "review", [jobs.Task(goal="check", title="Review diff")]
            )
        key = run["id"]
        self.panel.refresh()
        self.app.processEvents()

        monitor = self.root.findChild(QObject, "monitor")
        review_summary = self.root.findChild(QObject, "workerReviewSummary")
        self.assertIsNotNone(review_summary)

        monitor.setProperty("selection", f"{key}/1")
        self.app.processEvents()
        self.assertTrue(review_summary.isVisible())
        self.assertEqual(review_summary.property("text"), "Security  ·  Full diff")

        # Snapshot publication updates the run, without rewriting the worker states.
        path = jobs.directory(key) / "run.json"
        config.write_json(path, {**history.read_json(path), "diff_bytes": 2048})
        self.panel.refresh()
        self.app.processEvents()
        self.assertEqual(review_summary.property("text"), "Security  ·  Full diff (2 KB)")
        self.assertFalse(review_summary.property("truncated"))

        monitor.setProperty("selection", f"{key}/2")
        self.app.processEvents()
        self.assertTrue(review_summary.isVisible())
        self.assertEqual(review_summary.property("text"), "General  ·  Full diff (2 KB)")

        config.write_json(path, {**history.read_json(path), "diff_bytes": 0})
        self.panel.refresh()
        self.app.processEvents()
        self.assertEqual(review_summary.property("text"), "General  ·  Full diff (0 B)")

        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            inv = jobs.start(
                "work-glm", self.home, "investigate", [jobs.Task(goal="check", title="Check bug")]
            )
        self.panel.refresh()
        self.app.processEvents()
        monitor.setProperty("selection", f"{inv['id']}/1")
        self.app.processEvents()
        self.assertFalse(review_summary.isVisible())
