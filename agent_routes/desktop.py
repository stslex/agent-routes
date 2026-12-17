"""Native Qt Quick monitor. The panel reads local history and never calls providers."""

import fcntl
import json
import os
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Property, QRect, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMenu,
    QSystemTrayIcon,
)

from . import activity, clients, config, history, hosts, jobs


def _read(path):
    try:
        if not path.is_file() or path.stat().st_size > 2 * 1024**2:
            return {}
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def system_colors():
    """Follow a local shell palette when available, otherwise delegate to Qt."""
    settings = Path(os.getenv("XDG_CONFIG_HOME") or config.HOME / ".config") / "ryoku"
    cache = Path(os.getenv("XDG_CACHE_HOME") or config.HOME / ".cache") / "ryoku"
    palette = _read(settings / "shell.json").get("themePalette")
    if not palette and _read(settings / "theme.json").get("followWallpaper", True):
        palette = _read(cache / "colors.json")
    if not isinstance(palette, dict):
        return {}
    return {k: v for k, v in palette.items() if isinstance(v, str) and QColor.isValidColorName(v)}


def badge(count, failure, ink):
    image = QPixmap(64, 64)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(ink, 5))
        if count or failure:
            text = (str(count) if count else "") + ("!" if failure else "")
            font = QFont("Inter", -1, QFont.Weight.Bold)
            font.setPixelSize(min(48, 86 // len(text)))
            p.setFont(font)
            p.drawText(QRect(0, 0, 64, 64), Qt.AlignmentFlag.AlignCenter, text)
        else:
            for x, y in [(14, 14), (50, 14), (32, 50)]:
                p.drawEllipse(x - 7, y - 7, 14, 14)
            p.drawLine(14, 21, 14, 32)
            p.drawLine(50, 21, 50, 32)
            p.drawLine(14, 32, 50, 32)
            p.drawLine(32, 32, 32, 43)
    return QIcon(image)


def worker_row(run, worker):
    live = worker["state"] not in history.DONE
    end = worker.get("finished_at") or worker["updated"]
    return {
        **worker,
        **activity.details(run, worker),
        "run": run["id"],
        "key": f"{run['id']}/{worker['worker']}",
        "route": run["name"],
        "host": {"agy": "Antigravity", "opencode": "OpenCode", "zcode": "ZCode"}.get(
            run.get("host"), "Codex"
        ),
        "phase": run["phase"],
        "live": live,
        "duration": max(0, int(end - run["created"])),
        "completed": run["completed"],
        "count": run["count"],
        "locked": run["phase"] == "review" and not run["finished"],
    }


class Panel(QMainWindow):
    catalogChanged = Signal()
    historyChanged = Signal()
    colorsChanged = Signal()
    hostsChanged = Signal()

    def __init__(self):
        super().__init__()
        self.settings = config.load()
        self._colors = system_colors()
        self._rows = []
        self._hosts = []
        self._snapshot = None
        self._icon = None
        self.setMinimumSize(870, 540)
        self.resize(990, 648)
        self.tray = QSystemTrayIcon(self)
        self.tray.activated.connect(lambda _: self.reveal())
        self.menu = QMenu(self)
        self.menu.addAction("Open panel", self.reveal)
        self.menu.addAction("Quit indicator", QApplication.quit)
        self.tray.setContextMenu(self.menu)
        self.view = QQuickWidget(self)
        self.view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self.setCentralWidget(self.view)
        self.view.setInitialProperties({"bridge": self})
        self.view.setSource(QUrl.fromLocalFile(str(Path(__file__).with_name("ui") / "App.qml")))
        if self.view.status() == QQuickWidget.Status.Error:
            raise RuntimeError("\n".join(e.toString() for e in self.view.errors()))
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.theme_timer = QTimer(self)
        self.theme_timer.timeout.connect(self.refresh_colors)
        self.theme_timer.start(3000)

    @Property("QVariantMap", notify=catalogChanged)
    def catalog(self):
        return self.settings.model_dump()

    @Property("QVariantList", notify=hostsChanged)
    def mcpHosts(self):
        return self._hosts

    @Slot()
    def detectHosts(self):
        self._hosts = hosts.detect(hosts.launcher())
        self.hostsChanged.emit()

    @Slot(str, result=str)
    def installHost(self, host):
        try:
            hosts.install(host, hosts.launcher())
        except ValueError as exc:
            return str(exc)
        except OSError:
            return "Cannot update this file. Check write permissions and retry."
        finally:
            self.detectHosts()
        return ""

    @Slot(str, result=str)
    def suggestModel(self, kind):
        return clients.suggestion(kind)

    @Property("QVariantMap", notify=colorsChanged)
    def colors(self):
        return self._colors

    @Property("QVariantList", notify=historyChanged)
    def workers(self):
        return self._rows

    def refresh_colors(self):
        palette = system_colors()
        if self._colors != palette:
            self._colors = palette
            self.colorsChanged.emit()
            self._icon = None

    @Slot(result=str)
    def chooseProject(self):
        value = QFileDialog.getExistingDirectory(self, "Choose a Git repository")
        return str(Path(value).resolve()) if value else ""

    @Slot(str, str, str, "QVariantMap", result=str)
    def saveEntry(self, group, key, operation, data):
        values = self.settings.model_dump()
        try:
            if group == "preferences":
                for field in ("tray", "name", "timeout_minutes"):
                    values[field] = data[field]
            else:
                entries = values[group]
                key = key.strip()
                if operation == "add" and key in entries:
                    return "This ID is already in use."
                if operation != "add" and key not in entries:
                    return "This item no longer exists."
                if operation == "remove":
                    del entries[key]
                    if group == "projects":
                        values["access"].pop(key, None)
                elif group == "projects":
                    if not (Path(key) / ".git").exists() or str(Path(key).resolve()) != key:
                        return "Choose the root of a Git repository."
                    entries[key] = data["allow"]
                    if data.get("access"):
                        values["access"][key] = data["access"]
                    else:
                        values["access"].pop(key, None)
                else:
                    entries[key] = data
            checked = config.Settings.model_validate(values)
            if config.load() != self.settings:
                return "Settings changed in another process. Reopen this panel before saving."
            config.sync_skills(checked)
            config.save(checked)
        except ValidationError as exc:
            issue = exc.errors()[0]
            field = str(issue["loc"][-1]).replace("_", " ") if issue["loc"] else ""
            return (field.capitalize() + " · " if field else "") + issue["msg"].removeprefix(
                "Value error, "
            )
        except (OSError, ValueError, KeyError) as exc:
            return str(exc)[:280]
        self.settings = checked
        self.catalogChanged.emit()
        self._icon = None
        self.refresh()
        return ""

    @Slot(str, int, result="QVariantMap")
    def inspect(self, run_id, number):
        try:
            path = jobs.directory(run_id, number)
            run = history.status(run_id)
            worker = run["workers"][number - 1]
        except (OSError, ValueError, KeyError, IndexError):
            return {"issue": "The run is no longer available."}
        steps, total = activity.event_window(run_id, number)
        data = {"steps": steps, "total": total}
        if worker["state"] != "done" or (run["phase"] == "review" and not run["finished"]):
            return data
        try:
            result = history.read_json(path / "result.json")
            data.update(report=result["report"], changed=result.get("files", []))
        except (OSError, ValueError, KeyError, TypeError):
            data["issue"] = "Report unavailable"
        if worker.get("proposal") == "pending":
            try:
                data["draft"] = history.read_json(path / "proposal.json")["content"]
            except (OSError, ValueError, KeyError, TypeError):
                data["issue"] = "Skill draft unavailable"
        return data

    @Slot(str, int, str, result=str)
    def perform(self, run_id, number, action):
        try:
            if action == "stop":
                jobs.cancel(run_id, number)
            elif action == "copy":
                QApplication.clipboard().setText(jobs.result(run_id, number)["patch"])
            elif action in ("accept", "reject"):
                jobs.decide(run_id, number, action == "accept")
            else:
                return "Unknown action"
        except (OSError, ValueError, KeyError) as exc:
            return str(exc)[:280]
        self.refresh()
        return ""

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.settings.tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
            event.ignore()
        else:
            QApplication.quit()

    def refresh(self):
        flag = history.STATE / "show"
        if flag.exists():
            self.view.rootObject().setProperty("page", 1 if flag.read_text() == "routes" else 0)
            flag.unlink(missing_ok=True)
            self.reveal()
        runs = history.recent()
        if runs != self._snapshot:
            self._snapshot = runs
            rows = [worker_row(r, w) for r in runs for w in r["workers"]]
            self._rows = sorted(rows, key=lambda row: not row["live"])
            self.historyChanged.emit()
        count = sum(row["live"] for row in self._rows)
        failed = bool(runs) and any(
            w["state"] in {"failed", "interrupted"} for w in runs[0]["workers"]
        )
        ink = QColor(self._colors.get("onSurface", self.palette().windowText().color()))
        show_tray = self.settings.tray and QSystemTrayIcon.isSystemTrayAvailable()
        signature = (count, failed, ink.name(), show_tray)
        if self._icon != signature:
            self._icon = signature
            self.setWindowTitle(self.settings.name)
            icon = badge(count, failed, ink)
            self.setWindowIcon(icon)
            self.tray.setIcon(icon)
            self.tray.setToolTip(
                f"{self.settings.name} · {count} running" + (" · Failed" if failed else "")
            )
            self.tray.setVisible(show_tray)


def show(background, routes=False):
    history.STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (history.STATE / "panel.lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not background:
                config.atomic(history.STATE / "show", "routes" if routes else "panel")
            return
        app = QApplication(["agent-routes"])
        app.setDesktopFileName("agent-routes")
        app.setQuitOnLastWindowClosed(False)
        panel = Panel()
        if not background:
            if routes:
                panel.view.rootObject().setProperty("page", 1)
            panel.show()
        elif not panel.tray.isVisible():
            return
        app.exec()
