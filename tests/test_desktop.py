"""Exercise the actual forms without accessing a user's settings."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
class PanelTest(unittest.TestCase):
    def test_create_route_and_rename_integration(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import (
            QApplication,
            QDialogButtonBox,
            QLineEdit,
            QListWidget,
        )

        from agent_routes.desktop import Panel

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(tmp)
        self.enterContext(
            patch.multiple(config, HOME=root, CONFIG=root / "config.json")
        )
        self.enterContext(patch.multiple(history, STATE=root / "state", RUNS=root / "runs"))
        self.enterContext(patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}))
        s = config.defaults()
        s.tray = False
        config.save(s)
        app = QApplication.instance() or QApplication([])
        p = Panel()
        p.show()
        config.atomic(history.STATE / "show", "routes")
        p.refresh()
        self.assertEqual(p.tabs.currentIndex(), 1)
        self.assertFalse((history.STATE / "show").exists())

        def fill_dialog():
            dialog = app.activeModalWidget()
            fields = dialog.findChildren(QLineEdit)
            if fields[0].isEnabled():
                fields[0].setText("test-route")
                fields[1].setText("Trial")
                dialog.findChild(QListWidget).item(0).setCheckState(Qt.CheckState.Checked)
            else:
                fields[1].setText("Reviewer")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

        QTimer.singleShot(20, fill_dialog)
        p.edit("routes", True)
        self.assertEqual(config.load().routes["test-route"].members, ["glm"])
        self.assertTrue((root / ".agents/skills/test-route/SKILL.md").is_file())
        p.tables["targets"].selectRow(0)
        QTimer.singleShot(20, fill_dialog)
        p.edit("targets")
        self.assertEqual(config.load().targets["glm"].name, "Reviewer")
        p.close()
