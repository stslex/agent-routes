"""Native Qt Quick monitor and settings editor."""

import fcntl
import json
import sys
from pathlib import Path
from threading import Thread

from pydantic import ValidationError
from PySide6.QtCore import Property, QRect, QSettings, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMenu,
    QSystemTrayIcon,
)

from . import (
    activity,
    analytics,
    config,
    grants,
    history,
    hosts,
    jobs,
    permissions,
    presets,
)
from . import panel as operations
from .models import editor_choices


def system_colors():
    """Follow a local shell palette when available, otherwise delegate to Qt."""
    if sys.platform != "linux":
        return {}
    from . import ryoku

    palette = ryoku.palette(config.HOME)
    return {k: v for k, v in palette.items() if isinstance(v, str) and QColor.isValidColorName(v)}


def badge(count, failure, ink, queued=0):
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
        elif queued:
            p.drawEllipse(7, 7, 50, 50)
            p.drawLine(32, 16, 32, 32)
            p.drawLine(32, 32, 44, 38)
        else:
            for x, y in [(14, 14), (50, 14), (32, 50)]:
                p.drawEllipse(x - 7, y - 7, 14, 14)
            p.drawLine(14, 21, 14, 32)
            p.drawLine(50, 21, 50, 32)
            p.drawLine(14, 32, 50, 32)
            p.drawLine(32, 32, 32, 43)
    return QIcon(image)


worker_row = operations.worker_row


def _discover_models(kind, profile, codex_login, google_login, *, refresh, settings, editing):
    try:
        from . import models

        listing = models.discover(
            kind, profile=profile, codex_login=codex_login,
            google_login=google_login, refresh=refresh,
        )
        return editor_choices(settings, listing, kind, profile, codex_login, google_login, editing)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        # Discovery failures must not expose provider details or block manual entry.
        reason = "Could not refresh model choices." if refresh else "Could not read local model choices."
        return {"choices": [], "reason": reason}


