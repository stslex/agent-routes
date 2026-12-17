"""Qt control panel and a live, click-to-open StatusNotifierItem."""

import fcntl
import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import config, history, jobs

STYLE = """
QWidget {background:#191715;color:#ece6dc;font:14px "Geologica","Inter","DejaVu Sans";}
QLabel {background:transparent;}
QLabel#title {font-size:23px;font-weight:650;}
QLabel#muted {color:#b4aaa0;font-size:13px;}
QLabel#counter {font-size:13px;color:#c7bbb0;}
QLabel#section {font-size:16px;font-weight:600;}
QPushButton, QComboBox, QLineEdit, QSpinBox {
    border:1px solid #49433e;border-radius:8px;background:#282521;padding:7px 12px;
}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPushButton:focus {border-color:#dc793e;}
QPushButton:hover {background:#39342f;}
QPushButton:pressed {background:#433930;}
QPushButton:disabled {color:#887f76;border-color:#39342f;}
QPushButton#primary {color:#241508;background:#ef925c;border:none;font-weight:600;}
QPushButton#primary:hover {background:#ffad7d;}
QPushButton#danger:enabled {color:#ff998b;}
QTableWidget::item {padding:0 6px;border-bottom:1px solid #2d2a27;}
QTableWidget::item:selected, QListWidget::item:selected {background:#402b20;color:#fff4ea;}
QTableWidget::item:hover:!selected {background:#272420;}
QProgressBar {background:#423c36;border-radius:3px;border:none;}
QProgressBar::chunk {background:#f18246;border-radius:3px;}
QTableWidget,QListWidget,QPlainTextEdit {
    border:1px solid #38332e;border-radius:9px;background:#141311;
    selection-background-color:#593822;selection-color:#fff4ea;
}
QPlainTextEdit {padding:10px;font:13px "JetBrains Mono","monospace";}
QHeaderView::section {padding:9px 6px;background:#24211e;color:#b9afa5;border:none;font-size:12px;}
QScrollBar:vertical {width:9px;background:transparent;margin:3px 1px;}
QScrollBar:horizontal {height:9px;background:transparent;margin:1px 3px;}
QScrollBar::handle {border-radius:3px;background:#584f46;min-height:22px;min-width:22px;}
QScrollBar::handle:hover {background:#817367;}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QTabWidget::pane {border:none;}
QTabBar::tab {padding:10px 15px;color:#bcb2a8;margin-bottom:8px;border-bottom:1px solid #3d3834;}
QTabBar::tab:hover {color:#fff7ef;}
QTabBar::tab:selected {color:#ff985d;border-bottom:2px solid #f47e3c;}
QMenu::item {padding:7px 20px;} QMenu::item:selected {background:#402b20;}
"""
LEVELS = ["low", "medium", "high", "xhigh", "max"]
STATES = {
    "queued": "Очередь",
    "preparing": "Подготовка",
    "connecting": "Подключение",
    "working": "Работает",
    "done": "Готово",
    "cancelled": "Отменено",
    "interrupted": "Прервано",
    "failed": "Ошибка",
}
PHASES = {"implement": "Код", "review": "Ревью", "investigate": "Анализ"}


def button(text, fn, tag=""):
    w = QPushButton(text)
    w.setObjectName(tag)
    w.clicked.connect(lambda: fn())
    return w


def label(text, style="muted"):
    w = QLabel(text)
    w.setObjectName(style)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def combo(options, current):
    box = QComboBox()
    box.addItems(options)
    box.setCurrentText(current)
    return box


def number(value, high):
    w = QSpinBox()
    w.setRange(1, high)
    w.setValue(value)
    return w


def table(headings):
    w = QTableWidget(0, len(headings))
    w.setHorizontalHeaderLabels(headings)
    w.horizontalHeader().setDefaultAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    w.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(40)
    w.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    w.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    w.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    w.setShowGrid(False)
    return w


def fill(view, rows):
    view.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            item = QTableWidgetItem(str(value))
            item.setToolTip(str(value))
            if value == "Работает":
                item.setForeground(QColor("#ff985d"))
            if value in ("Ошибка", "Прервано"):
                item.setForeground(QColor("#ffa496"))
            view.setItem(i, j, item)
    if view.currentRow() < 0 and rows:
        view.selectRow(0)


def action(key):
    return {
        "read": "Чтение",
        "edit": "Правка",
        "search": "Поиск",
        "execute": "Запуск",
        "tool": "Инструмент",
    }.get(key, key or "—")


