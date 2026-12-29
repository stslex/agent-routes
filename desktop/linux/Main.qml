import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: win
    width: 1180
    height: 780
    minimumWidth: 800
    minimumHeight: 540
    title: "Agent Routes"
    property int page: 0
    property string lang: native.preference("language") || "system"
    property string theme: native.preference("theme") || "system"
    readonly property bool ru: lang === "ru" || lang === "system" && Qt.locale().name.startsWith("ru")
    readonly property bool dark: theme === "dark" || theme === "system" && Qt.styleHints.colorScheme === Qt.Dark
    readonly property color ink: dark ? "#f5f5f5" : "#1d1d1d"
    readonly property color quiet: dark ? "#c2c2c2" : "#565656"
    readonly property bool motion: visible && active && native.animations
    readonly property color accent: dark ? "#ededf0" : "#2c2d31"
    readonly property color positive: dark ? "#60dea0" : "#137543"
    readonly property color critical: dark ? "#ff828b" : "#c42739"
    readonly property color caution: dark ? "#ffb35d" : "#a34b00"
    readonly property color review: dark ? "#c3a0ff" : "#7343c8"
    readonly property color teal: dark ? "#64d9da" : "#006f78"
    readonly property color line: Qt.alpha(ink, 0.15)
    readonly property color surface: dark ? "#272727" : "#ededed"
    readonly property color group: dark ? "#323232" : "#e2e2e2"
    readonly property color chosen: dark ? "#404040" : "#d7d7d7"
    function toneFor(symbol) {
        switch (symbol) {
        case "running": case "codex": case "implement": case "terminal": return teal;
        case "completed": case "accepted": return positive;
        case "failed": case "rejected": return critical;
        case "queued": case "interrupted": case "agy": return caution;
        case "cancelling": case "review": case "hermes": case "workflows": case "clients": return review;
        case "cancelled": return quiet;
        default: return accent;
        }
    }
    function label(value) {
        const labels = {
            investigate: ["Investigate", "Исследование"], implement: ["Implement", "Реализация"],
            review: ["Review", "Проверка"], accepted: ["Accepted", "Принято"], rejected: ["Rejected", "Отклонено"],
            completed: ["Completed", "Готово"], running: ["Running", "В работе"], failed: ["Failed", "Ошибка"],
            queued: ["Queued", "В очереди"], cancelled: ["Cancelled", "Отменено"], cancelling: ["Cancelling", "Отмена"],
            interrupted: ["Interrupted", "Прервано"], skipped: ["Skipped", "Пропущено"]
        };
        return labels[value]?.[ru ? 1 : 0] || value || "";
    }
    function progressLabel(progress) {
        const stages = {
            connecting: ["Connecting", "Подключение"], waiting: ["Waiting for model", "Ожидание модели"],
            thinking: ["Thinking", "Обдумывание"], answering: ["Writing response", "Подготовка ответа"],
            permission_denied: ["Permission denied", "Доступ отклонён"]
        };
        if (progress?.stage !== "tool")
            return stages[progress?.stage]?.[ru ? 1 : 0] || "";
        const step = progress.steps?.find(s => ["pending", "in_progress"].includes(s.state)) || progress.steps?.[0];
        const tools = {
            read: ["Read", "Чтение"], edit: ["Edit", "Изменение файлов"], search: ["Search", "Поиск"],
            execute: ["Command", "Команда"], mcp: ["MCP", "MCP"]
        };
        const action = tools[step?.tool]?.[ru ? 1 : 0] || t("Tool", "Инструмент");
        return action + " · " + (step?.state === "pending" ? label("queued")
            : label(["completed", "failed"].includes(step?.state) ? step.state : "running"));
    }
    function client(kind) {
        return ({codex: "Codex", hermes: "Hermes", opencode: "OpenCode", agy: "Antigravity", zai: "Z.ai", zcode: "ZCode"})[kind] || kind;
    }
    property var cfg: ({
            routes: {},
            targets: {},
            workflows: {},
            tray: true
        })
    property var commands: []
    property var teamPolicies: ({})
    property var runs: []
    function updateRuns(data) {
        // A newly connected engine sends a complete first update. Subsequent
        // updates reuse the objects for every unchanged run.
        // A pre-watch v2 engine returns a QVariantList, a Qt sequence.
        if (data.updates === undefined) {
            runs = Array.from(data);
            return;
        }
        const byId = new Map(runs.map(r => [r.run_id, r]));
        for (const row of data.updates)
            byId.set(row.run_id, row);
        runs = data.order.map(id => byId.get(id));
    }
    property var hosts: []
    property bool migrationPending: false
    property string revision
    property string error
    property bool loaded: false
    // A query must never change selection or scroll position in hidden tabs.
    property var filter: ({page: -1, text: ""})
    function searchFor(index) {
        return filter.page === index ? filter.text : "";
    }
    property var tabs: [t("Activity", "Активность"), t("Routes", "Маршруты"), t("Workflows", "Сценарии"), t("Integrations", "Интеграции"), t("Usage", "Расходы"), t("Settings", "Настройки")]
    readonly property var counts: [new Set(runs.map(r => r.invocation_id)).size, Object.keys(cfg.routes).length,
        Object.keys(cfg.workflows).length, Object.keys(cfg.targets).length, usage.report?.runs || 0, hosts.length]
    function clearSearch() {
        searchBox.clear();
    }
    function t(en, rus) {
        return ru ? rus : en;
    }
    function call(tag, data) {
        native.request(tag, data || {});
    }
    function uuid() {
        return native.uid();
    }
    function preference(name, value) {
        native.put(name, value);
    }
    function message(text) {
        if (!ru) return text;
        if (text.startsWith("choose executor for "))
            return "Назначьте исполнителя для шага " + text.slice("choose executor for ".length) + ".";
        return ({
            "ID already exists": "Такая запись уже есть. Укажите другой ID.",
            "entry in use": "Запись используется в других назначениях.",
            "archived entry missing": "Запись уже восстановлена или архив изменился.",
            "restore linked entries first": "Сначала восстановите связанные интеграции, маршруты и сценарии.",
            "project access preview changed": "Данные разрешения изменились. Проверьте доступ ещё раз.",
            "choose distinct model IDs": "Укажите ID моделей без повторов.",
            "choose an available command": "Выберите доступную команду из каталога.",
            "unknown project permission": "Разрешение не найдено. Загрузите список заново.",
            "project permission already exists": "Такое разрешение уже существует. Измените его в списке.",
            "no members in this team": "В этой команде нет участников.",
            "no supported signed-in accounts": "Нет доступных аккаунтов. Проверьте авторизацию в клиенте.",
            "missing OpenCode providers": "В OpenCode не настроены провайдеры.",
            "select a provider account": "Выберите хотя бы один аккаунт провайдера.",
            "select one rule to edit": "Выберите одно разрешение для изменения.",
            "save or migrate the catalog first": "Сначала сохраните каталог или перенесите его на новую версию.",
            "invalid paths": "Проверьте пути чтения и записи.",
            "missing dependency or cycle": "В графе есть цикл или отсутствует зависимость.",
            "missing or disabled reference": "Проверьте подключения и включённые маршруты.",
            "missing outcome or acceptance": "Укажите ожидаемый результат и критерии приёмки.",
            "invalid or duplicate step": "У шага неверный или повторяющийся ID.",
            "review requires input step": "Добавьте проверяемый шаг в зависимости.",
            "duplicate or invalid participant": "Участник с таким ID уже существует или ID некорректен.",
            "invalid workflow": "Проверьте сценарий. Он должен содержать от 1 до 100 шагов.",
            "invalid limits": "Проверьте лимиты задач, вызовов и групп.",
            "choose distinct workflows": "Добавьте в набор хотя бы один сценарий без повторов.",
            "missing workflow": "Один из сценариев набора больше не существует.",
            "nested, cyclic or unresolved workflow": "Проверьте состав набора и выберите версии перенесённых сценариев.",
            "a workflow cannot reference itself": "Сценарий не может ссылаться на себя.",
            "invalid model or effort": "Проверьте модель и уровень усилия.",
            "unsupported model effort": "Модель не поддерживает выбранный уровень усилия.",
            "Could not load Antigravity models. Check your sign-in and refresh.": "Не удалось загрузить модели Antigravity. Проверьте авторизацию и обновите список.",
            "Could not save the model list.": "Не удалось сохранить список моделей.",
            "Model list busy. Refresh again shortly.": "Список моделей занят. Повторите обновление чуть позже.",
            "result locked": "Результат пока недоступен. Дождитесь завершения проверки.",
            "Engine disconnected": "Связь с движком потеряна",
            "Engine unavailable": "Движок недоступен",
            "catalog changed, reload before saving": "Каталог изменился. Скопируйте свои правки и нажмите «Сброс»."
        })[text] || text;
    }
    function notify(msg) {
        error = msg;
        dismiss.restart();
    }
    function showText(label, body) {
        reader.logPage = -1;
        reader.title = label;
        readText.text = body;
        reader.open();
    }
    function openLog() {
        reader.logRun = activity.eventsRun;
        reader.starts = activity.pageStarts;
        loadLogPage(0);
    }
    function loadLogPage(index) {
        reader.requestedPage = index;
        call("log-" + (++reader.serial), {action: "events", run_id: reader.logRun, after: reader.starts[index]});
    }
    Connections {
        target: activity
        function onPageStartsChanged() {
            if (activity.eventsRun && activity.eventsRun === reader.logRun)
                reader.starts = activity.pageStarts;
        }
    }
    color: surface
    font.pixelSize: 13
    palette.windowText: ink
    palette.buttonText: ink
    palette.text: ink
    palette.placeholderText: quiet
    palette.mid: quiet
    palette.button: dark ? "#303030" : "#f1f1f1"
    palette.brightText: critical
    palette.midlight: chosen
    // The fallback picker uses Light for the toolbars and a translucent
    // highlight on the current folder. Keep its foreground high-contrast.
    palette.light: surface
    palette.dark: chosen
    palette.window: group
    palette.base: dark ? "#262626" : "#ffffff"
    palette.toolTipBase: group
    palette.toolTipText: ink
    palette.highlight: accent
    palette.highlightedText: ink
    contentItem.palette.highlightedText: win.surface
    readonly property var fixturePage: [activity, routes, workflows, integrations, usage, preferences][page] || null
    function finishQuit() {
        hide();
        Qt.quit();
    }
    function requestQuit() {
        if (routes.saving || workflows.saving || integrations.saving || preferences.pending) {
            notify(t("Saving changes…", "Сохраняем изменения…"));
            return;
        }
        if (routes.dirty || workflows.dirty || integrations.dirty) {
            if (!visible)
                show();
            quitDialog.open();
        } else
            finishQuit();
    }
    onClosing: event => {
        event.accepted = false;
        if (cfg.tray && trayAvailable)
            hide();
        else
            requestQuit();
    }
    PanelDialog {
        id: quitDialog
        app: win
        width: 440
        title: win.t("Discard unsaved changes and quit?", "Выйти без сохранения изменений?")
        confirmText: win.t("Discard and quit", "Выйти без сохранения")
        onAccepted: win.finishQuit()
    }
    property bool trayAvailable: false
    property bool windowWasShown: false
    onVisibleChanged: if (visible) windowWasShown = true
    function quitIfUnreachable() {
        // A late reply can disable the tray after the user hid the panel.
        // Only a background startup that never displayed a window can exit.
        Qt.callLater(() => {
            if (win.visible || win.trayAvailable)
                return;
            if (win.windowWasShown)
                win.showNormal();
            else if (Qt.application.arguments.includes("--tray"))
                Qt.quit();
        });
    }
    property int previousPage: 0
    onPageChanged: {
        clearSearch();
        if (motion) {
            slide.from = page > previousPage ? -6 : 6;
            arrival.restart();
        }
        previousPage = page;
    }
    Component.onCompleted: {
        call("load");
        call("activity");
        call("hosts");
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag.startsWith("usage-") || tag.startsWith("connection-") || tag.startsWith("discover-") ||
                (tag.startsWith("log-") && tag !== "log-" + reader.serial))
                return;
            if (tag.startsWith("save-")) {
                const source = tag === "save-targets" ? integrations : tag === "save-routes" ? routes : null;
                if (!message && source?.renamingEntry && source.revision === win.revision) {
                    if (source === integrations)
                        routes.followRename(source, data.catalog);
                    workflows.followRename(source, data.catalog);
                }
                tag = "save";
            }
            if (message) {
                if (tag === "load" || tag === "error")
                    win.quitIfUnreachable();
                if (message === "catalog changed, reload before saving" && ["save", "preferences", "sync"].includes(tag))
                    win.call("load");
                win.notify(win.message(message));
                return;
            }
            if (tag === "load" || tag === "save" || tag === "preferences" || tag === "sync") {
                win.revision = data.revision;
                const wasPending = win.migrationPending;
                win.migrationPending = data.migration_pending === true;
                win.cfg = data.catalog;
                win.commands = data.commands || [];
                win.teamPolicies = data.team_policies || {};
                win.loaded = true;
                let notices = (win.cfg.notices || []).join("\n");
                if (win.migrationPending && !wasPending) {
                    const warning = win.t("Previewing 0.x. Saving catalog changes or refreshing commands will migrate your settings and create a backup.", "Предпросмотр 0.x. Сохранение изменений в каталоге или обновление команд перенесёт настройки и создаст резервную копию.");
                    win.showText(win.t("Migration preview", "Предпросмотр миграции"), warning + "\n\n" + notices);
                } else if (!win.migrationPending && notices && native.preference("notices") !== notices) {
                    native.put("notices", notices);
                    win.showText(win.t("Command and access changes", "Изменения команд и доступа"), notices);
                }
                win.trayAvailable = native.showTray(win.cfg.tray);
                win.quitIfUnreachable();
                if (tag === "save")
                    win.notify(win.t("Saved", "Сохранено"));
            } else if (tag === "activity")
                win.updateRuns(data);
            else if (tag === "hosts")
                win.hosts = data;
            else if (tag === "install")
                win.call("hosts");
            else if (tag === "inspect")
                win.showText(win.t("Result", "Результат"), JSON.stringify(data, null, 2));
            else if (tag.startsWith("log-")) {
                win.showText(win.t("Log", "Журнал"), JSON.stringify(data, null, 2));
                reader.logPage = reader.requestedPage;
            } else if (tag === "check")
                win.notify(win.t("Graph validated", "Граф проверен"));
            else if (tag === "stop")
                win.call("activity");
        }
    }
    background: Rectangle {
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: win.dark ? "#454545" : "#f3f3f3" }
            GradientStop { position: 0.45; color: win.dark ? "#303030" : "#e6e6e6" }
            GradientStop { position: 1; color: win.dark ? "#2b2b2b" : "#dfdfdf" }
        }
    }
    RowLayout {
        x: 104
        width: win.width - x - 22
        height: 58
        spacing: 10
        Label {
            text: win.tabs[win.page]
            font.pixelSize: 23
            font.weight: Font.DemiBold
        }
        Rectangle {
            radius: 11
            color: Qt.alpha(win.ink, 0.065)
            implicitWidth: countLabel.implicitWidth + 16
            implicitHeight: 21
            Label {
                id: countLabel
                anchors.centerIn: parent
                text: win.counts[win.page]
                font.pixelSize: 12
            }
        }
        ActionButton {
            objectName: "showLive"
            visible: win.page === 0 && activity.live.length > 0
            compact: true
            symbol: "running"
            text: win.t("Active", "В работе") + " · " + activity.live.length
            onClicked: activity.showLive()
        }
        Item { Layout.fillWidth: true }
        Field {
            id: searchBox
            objectName: "search"
            visible: win.page !== 5 && !(win.page === 2 && workflows.editingWorkflow)
            Layout.preferredWidth: 220
            placeholderText: win.t("Search", "Поиск")
            leftPadding: 34
            rightPadding: 39
            onTextChanged: win.filter = {page: win.page, text: text.trim().toLowerCase()}
            Keys.onEscapePressed: clear()
            background: Glass {
                radius: 16
                edge: searchBox.activeFocus ? win.quiet : win.line
            }
            Shortcut {
                sequences: [StandardKey.Find]
                enabled: searchBox.visible && !reader.opened
                onActivated: {
                    searchBox.forceActiveFocus();
                    searchBox.selectAll();
                }
            }
            Glyph { x: 11; y: 8; width: 16; height: 16; symbol: "search"; tone: win.quiet }
            Label {
                anchors.right: parent.right
                anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                visible: !searchBox.text && !searchBox.activeFocus
                text: "Ctrl+F"
                font.pixelSize: 11
                color: win.quiet
            }
            AbstractButton {
                width: 30
                height: 32
                x: parent.width - width
                visible: !!searchBox.text
                Accessible.name: win.t("Clear", "Очистить")
                onClicked: {
                    searchBox.clear();
                    searchBox.forceActiveFocus();
                }
                Glyph { anchors.centerIn: parent; width: 15; height: 15; symbol: "close" }
            }
        }
    }
    Rail { x: 14; y: 58; app: win }
    Rectangle {
        x: 102
        y: 58
        width: win.width - x - 14
        height: win.height - y - 14
        color: win.surface
        radius: 19
        border.color: Qt.alpha(win.ink, 0.09)
        StackLayout {
            id: pages
            anchors.fill: parent
            anchors.margins: 1
            currentIndex: win.page
            transform: Translate { id: offset }
            ParallelAnimation {
                id: arrival
                NumberAnimation { id: slide; target: offset; property: "y"; to: 0; duration: 210; easing.type: Easing.OutCubic }
                NumberAnimation { target: pages; property: "opacity"; from: 0.38; to: 1; duration: 210; easing.type: Easing.OutCubic }
            }
            Activity {
                id: activity
                app: win
                search: win.searchFor(0)
            }
            Library {
                id: routes
                app: win
                group: "routes"
                search: win.searchFor(1)
            }
            Library {
                id: workflows
                app: win
                group: "workflows"
                search: win.searchFor(2)
            }
            Library {
                id: integrations
                app: win
                group: "targets"
                search: win.searchFor(3)
            }
            Usage { id: usage; app: win; search: win.searchFor(4) }
            Preferences {
                id: preferences
                app: win
            }
        }
    }
    Rectangle {
        visible: !!win.error
        color: win.ink
        radius: 14
        width: Math.min(win.width - 40, info.implicitWidth + 34)
        height: info.height + 20
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 15
        anchors.horizontalCenter: parent.horizontalCenter
        Text {
            id: info
            text: win.error
            color: win.surface
            textFormat: Text.PlainText
            width: parent.width - 32
            wrapMode: Text.Wrap
            anchors.centerIn: parent
        }
        Timer {
            id: dismiss
            interval: 4800
            onTriggered: win.error = ""
        }
    }
    PanelDialog {
        id: reader
        property int serial: 0
        property string logRun
        property var starts: [0]
        property int requestedPage: 0
        property int logPage: -1
        onClosed: serial++
        app: win
        width: win.width * .85
        height: win.height * .8
        footer: RowLayout {
            visible: reader.logPage >= 0 && reader.starts.length > 1
            Item { Layout.fillWidth: true }
            ActionButton {
                Layout.bottomMargin: 12
                iconOnly: true
                symbol: "left"
                text: win.t("Previous page", "Предыдущая страница")
                enabled: reader.logPage > 0
                onClicked: win.loadLogPage(reader.logPage - 1)
            }
            Label {
                Layout.bottomMargin: 12
                text: (reader.logPage + 1) + " / " + reader.starts.length
            }
            ActionButton {
                Layout.bottomMargin: 12
                objectName: "nextLogPage"
                iconOnly: true
                symbol: "right"
                text: win.t("Next page", "Следующая страница")
                enabled: reader.logPage + 1 < reader.starts.length
                onClicked: win.loadLogPage(reader.logPage + 1)
            }
            Item { Layout.fillWidth: true }
        }
        contentItem: ScrollView {
            TextArea {
                id: readText
                objectName: "reportText"
                textFormat: TextEdit.PlainText
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                font.family: "monospace"
            }
        }
    }
}
