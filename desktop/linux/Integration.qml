import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: view
    objectName: "integrationEditor"
    required property var editor
    readonly property var app: editor.app
    readonly property var draft: editor.draft || ({})
    readonly property bool valid: !!draft.kind && (!draft.profile || /^[a-z][a-z0-9-]{0,39}$/.test(draft.profile))
    readonly property var options: ({kind:draft.kind, profile:draft.profile || "",
        codex_login:!!draft.codex_login, google_login:!!draft.google_login})
    readonly property string source: JSON.stringify([editor.original, options])
    readonly property var levels: discovered?.model_levels?.[modelField.text] || discovered?.levels || []
    property var discovered: null
    property int serial: 0
    property string outcome
    property bool success: false
    property bool busy: false
    spacing: 12
    function discover() {
        serial++;
        busy = false;
        outcome = "";
        delay.stop();
        if (visible && valid)
            delay.start();
    }
    onSourceChanged: {
        discovered = null;
        modelField.clear();
        discover();
    }
    onVisibleChanged: discover()
    onDraftChanged: {
        outcome = "";
        // Undo and redo can replace the tested draft while its controls
        // are disabled. Proxy changes do not trigger model discovery.
        if (busy) {
            serial++;
            busy = false;
        }
    }
    Timer {
        id: delay
        interval: 150
        onTriggered: view.app.call("connection-models-" + view.serial, {action:"models", connection:view.options})
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "connection-models-" + view.serial) {
                view.discovered = message ? null : data;
                view.success = false;
                view.outcome = view.app.message(message);
                if (!modelField.text && data?.models?.length)
                    modelField.text = data.models[0];
            } else if (tag === "connection-test-" + view.serial) {
                view.busy = false;
                view.success = !message;
                view.outcome = view.app.message(message) || view.app.t("Configuration checked", "Настройки проверены");
            }
        }
    }
    Label { text: view.app.t("Connection", "Подключение"); font.weight: Font.DemiBold }
    FormGroup {
        enabled: !view.busy
        RowLayout {
            Label { text: view.app.t("Client", "Клиент"); Layout.fillWidth: true }
            Choice {
                objectName: "connectionKind"
                model: view.editor.kinds.map(k => view.app.client(k))
                selectedIndex: view.editor.kinds.indexOf(view.draft.kind)
                onActivated: {
                    const kind = view.editor.kinds[currentIndex];
                    if (kind === view.draft.kind) return;
                    const change = {kind:kind};
                    if (kind !== "hermes") Object.assign(change, {profile:"", codex_login:false});
                    if (kind !== "agy") Object.assign(change, {google_login:false, keyring_account:null});
                    if (!["hermes","opencode","zai"].includes(kind)) change.proxy = "default";
                    view.editor.changeFields(change);
                }
            }
        }
        RowLayout {
            visible: view.draft.kind === "hermes"
            Label { text: view.app.t("Hermes profile", "Профиль Hermes") }
            Field {
                objectName: "connectionProfile"
                Layout.fillWidth: true
                text: view.draft.profile || ""
                onTextEdited: view.editor.change("profile", text)
            }
        }
        Label {
            visible: !!view.draft.profile && !view.valid
            color: view.app.caution
            text: view.app.t("Invalid profile ID", "Некорректный ID профиля")
        }
        Label {
            objectName: "loginWarning"
            Layout.fillWidth: true
            visible: !!view.draft.codex_login
            wrapMode: Text.Wrap
            color: view.app.caution
            text: view.app.t("This Hermes connection uses Codex login, which requires macOS. To use it on Linux, select a Hermes profile.",
                        "Для входа в Hermes через Codex нужна macOS. Для Linux выберите профиль Hermes.")
        }
        ActionButton {
            visible: !!view.draft.codex_login
            text: view.app.t("Use Hermes profile", "Использовать профиль Hermes")
            onClicked: view.editor.change("codex_login", false)
        }
        RowLayout {
            visible: ["hermes","opencode","zai"].includes(view.draft.kind)
            Label { text: view.app.t("Proxy", "Прокси") }
            Field {
                Layout.fillWidth: true
                text: view.draft.proxy || ""
                placeholderText: "default"
                onTextEdited: view.editor.change("proxy", text)
            }
        }
    }
    Label { text: view.app.t("Models", "Модели"); font.weight: Font.DemiBold }
    FormGroup {
        enabled: !view.busy
        RowLayout {
            Label {
                Layout.fillWidth: true
                color: !view.discovered ? view.app.quiet : view.discovered.available ? view.app.positive : view.app.caution
                wrapMode: Text.Wrap
                text: {
                    if (!view.discovered)
                        return view.valid && !view.outcome ? view.app.t("Reading local models…","Ищем модели у клиента…") : "";
                    if (!view.discovered.available)
                        return view.app.t("Client not found", "Клиент не найден");
                    const count = view.discovered.models?.length || 0;
                    return count ? view.app.t("Models found", "Найдено моделей") + " · " + count
                                 : view.app.t("Client found. Enter a model ID.", "Клиент найден. Введите ID модели.");
                }
            }
            ActionButton {
                text: view.app.t("Refresh models", "Обновить модели")
                symbol: "refresh"; iconOnly: true
                enabled: view.valid && !delay.running
                onClicked: view.discover()
            }
        }
        RowLayout {
            visible: !!view.discovered
            Label { text: view.app.t("Model", "Модель") }
            Field {
                id: modelField
                Layout.fillWidth: true
                Layout.minimumWidth: 1
                placeholderText: view.app.t("Enter ID", "Введите ID")
                onTextChanged: view.outcome = ""
            }
            Choice {
                visible: model.length > 0
                model: view.discovered?.models || []
                selectedIndex: model.indexOf(modelField.text)
                displayText: view.app.t("Available models", "Доступные модели")
                onActivated: modelField.text = currentText
            }
        }
        RowLayout {
            visible: view.levels.length > 0
            Label { text: view.app.t("Effort", "Усилие"); Layout.fillWidth: true }
            Choice {
                id: effort
                property string preferred
                model: view.levels
                selectedIndex: model.length ? Math.max(0, model.indexOf(preferred)) : -1
                onActivated: preferred = currentText
                onCurrentTextChanged: view.outcome = ""
            }
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: view.app.quiet
            font.pixelSize: 12
            text: view.app.t("Checks local configuration without sending a model request. The test model and effort are not saved.",
                          "Проверяются локальные настройки без запроса к модели. Модель и усилие для проверки не сохраняются.")
        }
        ActionButton {
            visible: !!view.discovered
            enabled: !!modelField.text && !!effort.currentText && view.valid && !delay.running
            symbol: "review"
            text: view.app.t("Check configuration", "Проверить настройки")
            onClicked: {
                view.busy = true;
                view.outcome = "";
                view.app.call("connection-test-" + (++view.serial), {action:"test_connection",
                    connection:view.draft, model:modelField.text, effort:effort.currentText});
            }
        }
        Label {
            visible: !!view.outcome
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: view.success ? view.app.positive : view.app.caution
            text: view.outcome
        }
    }
}