def badge(count, failure=False):
    """Match the fork in the bar. Keep an idle icon legible at tray sizes."""
    image = QPixmap(64, 64)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor("#ff998b" if failure else "#ff9153" if count else "#cec6bb"), 6))
    if count:
        font = QFont("Geologica")
        font.setBold(True)
        font.setPixelSize(50 if count < 10 else 36)
        p.setFont(font)
        p.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, str(count))
    else:
        p.drawLine(32, 44, 32, 30)
        p.drawLine(12, 30, 52, 30)
        for x in (12, 52):
            p.drawLine(x, 19, x, 33)
            p.drawEllipse(x - 7, 5, 14, 14)
        p.drawEllipse(25, 44, 14, 14)
    p.end()
    return QIcon(image)


class Panel(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = config.load()
        self.snapshot = None
        self.last_icon = None
        self.keys = []
        self.resize(930, 610)
        self.setMinimumSize(780, 490)
        self.setWindowIcon(badge(0))
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(25, 23, 25, 22)
        title = QHBoxLayout()
        self.name = label("", "title")
        title.addWidget(self.name)
        title.addStretch()
        self.counter = label("", "counter")
        title.addWidget(self.counter)
        layout.addLayout(title)
        layout.addSpacing(10)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        work = self.page("Задачи")
        self.tasks = table(["Старт", "Маршрут", "Этап", "Исполнитель", "Режим", "Статус", "Файл"])
        for col, width in [(0, 91), (1, 108), (2, 90), (3, 150), (4, 84), (5, 130)]:
            self.tasks.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeMode.Interactive
            )
            self.tasks.setColumnWidth(col, width)
        self.welcome = QWidget()
        empty = QVBoxLayout(self.welcome)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(label("Запустите первую задачу в Codex", "section"))
        self.intro = label("")
        empty.addWidget(self.intro)
        empty.addSpacing(10)
        empty.addWidget(button("Открыть маршруты", lambda: self.tabs.setCurrentIndex(1), "primary"))
        work.addWidget(self.welcome, 4)
        self.tasks.currentCellChanged.connect(self.detail)
        work.addWidget(self.tasks, 3)
        heading = QHBoxLayout()
        self.headline = label("", "section")
        self.ratio = label("")
        self.progress = QProgressBar()
        self.progress.setFixedSize(96, 6)
        self.progress.setTextVisible(False)
        heading.addWidget(self.headline)
        heading.addStretch()
        heading.addWidget(self.ratio)
        heading.addWidget(self.progress)
        work.addLayout(heading)
        self.meta = label("")
        work.addWidget(self.meta)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        work.addWidget(self.details, 2)
        actions = QHBoxLayout()
        self.stop = button("Остановить", self.cancel, "danger")
        self.copy = button("Скопировать путь к патчу", self.copy_patch)
        actions.addWidget(self.stop)
        actions.addStretch()
        self.learn = button("Проверить навык", self.review_skill, "primary")
        actions.addWidget(self.learn)
        actions.addWidget(self.copy)
        work.addLayout(actions)
        self.tables = {}
        for group, heading, tip, columns in [
            (
                "routes",
                "Маршруты",
                "Порядок интеграций определяет, кому достанется каждая часть задачи.",
                ["Вызов", "Название", "Интеграции", "Лимит", "Доступ"],
            ),
            (
                "targets",
                "Интеграции",
                "Авторизация остаётся в клиенте. Для Hermes укажите имя существующего профиля.",
                ["ID", "Название", "Клиент", "Модель", "Код", "Ревью"],
            ),
            (
                "projects",
                "Проекты",
                "Разрешение Google распространяется и на передачу полного патча для ревью.",
                ["Корень Git", "Antigravity"],
            ),
        ]:
            page = self.page(heading)
            page.addWidget(label(tip))
            view = table(columns)
            if group == "projects":
                view.horizontalHeader().setSectionResizeMode(
                    1, QHeaderView.ResizeMode.ResizeToContents
                )
            view.doubleClicked.connect(lambda _, g=group: self.edit(g))
            page.addWidget(view)
            self.tables[group] = view
            row = QHBoxLayout()
            row.addWidget(button("Удалить", lambda g=group: self.remove(g), "danger"))
            row.addStretch()
            row.addWidget(button("Изменить", lambda g=group: self.edit(g)))
            row.addWidget(button("+  Добавить", lambda g=group: self.edit(g, True), "primary"))
            page.addLayout(row)
        page = self.page("Настройки")
        form = QFormLayout()
        self.appname = QLineEdit(self.settings.name)
        self.timeout = number(self.settings.timeout_minutes, 180)
        self.tray_enabled = QCheckBox("Отдельный значок в системном трее")
        self.tray_enabled.setChecked(self.settings.tray)
        form.addRow("Название", self.appname)
        form.addRow("Лимит задачи в минутах", self.timeout)
        form.addRow(self.tray_enabled)
        page.addLayout(form)
        page.addWidget(
            label(
                "Изменения применяются к новым запускам. Действующие задачи сохранят свои параметры."
            )
        )
        page.addWidget(label(str(config.CONFIG)))
        page.addStretch()
        page.addWidget(button("Сохранить", self.preferences, "primary"))
        self.tray = QSystemTrayIcon(self)
        self.tray.activated.connect(lambda _: self.reveal())
        self.menu = QMenu(self)
        self.menu.addAction("Открыть панель", self.reveal)
        self.menu.addAction("Закрыть индикатор", QApplication.quit)
        self.tray.setContextMenu(self.menu)
        self.update_tables()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    def page(self, name):
        w = QWidget()
        self.tabs.addTab(w, name)
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(12)
        return layout

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        if self.settings.tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
            e.ignore()
        else:
            QApplication.quit()

    def preferences(self):
        cfg = self.settings.model_copy(deep=True)
        cfg.name = self.appname.text()
        cfg.timeout_minutes = self.timeout.value()
        cfg.tray = self.tray_enabled.isChecked()
        self.commit(cfg)

    def commit(self, cfg):
        try:
            cfg = config.Settings.model_validate(cfg.model_dump())
            if config.load() != self.settings:
                raise ValueError("Настройки изменились в другом процессе. Откройте панель заново.")
            config.sync_skills(cfg)
            config.save(cfg)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Проверьте настройки", str(exc)[:600])
            return False
        self.settings = cfg
        self.last_icon = None
        self.update_tables()
        self.refresh()
        return True

    def update_tables(self):
        s = self.settings
        self.name.setText(s.name)
        self.setWindowTitle(s.name)
        fill(
            self.tables["targets"],
            [(k, t.name, t.kind, t.model, t.effort, t.deep) for k, t in s.targets.items()],
        )
        fill(
            self.tables["routes"],
            [
                ("$" + k, r.name, " + ".join(r.members), r.limit, "Вкл." if r.enabled else "Выкл.")
                for k, r in s.routes.items()
            ],
        )
        fill(
            self.tables["projects"],
            [(k, "Разрешён" if ok else "Выключен") for k, ok in s.projects.items()],
        )

    def selected(self, group):
        i = self.tables[group].currentRow()
        return list(getattr(self.settings, group))[i] if i >= 0 else None

    def remove(self, group):
        key = self.selected(group)
        if key and QMessageBox.question(self, "Удалить?", key) == QMessageBox.StandardButton.Yes:
            cfg = self.settings.model_copy(deep=True)
            del getattr(cfg, group)[key]
            self.commit(cfg)

    def edit(self, group, add=False):
        key = None if add else self.selected(group)
        if not key and not add:
            return
        group_data = getattr(self.settings, group)
        obj = group_data.get(key)
        dialog = QDialog(self)
        dialog.setWindowTitle("Добавить" if add else "Изменить")
        dialog.setMinimumWidth(475)
        form = QFormLayout(dialog)
        form.setSpacing(14)
        if group == "projects":
            key = key or QFileDialog.getExistingDirectory(self, "Корень Git")
            if not key:
                return
            key = str(Path(key).resolve())
            if not (Path(key) / ".git").exists():
                QMessageBox.warning(self, "Проект", "Выберите корневой каталог Git")
                return
            form.addRow(label(key))
            google = QCheckBox("Разрешить обрабатывать код и патчи в Google")
            google.setChecked(group_data.get(key, False))
            form.addRow(google)
        else:
            slug = QLineEdit(key or "")
            slug.setPlaceholderText("lower-case-id")
            slug.setEnabled(add)
            name = QLineEdit(obj.name if obj else "")
            form.addRow("ID", slug)
            form.addRow("Название", name)
            if group == "targets":
                kind = combo(["hermes", "agy"], obj.kind if obj else "hermes")
                profile = QLineEdit(obj.profile if obj else "work")
                model = QLineEdit(obj.model if obj else "")
                effort = combo(LEVELS, obj.effort if obj else "high")
                deep = combo(LEVELS, obj.deep if obj else "max")
                for caption, widget in [
                    ("Клиент", kind),
                    ("Профиль Hermes", profile),
                    ("ID модели", model),
                    ("Реализация", effort),
                    ("Ревью и анализ", deep),
                ]:
                    form.addRow(caption, widget)
                kind.currentTextChanged.connect(lambda value: profile.setEnabled(value == "hermes"))
                profile.setEnabled(kind.currentText() == "hermes")
            else:
                enabled = QCheckBox("Активный маршрут")
                enabled.setChecked(obj.enabled if obj else True)
                maximum = number(obj.limit if obj else 2, 6)
                members = QListWidget()
                members.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
                chosen = obj.members if obj else []
                for item in dict.fromkeys([*chosen, *self.settings.targets]):
                    row = QListWidgetItem(item, members)
                    row.setCheckState(
                        Qt.CheckState.Checked if item in chosen else Qt.CheckState.Unchecked
                    )
                form.addRow("Интеграции", members)
                form.addRow(label("Отметьте нужные строки. Перетащите для изменения порядка."))
                form.addRow("Параллельность", maximum)
                form.addRow(enabled)

        def apply():
            data = self.settings.model_dump()
            identifier = key if group == "projects" else slug.text().strip()
            if add and identifier in group_data:
                QMessageBox.warning(dialog, "ID", "Этот ID уже занят")
                return
            if group == "projects":
                value = google.isChecked()
            elif group == "targets":
                value = {
                    "name": name.text(),
                    "kind": kind.currentText(),
                    "model": model.text(),
                    "profile": profile.text(),
                    "effort": effort.currentText(),
                    "deep": deep.currentText(),
                }
            else:
                targets = [
                    members.item(i).text()
                    for i in range(members.count())
                    if members.item(i).checkState() == Qt.CheckState.Checked
                ]
                value = {
                    "name": name.text(),
                    "limit": maximum.value(),
                    "members": targets,
                    "enabled": enabled.isChecked(),
                }
            data[group][identifier] = value
            try:
                if self.commit(config.Settings.model_validate(data)):
                    dialog.accept()
            except ValueError as exc:
                QMessageBox.warning(dialog, "Проверьте поля", str(exc)[:540])

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        dialog.exec()

    def refresh(self):
        flag = history.STATE / "show"
        if flag.exists():
            if flag.read_text() == "routes":
                self.tabs.setCurrentIndex(1)
            flag.unlink(missing_ok=True)
            self.reveal()
        runs = history.recent()
        if runs == self.snapshot and self.last_icon is not None:
            return
        self.snapshot = runs
        rows = []
        current = self.active()
        self.keys = []
        count = 0
        phase = ""
        for run in runs:
            if not phase and not run["finished"]:
                phase = run["phase"]
            for w in run["workers"]:
                count += w["state"] not in jobs.DONE
                self.keys.append((run["id"], w["worker"]))
                rows.append(
                    [
                        time.strftime("%H:%M:%S", time.localtime(run["created"])),
                        run["name"],
                        PHASES[run["phase"]],
                        w["name"],
                        w["effort"].upper(),
                        "Навык" if w.get("proposal") == "pending" else STATES[w["state"]],
                        Path(w["files"][0]).name if w.get("files") else action(w.get("tool")),
                    ]
                )
        self.welcome.setVisible(not rows)
        self.intro.setText(
            "   ·   ".join("$" + k for k, r in self.settings.routes.items() if r.enabled)
        )
        self.intro.setWordWrap(True)
        for widget in (
            self.tasks,
            self.progress,
            self.details,
            self.stop,
            self.copy,
            self.meta,
            self.ratio,
            self.headline,
        ):
            widget.setVisible(bool(rows))
        self.tasks.blockSignals(True)
        fill(self.tasks, rows)
        if rows:
            self.tasks.selectRow(self.keys.index(current) if current in self.keys else 0)
        self.tasks.blockSignals(False)
        self.detail()
        failed = bool(
            runs and any(w["state"] in {"failed", "interrupted"} for w in runs[0]["workers"])
        )
        state = (
            f"{PHASES[phase]}   ·   {count} в работе"
            if count
            else "Есть ошибки"
            if failed
            else "Нет активных задач"
        )
        self.counter.setText(state)
        self.counter.setStyleSheet("color:#ff998b" if failed else "")
        self.last_icon = badge(count, failed)
        self.tray.setIcon(self.last_icon)
        self.tray.setToolTip(f"{self.settings.name} · {self.counter.text()}")
        self.tray.setVisible(self.settings.tray)

    def active(self):
        i = self.tasks.currentRow()
        return self.keys[i] if 0 <= i < len(self.keys) else None

    def detail(self):
        picked = self.active()
        self.learn.hide()
        self.stop.setEnabled(False)
        self.copy.setEnabled(False)
        if not picked:
            self.details.setPlainText(
                "Здесь появятся действия агентов. Добавьте Git-проект и вызовите маршрут в Codex."
            )
            return
        run_id, index = picked
        run = jobs.status(run_id)
        worker = run["workers"][index - 1]
        self.learn.setVisible(worker.get("proposal") == "pending")
        self.stop.setEnabled(worker["state"] not in jobs.DONE)
        self.headline.setText(f"{worker['name']}   /   {Path(run['project']).name}"[:54])
        self.headline.setToolTip(run["project"])
        self.progress.setRange(0, run["count"])
        self.progress.setValue(run["completed"])
        self.ratio.setText(f"Готово   {run['completed']} из {run['count']}  ")
        confirmed = "подтверждено клиентом" if worker.get("confirmed") else "запрошено"
        usage = worker.get("usage", {})
        used = (
            f"   ·   Контекст {usage['used']:,} / {usage['size']:,}"
            if usage.get("size") and "used" in usage
            else ""
        )
        self.meta.setText(f"{worker['model']}   /   {worker['effort']}   ·   {confirmed}{used}")
        self.meta.setToolTip(f"{run_id}  /  {index}")
        text = []
        if worker.get("error"):
            text.append(worker["error"])
        if worker.get("blocked_requests"):
            text.append(f"Отклонено запросов разрешений: {worker['blocked_requests']}")
        path = jobs.directory(run_id) / "events.jsonl"
        statuses = {
            "completed": "готово",
            "failed": "ошибка",
            "in_progress": "в работе",
            "pending": "ожидание",
        }
        if path.exists():
            for line in path.read_text().splitlines()[-100:]:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e["worker"] == index and e["event"] == "tool":
                    text.append(
                        time.strftime("%H:%M:%S", time.localtime(e["time"]))
                        + f"    {action(e['tool']):<12} {statuses.get(e['status'], e['status']):<11} "
                        + ", ".join(e["files"])
                    )
        if worker["state"] == "done" and (run["finished"] or run["phase"] != "review"):
            result = history.read_json(jobs.directory(run_id, index) / "result.json")
            self.copy.setEnabled(bool(result.get("files")))
            text.extend(["", *result["files"], result["report"]])
        if not text:
            text.append(STATES[worker["state"]] + "   ·   " + run_id)
        if self.details.toPlainText() == "\n".join(text):
            return
        self.details.setPlainText("\n".join(text))
        self.details.verticalScrollBar().setValue(self.details.verticalScrollBar().maximum())

    def review_skill(self):
        picked = self.active()
        draft = history.read_json(jobs.directory(*picked) / "proposal.json")
        window = QDialog(self)
        window.setWindowTitle("Новый навык Hermes")
        window.resize(650, 460)
        box = QVBoxLayout(window)
        view = QPlainTextEdit(draft["content"])
        view.setReadOnly(True)
        box.addWidget(view)
        row = QHBoxLayout()

        def finish(accept):
            try:
                jobs.decide(*picked, accept)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(window, "Hermes", str(exc))
                return
            window.accept()

        row.addWidget(button("Отклонить", lambda: finish(False)))
        row.addStretch()
        row.addWidget(button("Сохранить в Hermes", lambda: finish(True), "primary"))
        box.addLayout(row)
        window.exec()

    def cancel(self):
        if picked := self.active():
            jobs.cancel(*picked)

    def copy_patch(self):
        if picked := self.active():
            QApplication.clipboard().setText(jobs.result(*picked)["patch"])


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
        app.setStyle("Fusion")
        app.setStyleSheet(STYLE)
        panel = Panel()
        if not background:
            if routes:
                panel.tabs.setCurrentIndex(1)
            panel.show()
        elif not panel.settings.tray or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        app.exec()
