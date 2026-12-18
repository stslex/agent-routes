"""Exercise the Qt model picker with fake discovery and a temporary catalog."""

import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent_routes
from agent_routes import config, history


def choice(model_id, source, levels=(), name="Same name"):
    return {"id": model_id, "name": name, "source": source, "levels": list(levels)}


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
class ModelPickerTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QApplication

        from agent_routes.desktop import Panel

        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(config, HOME=home, CONFIG=home / "config.json"))
        self.enterContext(patch.multiple(history, STATE=home / "state", RUNS=home / "runs"))
        self.enterContext(patch.dict(os.environ, {
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "XDG_CONFIG_HOME": str(home),
            "XDG_CACHE_HOME": str(home / "cache"),
        }))
        self.enterContext(patch.object(
            agent_routes, "models", SimpleNamespace(discover=self.discover), create=True
        ))

        settings = config.defaults()
        settings.tray = False
        settings.targets["relay"] = config.Target(
            name="Relay", kind="hermes", model="saved-manual", profile="default", codex_login=True,
            phase_effort={"implement": "high", "investigate": "medium", "review": "xhigh"},
        )
        settings.targets["google"] = config.Target(
            name="Google", kind="agy", model="gemini-manual", google_login=True,
        )
        config.save(settings)

        self.calls = []
        fixture = Path(__file__).parent / "fixtures" / "model-choices.json"
        self.local = json.loads(fixture.read_text())["choices"]
        self.refresh = lambda: {"choices": [], "reason": ""}
        self.app = QApplication.instance() or QApplication([])
        self.panel = Panel()
        self.addCleanup(self.close_panel)
        self.panel.show()
        self.root = self.panel.view.rootObject()
        self.root.setProperty("page", 2)
        self.editor = self.root.findChild(QObject, "editor")
        self.model = self.editor.findChild(QObject, "model")

    def close_panel(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def discover(self, kind, **options):
        self.calls.append((kind, options, threading.get_ident()))
        if options["refresh"]:
            return self.refresh()
        return {"choices": self.local, "reason": ""}

    def wait_for(self, condition):
        from PySide6.QtTest import QTest

        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def hold_refresh(self, result):
        release = threading.Event()
        started = threading.Event()
        self.addCleanup(release.set)

        def refresh():
            started.set()
            release.wait(5)
            return result

        self.refresh = refresh
        return started, release

    def test_local_choices_exact_ids_and_model_efforts(self):
        from PySide6.QtCore import QObject

        self.root.edit("relay")
        self.assertEqual(self.calls[0][:2], ("hermes", {
            "profile": "default", "codex_login": True, "google_login": False, "refresh": False,
        }))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.model.property("text"), "saved-manual")
        picker = self.editor.findChild(QObject, "model-picker")
        self.assertEqual(picker.property("count"), 3)
        rows = self.editor.property("modelChoices")
        if hasattr(rows, "toVariant"):
            rows = rows.toVariant()
        self.assertEqual([row["name"] for row in rows[:2]], ["Same name", "Same name"])
        self.assertEqual([row["id"] for row in rows[:2]], ["local/model", "local/other"])
        source = self.editor.findChild(QObject, "selected-model-source")
        self.editor.chooseModel("local/model")
        self.assertEqual(source.property("text"), "Saved default")

        self.editor.chooseModel("local/other")
        self.assertEqual(source.property("text"), "Example")
        self.editor.commit(False)
        self.assertIn("supported effort", self.editor.property("issue"))
        self.assertEqual(config.load().targets["relay"].model, "saved-manual")
        for phase in ("implement", "investigate", "review"):
            self.editor.findChild(QObject, "effort-" + phase).setProperty("value", "low")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        target = config.load().targets["relay"]
        self.assertEqual(target.model, "local/other")
        self.assertTrue(target.codex_login)
        self.assertEqual((target.effort, target.deep), ("low", "low"))
        self.assertEqual([target.level(phase) for phase in ("implement", "investigate", "review")],
                         ["low", "low", "low"])

    def test_refreshed_metadata_blocks_incompatible_route_without_changing_efforts(self):
        from PySide6.QtCore import QObject

        self.panel.settings.routes["custom"] = config.Route(
            name="Custom", members=["relay"], member_effort={"relay": {"review": "low"}},
        )
        config.save(self.panel.settings)
        self.panel.catalogChanged.emit()
        self.root.edit("relay")
        self.refresh = lambda: {"choices": [choice("saved-manual", "listing", ["low"])], "reason": ""}
        self.editor.requestModelRefresh()
        self.wait_for(lambda: not self.editor.property("modelsLoading"))
        for phase, level in (("implement", "high"), ("investigate", "medium"), ("review", "xhigh")):
            self.assertEqual(self.editor.findChild(QObject, "effort-" + phase).property("value"), level)
        self.editor.commit(False)
        self.assertIn("supported effort", self.editor.property("issue"))
        self.editor.chooseModel(self.local[-1]["id"])
        self.editor.commit(False)
        self.assertIn("$custom", self.editor.property("issue"))
        self.assertEqual(config.load().targets["relay"].model, "saved-manual")
        self.model.setProperty("text", "local/model ")
        self.editor.commit(False)
        self.assertIn("spaces", self.editor.property("issue"))
        self.editor.open("routes", "custom")
        self.editor.clearMemberEffort("relay")
        self.editor.commit(False)
        self.assertEqual(config.load().routes["custom"].member_effort, {})

    def test_keyboard_selection_and_long_id_round_trip(self):
        from PySide6.QtCore import QObject, Qt
        from PySide6.QtTest import QTest

        self.panel.resize(870, 540)
        self.root.edit("relay")
        picker = self.editor.findChild(QObject, "model-picker")
        self.wait_for(lambda: self.editor.property("reveal") == 1)
        picker.forceActiveFocus()
        QTest.keyClick(self.panel.view, Qt.Key_End)
        long_id = self.local[-1]["id"]
        self.assertEqual(self.model.property("text"), long_id)
        QTest.keyClick(self.panel.view, Qt.Key_Tab)
        self.assertFalse(picker.hasActiveFocus())
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.root.edit("relay")
        self.assertEqual(self.model.property("text"), long_id)
        self.assertEqual(config.load().targets["relay"].model, long_id)

    def test_refresh_runs_off_ui_thread_and_preserves_manual_text(self):
        from PySide6.QtCore import QObject

        started, release = self.hold_refresh({
            "choices": [choice("remote/model", "listing")], "reason": "",
        })
        catalog_before = config.CONFIG.read_bytes()
        self.root.edit("google")
        self.editor.requestModelRefresh()
        self.wait_for(started.is_set)
        self.assertTrue(self.editor.property("modelsLoading"))
        self.assertEqual(self.calls[-1][:2], ("agy", {
            "profile": "default", "codex_login": False, "google_login": True, "refresh": True,
        }))
        self.assertNotEqual(self.calls[-1][2], threading.get_ident())
        self.model.setProperty("text", "my-exact-id")
        release.set()

        self.wait_for(lambda: not self.editor.property("modelsLoading"))
        self.assertEqual(self.model.property("text"), "my-exact-id")
        self.assertEqual(self.editor.findChild(QObject, "model-picker").property("count"), 4)
        self.assertEqual(config.CONFIG.read_bytes(), catalog_before)
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        target = config.load().targets["google"]
        self.assertEqual(target.model, "my-exact-id")
        self.assertTrue(target.google_login)

    def test_discards_refresh_after_profile_change_and_reopen(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QSignalSpy

        started, release = self.hold_refresh({
            "choices": [choice("stale/model", "confirmed", ["low"])], "reason": "Outdated",
        })
        replies = QSignalSpy(self.panel.modelChoicesReady)
        self.root.edit("relay")
        self.editor.requestModelRefresh()
        self.wait_for(started.is_set)
        self.editor.findChild(QObject, "hermes-profile").setProperty("text", "another")
        self.assertEqual(self.calls[-1][:2], ("hermes", {
            "profile": "another", "codex_login": True, "google_login": False, "refresh": False,
        }))
        self.assertFalse(self.editor.property("modelsLoading"))
        release.set()
        self.wait_for(lambda: replies.count() == 1)
        self.assertEqual(self.editor.property("modelReason"), "")

        started, release = self.hold_refresh({
            "choices": [choice("second-stale/model", "listing")], "reason": "Outdated",
        })
        self.editor.requestModelRefresh()
        self.wait_for(started.is_set)
        self.editor.setProperty("shown", False)
        self.root.edit("google")
        release.set()

        self.wait_for(lambda: replies.count() == 2)
        self.assertEqual(self.model.property("text"), "gemini-manual")
        self.assertEqual(self.editor.property("modelReason"), "")
        self.assertEqual(self.editor.findChild(QObject, "model-picker").property("count"), 3)

    def test_empty_and_failed_discovery_keep_manual_fallback(self):
        from PySide6.QtCore import QObject

        def fail():
            raise OSError("raw provider error")

        self.local = []
        self.refresh = fail
        self.root.edit("relay")
        status = self.editor.findChild(QObject, "model-status")
        self.assertEqual(status.property("text"), "No model choices available.")
        self.editor.requestModelRefresh()
        self.wait_for(lambda: not self.editor.property("modelsLoading"))
        self.assertEqual(status.property("text"), "Could not refresh model choices.")
        self.assertEqual(self.model.property("text"), "saved-manual")
        self.editor.commit(False)
        self.assertEqual(self.editor.property("issue"), "")
        self.assertTrue(config.load().targets["relay"].codex_login)
