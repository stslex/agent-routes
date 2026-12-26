import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: win
    width: 1060
    height: 750
    minimumWidth: 680
    minimumHeight: 520
    title: "Agent Routes"
    property int page: 0
    property string lang: native.preference("language") || "system"
    property string theme: native.preference("theme") || "system"
    readonly property bool ru: lang === "ru" || lang === "system" && Qt.locale().name.startsWith("ru")
    readonly property bool dark: theme === "dark" || theme === "system" && Qt.styleHints.colorScheme === Qt.Dark
    readonly property color ink: dark ? "#f0f0f0" : "#1b1b1b"
    readonly property color quiet: dark ? "#bababa" : "#585858"
    readonly property color accent: dark ? "#78baff" : "#075ec6"
    readonly property color line: dark ? "#42444b" : "#dedfe3"
    readonly property color surface: dark ? "#1b1c20" : "#ffffff"
    readonly property color group: dark ? "#282a2e" : "#f5f5f7"
    readonly property color chosen: dark ? "#283d55" : "#e6eefb"
    property var cfg: ({
            routes: {},
            targets: {},
            workflows: {},
            tray: true
        })
    property var runs: []
    property string lastRuns: "[]"
    function updateRuns(data) {
        const serialized = JSON.stringify(data);
        if (serialized !== lastRuns) {
            lastRuns = serialized;
            runs = data;
        }
    }
    property var hosts: []
    property bool migrationPending: false
    property string revision
    property string error
    property bool loaded: false
    property string search
    property var tabs: [t("Activity", "Активность"), t("Routes", "Маршруты"), t("Workflows", "Сценарии"), t("Integrations", "Интеграции"), t("Settings", "Настройки")]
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
    function notify(msg) {
        error = msg;
        dismiss.restart();
    }
    function showText(label, body) {
        reader.title = label;
        readText.text = body;
        reader.open();
    }
    color: surface
    font.pixelSize: 14
    palette.windowText: ink
    palette.buttonText: ink
    palette.text: ink
    palette.placeholderText: quiet
    palette.mid: quiet
    palette.button: group
    palette.window: group
    palette.base: surface
    palette.highlight: accent
    palette.highlightedText: surface
    readonly property var fixturePage: [activity, routes, workflows, integrations, preferences][page] || null
    onClosing: event => {
        if (cfg.tray && trayAvailable) {
            event.accepted = false;
            hide();
        } else
            Qt.quit();
    }
    property bool trayAvailable: false
    function quitIfUnreachable() {
        // The first reply can arrive while the QML component is being loaded.
        Qt.callLater(() => {
            if (!win.visible && !win.trayAvailable && Qt.application.arguments.includes("--tray"))
                Qt.quit();
        });
    }
    onPageChanged: searchBox.clear()
    Component.onCompleted: {
        call("load");
        call("activity");
        call("hosts");
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag.startsWith("save-"))
                tag = "save";
            if (message) {
                if (tag === "load" || tag === "error")
                    win.quitIfUnreachable();
                if (message === "catalog changed, reload before saving" && ["save", "preferences", "sync"].includes(tag))
                    win.call("load");
                win.notify(message === "Engine disconnected" ? win.t(message, "Связь с движком потеряна") :
                    message === "Engine unavailable" ? win.t(message, "Движок недоступен") :
                    message === "catalog changed, reload before saving" ? win.t(message, "Каталог изменился. Скопируйте свои правки и нажмите «Сброс».") : message);
                return;
            }
            if (tag === "load" || tag === "save" || tag === "preferences" || tag === "sync") {
                win.revision = data.revision;
                const wasPending = win.migrationPending;
                win.migrationPending = data.migration_pending === true;
                win.cfg = data.catalog;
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
            else if (tag === "models" || tag === "inspect" || tag === "events" || tag === "analytics")
                win.showText(tag, JSON.stringify(data, null, 2));
            else if (tag === "check")
                win.notify(win.t("Graph validated", "Граф проверен"));
            else if (tag === "stop")
                win.call("activity");
        }
    }
    Timer {
        interval: 1500
        repeat: true
        running: win.visible || win.trayAvailable
        onTriggered: win.call("activity")
    }
    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 119
            gradient: Gradient {
                GradientStop {
                    position: 0
                    color: win.surface
                }
                GradientStop {
                    position: 1
                    color: win.dark ? "#20242a" : "#f0f4fc"
                }
            }
            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 9
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Glyph {
                        symbol: 5
                        tone: win.accent
                        implicitWidth: 30
                        implicitHeight: 30
                    }
                    Label {
                        text: "Agent Routes"
                        font.pixelSize: 22
                        font.weight: Font.Bold
                        color: win.ink
                    }
                    Item {
                        Layout.fillWidth: true
                    }
                    TextField {
                        id: searchBox
                        placeholderTextColor: win.quiet
                        visible: win.page !== 4
                        placeholderText: win.t("Search", "Поиск")
                        Layout.preferredWidth: 220
                        onTextChanged: win.search = text.toLowerCase()
                        leftPadding: 15
                        background: Rectangle {
                            radius: 19
                            border.color: searchBox.activeFocus ? win.accent : win.line
                            color: win.surface
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 48
                    radius: 24
                    color: win.dark ? "#33363c" : "#e4e9f2"
                    border.color: win.line
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 4
                        spacing: 0
                        Repeater {
                            model: win.tabs
                            delegate: AbstractButton {
                                id: tab
                                required property int index
                                required property string modelData
                                Layout.fillHeight: true
                                Layout.fillWidth: true
                                Layout.preferredWidth: 1
                                onClicked: win.page = index
                                Accessible.name: modelData
                                background: Rectangle {
                                    radius: 20
                                    color: tab.index === win.page ? win.surface : tab.hovered ? win.group : "transparent"
                                    border.color: tab.activeFocus ? win.accent : "transparent"
                                }
                                contentItem: RowLayout {
                                    spacing: 7
                                    Item {
                                        Layout.fillWidth: true
                                    }
                                    Glyph {
                                        visible: win.width > 840
                                        symbol: tab.index
                                        tone: caption.color
                                    }
                                    Label {
                                        id: caption
                                        text: tab.modelData
                                        color: tab.index === win.page ? win.accent : win.ink
                                        font.pixelSize: win.width < 800 ? 12 : 15
                                        font.weight: Font.DemiBold
                                    }
                                    Item {
                                        Layout.fillWidth: true
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: win.line
        }
        StackLayout {
            currentIndex: win.page
            Layout.fillHeight: true
            Layout.fillWidth: true
            Activity {
                id: activity
                app: win
            }
            Library {
                id: routes
                app: win
                group: "routes"
            }
            Library {
                id: workflows
                app: win
                group: "workflows"
            }
            Library {
                id: integrations
                app: win
                group: "targets"
            }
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
    Dialog {
        id: reader
        anchors.centerIn: parent
        width: win.width * .85
        height: win.height * .8
        standardButtons: Dialog.Close
        modal: true
        contentItem: ScrollView {
            TextArea {
                id: readText
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                font.family: "monospace"
            }
        }
    }
}
