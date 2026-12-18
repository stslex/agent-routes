"""Exercise the actual Qt Quick editor and worker detail without user settings."""

import fcntl
import importlib.util
import os
import tempfile
import time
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
        self.assertEqual(progress.property("text"), "Incomplete review · 1/2")
        self.panel.refresh()
        self.app.processEvents()
        self.assertTrue(
            all(not row["locked"] and row["review_incomplete"] for row in self.panel.workers)
        )
        self.assertEqual(progress.property("text"), "Incomplete review · 1/2")
        self.assertEqual(self.panel.workers[0]["steps"], [])
        self.assertEqual(self.panel.inspect(key, 1)["report"], "Findings")
        jobs.event(worker, "state", proposal="pending")
        partial = self.panel.inspect(key, 1)
        self.assertEqual(partial["report"], "Findings")
        self.assertEqual(partial["issue"], "Skill draft unavailable")
        self.assertEqual(partial["steps"][0]["file"], "x")
        (worker / "result.json").write_text("broken")
        self.assertEqual(self.panel.inspect(key, 1)["steps"], partial["steps"])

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
