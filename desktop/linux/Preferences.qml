import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ScrollView {
    id: view
    required property var app
    property bool writing: false
    readonly property bool ready: app.loaded && !writing
    function submit(values) {
        if (!ready)
            return;
        writing = true;
        app.call(values ? "preferences" : "sync", Object.assign({revision: app.revision}, values || {}));
    }
    function finish(failed) {
        writing = false;
        if (failed) {
            traySwitch.checked = Qt.binding(() => !!view.app.cfg.tray);
            timeoutSpin.value = Qt.binding(() => view.app.cfg.timeout_minutes || 30);
        }
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "preferences" || tag === "sync")
                view.finish(!!message);
        }
    }
    contentWidth: availableWidth
    clip: true
    ColumnLayout {
        width: Math.min(view.availableWidth - 60, 720)
        x: (view.availableWidth - width) / 2
        spacing: 12
        Item {
            implicitHeight: 6
        }
        Label {
            font.bold: true
            font.pixelSize: 22
            text: app.t("Appearance", "Оформление")
        }
        RowLayout {
            Label {
                Layout.fillWidth: true
                text: app.t("Theme", "Тема")
            }
            ComboBox {
                model: [app.t("System", "Системная"), app.t("Light", "Светлая"), app.t("Dark", "Тёмная")]
                currentIndex: ["system", "light", "dark"].indexOf(app.theme)
                onActivated: {
                    app.theme = ["system", "light", "dark"][currentIndex];
                    app.preference("theme", app.theme);
                }
            }
        }
        RowLayout {
            Label {
                Layout.fillWidth: true
                text: app.t("Language", "Язык")
            }
            ComboBox {
                model: [app.t("System", "Системный"), "English", "Русский"]
                currentIndex: ["system", "en", "ru"].indexOf(app.lang)
                onActivated: {
                    app.lang = ["system", "en", "ru"][currentIndex];
                    app.preference("language", app.lang);
                }
            }
        }
        RowLayout {
            Label {
                Layout.fillWidth: true
                text: app.t("Show in system tray", "Показывать в трее")
            }
            Switch {
                id: traySwitch
                objectName: "traySwitch"
                enabled: view.ready && !save.running
                checked: !!app.cfg.tray
                onClicked: view.submit({tray: checked})
            }
        }
        RowLayout {
            Label {
                Layout.fillWidth: true
                text: app.t("Timeout in minutes", "Таймаут в минутах")
            }
            SpinBox {
                id: timeoutSpin
                objectName: "timeoutSpin"
                enabled: view.ready
                from: 1
                to: 180
                editable: true
                value: app.cfg.timeout_minutes || 30
                onValueModified: save.restart()
                Timer {
                    id: save
                    interval: 350
                    onTriggered: view.submit({timeout_minutes: timeoutSpin.value})
                }
            }
        }
        Rectangle {
            color: app.line
            implicitHeight: 1
            Layout.fillWidth: true
        }
        Label {
            font.bold: true
            font.pixelSize: 19
            text: app.t("MCP clients", "Клиенты MCP")
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: app.quiet
            text: app.t("For other clients use agent-routes mcp in the working folder.", "Для других клиентов запустите agent-routes mcp в рабочей папке.")
        }
        Repeater {
            model: app.hosts
            delegate: RowLayout {
                required property var modelData
                Label {
                    font.bold: true
                    text: modelData.host
                    Layout.preferredWidth: 100
                }
                Label {
                    Layout.fillWidth: true
                    color: app.quiet
                    elide: Text.ElideMiddle
                    wrapMode: Text.Wrap
                    text: modelData.reason === "shared_servers" ? app.t("Import ~/.agents/mcp.json in ZCode first", "Сначала импортируйте ~/.agents/mcp.json в ZCode") : modelData.path || app.t("Configure manually", "Настройте вручную")
                }
                Button {
                    enabled: ["available", "outdated"].includes(modelData.state)
                    text: modelData.state === "outdated" ? app.t("Update", "Обновить") : modelData.state === "existing" ? app.t("Configured", "Подключено") : app.t("Connect", "Подключить")
                    onClicked: app.call("install", {
                        host: modelData.host
                    })
                }
            }
        }
        Button {
            text: app.migrationPending ? app.t("Migrate and refresh commands", "Перенести настройки и обновить команды") : app.t("Refresh commands", "Обновить команды")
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
        Item {
            implicitHeight: 14
        }
    }
}