class Panel(QMainWindow):
    _update_entry = staticmethod(operations.update_entry)
    catalogChanged = Signal()
    historyChanged = Signal()
    colorsChanged = Signal()
    appearanceChanged = Signal()
    hostsChanged = Signal()
    modelChoicesReady = Signal(int, "QVariantMap")
    _modelChoicesFound = Signal(int, "QVariantMap")
    optionsLoadingChanged = Signal()
    modelOptionsReady = Signal(str, "QVariantMap")
    _optionsFound = Signal(object, object)
    _grantsFinished = Signal(str, object)
    grantResult = Signal(str, "QVariantMap")
    coordinateReady = Signal(str, str, "QVariantMap")

    def __init__(self):
        super().__init__()
        try:
            self.settings = config.load()
        except (OSError, ValueError, RecursionError):
            # Keep diagnostics available without opening a writable default catalog.
            self.settings = None
        self._interface = json.loads((Path(__file__).with_name("ui") / "interface.json").read_text("utf-8"))
        self._appearance = QSettings(str(config.CONFIG.with_name("appearance.ini")), QSettings.IniFormat, self)
        self._grants = grants.Session()
        self._grants_busy = False
        self._grantsFinished.connect(self._publish_grants, Qt.ConnectionType.QueuedConnection)
        self._colors = system_colors()
        self._rows = []
        self._hosts = []
        self._activity = history.ActivityRuns()
        self._snapshot = None
        self._icon = None
        self.setMinimumSize(870, 540)
        self.resize(990, 648)
        self.tray = QSystemTrayIcon(self)
        self.tray.activated.connect(lambda _: self.reveal())
        self.menu = QMenu(self)
        self.menu.addAction("", self.reveal)
        self.menu.addAction("", QApplication.quit)
        self.appearanceChanged.connect(self._translate_menu)
        self._translate_menu()
        self.tray.setContextMenu(self.menu)
        self._modelChoicesFound.connect(
            self._publish_model_choices, Qt.ConnectionType.QueuedConnection
        )
        self._refreshing = set()
        self.catalogChanged.connect(self.optionsLoadingChanged)
        self._optionsFound.connect(self._publish_options, Qt.ConnectionType.QueuedConnection)
        self.view = QQuickWidget(self)
        self.view.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self.setCentralWidget(self.view)
        self.view.setInitialProperties({"bridge": self})
        entry = "App.qml" if self.settings is not None else "SetupRecovery.qml"
        self.view.setSource(QUrl.fromLocalFile(str(Path(__file__).with_name("ui") / entry)))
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

    def showEvent(self, event):
        super().showEvent(event)
        # A background tray launch can construct the panel without showing it.
        if not self._appearance.value("setupAssistantSeen", False, type=bool):
            self.view.rootObject().openSetup()

    @Slot()
    def setupShown(self):
        self._appearance.setValue("setupAssistantSeen", True)

    @Slot(result="QVariantMap")
    def setupOptions(self):
        from . import setup_guide

        try:
            return setup_guide.options()
        except (OSError, ValueError, RecursionError):
            return {"error": "Could not read the saved settings."}

    @Slot(str, str, str, bool, result="QVariantMap")
    def setupPrompt(self, scenario, host, project, include_summary):
        from . import setup_guide

        try:
            return {"text": setup_guide.prompt(
                scenario=scenario, language=self.language, host=host, project=project, include_summary=include_summary
            )}
        except (OSError, ValueError, RecursionError):
            return {"error": "Check the saved settings and reopen the setup assistant."}

    def _translate_menu(self):
        labels = self._interface["ru"] if self.language == "ru" else {}
        for action, text in zip(self.menu.actions(), ("Open panel", "Quit indicator")):
            action.setText(labels.get(text, text))

    @Property("QVariantMap", constant=True)
    def interfaceData(self):
        return self._interface

    @Property(str, notify=appearanceChanged)
    def language(self):
        return "ru" if self._appearance.value("language") == "ru" else "en"

    @Slot(str)
    def setLanguage(self, value):
        if value in ("en", "ru") and value != self.language:
            self._appearance.setValue("language", value)
            self.appearanceChanged.emit()

    @Property("QVariantMap", notify=appearanceChanged)
    def ownerColors(self):
        colors = self._appearance.value("owners", {})
        return colors if isinstance(colors, dict) else {}

    @Slot(str, int)
    def setOwnerColor(self, key, index):
        colors = self.ownerColors
        if index == -1:
            colors.pop(key, None)
        elif 0 <= index < len(self._interface["colors"]):
            colors[key] = index
        else:
            return
        self._appearance.setValue("owners", colors)
        self.appearanceChanged.emit()

    @Slot(str, str, str, result="QVariantMap")
    def coordinate(self, project, operation, payload):
        try:
            return {"value": operations.Session().handle(
                {"action": "coordinate", "project": project, "operation": operation, "payload": payload})}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return {"error": str(exc)[:2000]}

    @Slot(str, str, str)
    def coordinateAsync(self, project, operation, payload):
        if operation not in ("delivery-panel", "quota-refresh", "verify-account"):
            return

        def run():
            result = self.coordinate(project, operation, payload)
            self.coordinateReady.emit(project, operation, result)

        Thread(target=run, daemon=True).start()

    @Slot(result="QVariantMap")
    def modelOptions(self):
        from .models import catalog

        return catalog(self.settings)

    @Property("QVariantMap", notify=optionsLoadingChanged)
    def optionsLoading(self):
        from .models import model_context

        return {key: True for key, target in self.settings.targets.items()
                if model_context(target) in self._refreshing}

    @Slot(str)
    def refreshOptions(self, key):
        from .models import listing_for, model_context

        context = model_context(self.settings.targets[key])
        if context in self._refreshing:
            return
        self._refreshing.add(context)
        self.optionsLoadingChanged.emit()
        done = self._optionsFound

        def lookup():
            try:
                listing = listing_for(context, refresh=True)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                listing = None
            try:
                done.emit(context, listing)
            except RuntimeError:
                pass  # Panel closed during discovery.

        Thread(target=lookup, name="agent-routes-options", daemon=True).start()

    @Slot(object, object)
    def _publish_options(self, context, listing):
        from .models import context_options, model_context

        self._refreshing.discard(context)
        self.optionsLoadingChanged.emit()
        rows = context_options(self.settings, context, listing) if listing else {}
        for key, target in self.settings.targets.items():
            if model_context(target) == context:
                self.modelOptionsReady.emit(key, rows.get(key, {}))

    @Slot(str, result="QVariantMap")
    def recipients(self, project):
        return permissions.recipients(self.settings, project)

    @Slot(str, "QVariantMap")
    def bulkGrants(self, action, payload):
        if self._grants_busy:
            return
        self._grants_busy = True
        settings, session, done = self.settings, self._grants, self._grantsFinished

        def run():
            try:
                if action == "scanProjects":
                    result = grants.scan(payload["folder"])
                elif action == "previewGrants":
                    result = session.preview(settings, payload["selection"])
                elif action in ("applyGrants", "undoGrants"):
                    result = session.commit(settings, payload["token"], undo=action == "undoGrants")
                else:
                    raise ValueError("Unknown operation.")
            except ValidationError as exc:
                result = {"error": exc.errors()[0]["msg"][:280]}
            except (OSError, ValueError, TypeError, KeyError) as exc:
                result = {"error": str(exc)[:280]}
            try:
                done.emit(action, result)
            except RuntimeError:
                pass  # The panel closed during discovery.

        Thread(target=run, name="agent-routes-grants", daemon=True).start()

    @Slot(str, object)
    def _publish_grants(self, action, result):
        self._grants_busy = False
        if isinstance(result, config.Settings):
            self.settings = result
            self._catalog_updated()
            result = {}
        self.grantResult.emit(action, result)

    @Slot(str, str, str, str, result="QVariantMap")
    def preview(self, project, route, host, phase):
        return operations.preview(project, route, host, phase, catalog=self.settings)

    @Slot(str, result=str)
    def exportPreset(self, key):
        return presets.export(self.settings, key) if key in self.settings.routes else ""

    @Slot(str)
    def copyTemplate(self, text):
        QApplication.clipboard().setText(text)

    @Slot(result=str)
    def pastePreset(self):
        return presets.clipboard_text(QApplication.clipboard().text())

    @Slot(str, "QVariantList", result="QVariantMap")
    def previewPreset(self, text, bindings):
        return presets.preview(self.settings, text, bindings)

    @Slot(str, "QVariantList", result=str)
    def importPreset(self, text, bindings):
        try:
            self.settings = presets.apply(self.settings, text, bindings)
        except (ValueError, OSError) as exc:
            return str(exc)[:280]
        self._catalog_updated()
        return ""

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

    @Slot(str, str, bool, bool, result="QVariantMap")
    @Slot(str, str, bool, bool, str, result="QVariantMap")
    def localModels(self, kind, profile, codex_login, google_login, editing=""):
        return _discover_models(kind, profile, codex_login, google_login, refresh=False,
                                settings=self.settings, editing=editing)

    @Slot(int, str, str, bool, bool)
    @Slot(int, str, str, bool, bool, str)
    def refreshModels(self, request, kind, profile, codex_login, google_login, editing=""):
        finished = self._modelChoicesFound
        settings = self.settings

        def lookup():
            choices = _discover_models(kind, profile, codex_login, google_login, refresh=True,
                                       settings=settings, editing=editing)
            try:
                finished.emit(request, choices)
            except RuntimeError:
                # The panel may have been destroyed during discovery.
                pass

        Thread(target=lookup, name="agent-routes-models", daemon=True).start()

    @Slot(int, "QVariantMap")
    def _publish_model_choices(self, request, choices):
        self.modelChoicesReady.emit(request, choices)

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
    @Slot(str, str, str, "QVariantMap", str, result=str)
    def saveEntry(self, group, key, operation, data, original=None):
        try:
            self.settings = operations.save(self.settings, group, key, operation, data, original)
        except ValidationError as exc:
            issue = exc.errors()[0]
            field = str(issue["loc"][-1]).replace("_", " ") if issue["loc"] else ""
            return (field.capitalize() + " · " if field else "") + issue["msg"].removeprefix(
                "Value error, "
            )
        except (OSError, ValueError, KeyError) as exc:
            return str(exc)[:280]
        self._catalog_updated()
        return ""

    def _catalog_updated(self):
        self.catalogChanged.emit()
        self._icon = None
        self.refresh()

    @Slot(str, int, result="QVariantMap")
    def inspect(self, run_id, number):
        return operations.inspect(run_id, number)

    @Slot(result="QVariantMap")
    def analytics(self):
        return analytics.display()

    @Slot(str, int, str, str, result=str)
    def setFinding(self, run, worker, key, decision):
        try:
            analytics.set_finding(run, worker, key, decision)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return str(exc)[:280]
        return ""

    @Slot(str, int, str, result=str)
    def perform(self, run_id, number, action):
        try:
            if action in ("stop", "stopRun"):
                jobs.cancel(run_id, number if action == "stop" else None)
            elif action == "copy":
                QApplication.clipboard().setText(jobs.result(run_id, number)["patch"])
            elif action in ("accept", "reject"):
                self._activity.invalidate()
                jobs.decide(run_id, number, action == "accept")
            else:
                return "Unknown action"
        except (OSError, ValueError, KeyError) as exc:
            self.refresh()
            return str(exc)[:280]
        self.refresh()
        return ""

    def reveal(self):
        self._activity.invalidate()
        self._refresh_workers()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.settings is not None and self.settings.tray and QSystemTrayIcon.isSystemTrayAvailable():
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
            return
        self._refresh_workers()

    def _refresh_workers(self):
        if self.settings is None:
            self.setWindowTitle("Agent Routes")
            return
        runs = self._activity.read()
        if runs != self._snapshot:
            self._snapshot = runs
            rows = [worker_row(r, w) for r in runs for w in r["workers"]]
            self._rows = sorted(rows, key=activity.display_order)
            self.historyChanged.emit()
        count = sum(row["live"] for row in self._rows)
        queued = sum(row["live"] and row["state"] == "queued" for row in self._rows)
        failed = bool(runs) and any(
            w["state"] in {"failed", "interrupted"} for w in runs[0]["workers"]
        )
        ink = QColor(self._colors.get("onSurface", self.palette().windowText().color()))
        show_tray = self.settings.tray and QSystemTrayIcon.isSystemTrayAvailable()
        signature = (count, queued, failed, ink.name(), show_tray)
        if self._icon != signature:
            self._icon = signature
            self.setWindowTitle(self.settings.name)
            icon = badge(count - queued, failed, ink, queued)
            self.setWindowIcon(icon)
            self.tray.setIcon(icon)
            self.tray.setToolTip(
                f"{self.settings.name} · {count - queued} running"
                + (f" · {queued} queued" if queued else "") + (" · Failed" if failed else "")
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
