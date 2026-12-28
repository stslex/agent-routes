import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: view
    required property var app
    property bool writing: false
    readonly property bool pending: writing || save.running || access.writing
    readonly property bool ready: app.loaded && !writing
    property string section: "appearance"
    readonly property var items: [
        {key: "appearance", title: app.t("Appearance","Оформление"), subtitle: app.t("Theme and language","Тема и язык"), symbol: "appearance"},
        {key: "commands", title: app.t("Commands","Команды"), subtitle: app.t("Timeout and sync","Таймаут и обновление"), symbol: "terminal"},
        {key: "clients", title: app.t("MCP clients","Клиенты MCP"), subtitle: app.t("Connections","Подключения"), symbol: "clients"},
        {key: "access", title: app.t("Project access", "Доступ к проектам"), subtitle: app.t("Saved permissions", "Разрешения"), symbol: "review"},
        {key: "updates", title: app.t("Updates","Обновления"), subtitle: "Agent Routes", symbol: "refresh"}
    ]
    readonly property var current: items.find(i => i.key === section)
    function submit(values) {
        if (!ready)
            return;
        writing = true;
        app.call(values ? "preferences" : "sync", Object.assign({revision: app.revision}, values || {}));
    }
    function finish() {
        traySwitch.checked = Qt.binding(() => !!view.app.cfg.tray);
        timeoutSpin.value = Qt.binding(() => view.app.cfg.timeout_minutes || 30);
        writing = false;
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "preferences" || tag === "sync")
                view.finish();
            if (tag === "sync" && !message)
                app.notify(app.t("Commands refreshed", "Команды обновлены"));
        }
    }
    Divider { id: divider }
    SideList {
        x: 10; y: 14
        width: divider.x - 20
        height: parent.height - 26
        app: view.app
        model: view.items
        selection: view.section
        onChosen: key => view.section = key
    }
    RowLayout {
        x: divider.x + 17
        height: 64
        spacing: 10
        Mark { symbol: view.current.symbol; tone: app.toneFor(symbol); implicitWidth: 36 }
        Label { text: view.current.title; font.pixelSize: 20; font.weight: Font.DemiBold }
    }
    Rectangle { x: divider.x + 1; y: 64; width: parent.width - x; height: 1; color: app.line }
    ScrollView {
        id: settings
        anchors.left: divider.right
        anchors.right: parent.right
        y: 65
        height: view.height - y - 10
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            x: 18
            width: Math.max(1, settings.availableWidth - 36)
            spacing: 12
            Item { implicitHeight: 6 }
            FormGroup {
                visible: view.section === "appearance"
                RowLayout {
                    Label { Layout.fillWidth: true; text: app.t("Theme", "Тема") }
                    Choice {
                        model: [app.t("System", "Системная"), app.t("Light", "Светлая"), app.t("Dark", "Тёмная")]
                        selectedIndex: ["system", "light", "dark"].indexOf(app.theme)
                        onActivated: {
                            app.theme = ["system", "light", "dark"][currentIndex];
                            app.preference("theme", app.theme);
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: app.line }
                RowLayout {
                    Label { Layout.fillWidth: true; text: app.t("Language", "Язык") }
                    Choice {
                        model: [app.t("System", "Системный"), "Русский", "English"]
                        selectedIndex: ["system", "ru", "en"].indexOf(app.lang)
                        onActivated: {
                            app.lang = ["system", "ru", "en"][currentIndex];
                            app.preference("language", app.lang);
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: app.line }
                Toggle {
                    id: traySwitch
                    objectName: "traySwitch"
                    text: app.t("Show in system tray", "Показывать в трее")
                    enabled: view.ready && !save.running
                    checked: !!app.cfg.tray
                    onClicked: view.submit({tray: checked})
                }
            }
            FormGroup {
                visible: view.section === "commands"
                RowLayout {
                    Label { Layout.fillWidth: true; text: app.t("Timeout in minutes", "Таймаут в минутах") }
                    SpinBox {
                        id: timeoutSpin
                        objectName: "timeoutSpin"
                        enabled: view.ready
                        from: 1
                        to: 180
                        editable: true
                        implicitHeight: 34
                        implicitWidth: 130
                        background: Glass { radius: 17 }
                        down.indicator: Glyph {
                            x: 9; y: 8; width: 18; height: 18
                            symbol: "minus"
                            opacity: timeoutSpin.value > 1 ? 1 : 0.4
                        }
                        up.indicator: Glyph {
                            x: timeoutSpin.width - 27; y: 8; width: 18; height: 18
                            symbol: "plus"
                            opacity: timeoutSpin.value < 180 ? 1 : 0.4
                        }
                        value: app.cfg.timeout_minutes || 30
                        onValueModified: save.restart()
                        Timer {
                            id: save
                            interval: 350
                            onTriggered: view.submit({timeout_minutes: timeoutSpin.value})
                        }
                    }
                }
                ActionButton {
                    symbol: "refresh"
                    compact: true
                    text: app.migrationPending ? app.t("Migrate and refresh commands", "Перенести и обновить команды") : app.t("Refresh commands", "Обновить команды")
                    enabled: view.ready && !save.running
                    onClicked: view.submit(null)
                }
                Repeater {
                    model: app.cfg.notices || []
                    delegate: Label {
                        required property string modelData
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        textFormat: Text.PlainText
                        text: modelData
                        color: app.quiet
                    }
                }
            }
            FormGroup {
                visible: view.section === "clients"
                Repeater {
                    model: app.hosts
                    delegate: RowLayout {
                        id: client
                        required property var modelData
                        spacing: 10
                        Mark { symbol: client.modelData.host === "zcode" ? "terminal" : client.modelData.host; tone: app.toneFor(symbol) }
                        ColumnLayout {
                            spacing: 3
                            Label { text: app.client(client.modelData.host); font.weight: Font.Medium; font.pixelSize: 14 }
                            Label {
                                Layout.fillWidth: true
                                color: client.modelData.reason === "shared_servers" ? app.caution : app.quiet
                                elide: Text.ElideMiddle
                                font.pixelSize: 12
                                text: client.modelData.reason === "shared_servers"
                                    ? app.t("Import ~/.agents/mcp.json in ZCode first", "Сначала импортируйте ~/.agents/mcp.json в ZCode")
                                    : client.modelData.path || app.t("Configure manually", "Настройте вручную")
                                ToolTip.visible: pathHover.hovered
                                ToolTip.text: text
                                HoverHandler { id: pathHover }
                            }
                        }
                        ActionButton {
                            visible: ["available", "outdated"].includes(client.modelData.state)
                            compact: true
                            symbol: client.modelData.state === "outdated" ? "refresh" : "plus"
                            text: client.modelData.state === "outdated" ? app.t("Update", "Обновить") : app.t("Connect", "Подключить")
                            onClicked: app.call("install", {host: client.modelData.host})
                        }
                        Label {
                            visible: !["available", "outdated"].includes(client.modelData.state)
                            color: client.modelData.state === "existing" ? app.positive : app.caution
                            text: client.modelData.state === "existing" ? app.t("Connected", "Подключён")
                                : client.modelData.state === "conflict" ? app.t("Conflict", "Конфликт") : client.modelData.state
                        }
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: app.line }
                Label { text: app.t("Other client · executable and argument", "Другой клиент · программа и аргумент"); color: app.quiet }
                RowLayout {
                    Label { text: "agent-routes mcp"; font.family: "monospace"; Layout.fillWidth: true }
                    ActionButton {
                        symbol: "duplicate"; iconOnly: true
                        text: app.t("Copy command", "Скопировать команду")
                        onClicked: native.copy("agent-routes mcp")
                    }
                }
            }
            ProjectAccess {
                id: access
                app: view.app
                visible: view.section === "access"
            }
            FormGroup {
                visible: view.section === "updates"
                Label { text: "Agent Routes · Linux"; font.weight: Font.DemiBold }
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: app.t("Update Agent Routes through the Nix profile or the system configuration you used to install it.",
                                "Обновляйте Agent Routes через профиль Nix или конфигурацию системы, с помощью которой установили приложение.")
                    color: app.quiet
                }
            }
            Item { implicitHeight: 6 }
        }
    }
}
