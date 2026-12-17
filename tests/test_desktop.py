"""Exercise the actual Qt Quick editor and worker detail without user settings."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history, jobs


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
        self.panel.show()
        self.addCleanup(self.close_panel)
        self.root = self.panel.view.rootObject()
        self.editor = self.root.findChild(QObject, "editor")
        self.slug = self.editor.findChild(QObject, "slug")
        self.label = self.editor.findChild(QObject, "label")
        self.app.processEvents()

    def close_panel(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def click(self, name):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtTest import QTest

        QTest.qWait(260)
        items = [self.root]
        while items:
            item = items.pop()
            if item.objectName() == name:
                self.assertTrue(item.isVisible() and item.isEnabled(), name)
                center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
                QTest.mouseClick(self.panel.view, Qt.LeftButton, Qt.NoModifier, center.toPoint())
                self.app.processEvents()
                return
            items.extend(item.childItems())
        self.fail(f"Button missing: {name}")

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
        self.editor.commit(False)
        self.assertEqual(self.panel.settings.targets["zai"].kind, "zai")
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

    def test_review_hidden_until_all_finish(self):
        settings = self.panel.settings
        settings.projects[str(self.home)] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start(
                "work-mixed", self.home, "review", [jobs.Task(goal="private", title="Review tests")]
            )
        key = run["id"]
        worker = jobs.directory(key, 1)
        jobs.event(worker, "state", state="done")
        config.write_json(worker / "result.json", {"report": "Findings", "files": []})
        self.panel.refresh()
        self.assertEqual(self.panel.workers[0]["task"], "Review tests")
        self.assertNotIn("report", self.panel.inspect(key, 1))
        self.assertEqual(self.panel.perform(key, 2, "stop"), "")
        self.assertTrue((jobs.directory(key, 2) / "cancel").exists())
        jobs.event(jobs.directory(key, 2), "state", state="cancelled")
        self.panel.refresh()
        self.assertEqual(self.panel.inspect(key, 1)["report"], "Findings")
        jobs.event(worker, "tool", tool="read", files=["folder/x"], status="done")
        jobs.event(worker, "state", proposal="pending")
        partial = self.panel.inspect(key, 1)
        self.assertEqual(partial["report"], "Findings")
        self.assertEqual(partial["issue"], "Skill draft unavailable")
        self.assertEqual(partial["steps"][0]["file"], "x")
        (worker / "result.json").write_text("broken")
        self.assertEqual(self.panel.inspect(key, 1)["steps"], partial["steps"])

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
