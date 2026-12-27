import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: view
    objectName: "integrationEditor"
    required property var editor
    readonly property var app: editor.app
    readonly property var draft: editor.draft || ({})
    readonly property bool antigravity: draft.kind === "agy"
    readonly property bool valid: !!draft.kind && (!draft.profile || /^[a-z][a-z0-9-]{0,39}$/.test(draft.profile))
    readonly property var options: ({kind:draft.kind, profile:draft.profile || "",
        codex_login:!!draft.codex_login, google_login:!!draft.google_login,
        keyring_account:antigravity ? draft.keyring_account || null : null})
    readonly property string source: JSON.stringify([editor.original, options])
    readonly property var levels: discovered?.model_levels?.[modelField.text] || discovered?.levels || []
    property var discovered: null
    property bool loading: false
    property string modelError
    property int serial: 0
    property string outcome
    property bool success: false
    property bool busy: false
    spacing: 12
    function discover() {
        serial++;
        loading = false;
        modelError = "";
        busy = false;
        outcome = "";
        delay.stop();
        if (visible && valid)
            delay.start();
    }
    function loadModels(refresh) {
        loading = true;
        modelError = "";
        outcome = "";
        app.call("connection-models-" + (++serial), {action:"models", connection:options, refresh:refresh});
    }
    function showModels(data, message) {
        loading = false;
        modelError = app.message(message || data?.warning || "");
        if (message) return;
        if (antigravity && !data.models?.length && discovered?.models?.length) {
            discovered = Object.assign({}, discovered, {available:data.available});
            return;
        }
        discovered = data;
        if (!modelField.text && data.models?.length)
            modelField.text = data.models[0];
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
        onTriggered: view.loadModels(false)
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "connection-models-" + view.serial) {
                view.showModels(data, message);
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
                color: view.loading || !view.discovered ? view.app.quiet : view.discovered.available ? view.app.positive : view.app.caution
                wrapMode: Text.Wrap
                text: {
                    if (view.loading || delay.running)
                        return view.app.t("Loading models…","Загружаем модели…");
                    if (!view.discovered) return "";
                    if (!view.discovered.available)
                        return view.app.t("Client not found", "Клиент не найден");
                    const count = view.discovered.models?.length || 0;
                    return count ? view.app.t("Models found", "Найдено моделей") + " · " + count
                                 : view.app.t("Client found. Enter a model ID.", "Клиент найден. Введите ID модели.");
                }
            }
            ActionButton {
                objectName: "refreshModels"
                text: view.app.t("Refresh models", "Обновить модели")
                symbol: "refresh"; iconOnly: !view.antigravity
                compact: true
                enabled: view.valid && !delay.running && !view.loading
                onClicked: view.loadModels(true)
            }
        }
        Label {
            visible: !!view.modelError
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            color: view.app.caution
            text: view.modelError
        }
        Flow {
            id: catalog
            Layout.fillWidth: true
            Layout.minimumWidth: 1
            visible: modelButtons.count > 0
            spacing: 6
            Repeater {
                id: modelButtons
                model: view.antigravity ? view.discovered?.models || [] : []
                delegate: AbstractButton {
                    id: option
                    required property string modelData
                    objectName: "model-" + modelData
                    width: Math.min(catalog.width, name.implicitWidth + 38)
                    height: 32
                    checked: modelField.text === modelData
                    Accessible.name: modelData
                    Accessible.selected: checked
                    onClicked: modelField.text = modelData
                    ToolTip.visible: hovered && name.truncated
                    ToolTip.text: modelData
                    background: Glass {
                        selected: option.checked
                        edge: option.visualFocus ? view.app.accent : option.checked ? view.app.positive : view.app.line
                        tint: Qt.alpha(view.app.positive, option.checked ? 0.1 : option.hovered ? 0.05 : 0)
                    }
                    Glyph {
                        x: 8; anchors.verticalCenter: parent.verticalCenter
                        width: 14; height: 14
                        visible: option.checked
                        symbol: "check"; tone: view.app.positive
                    }
                    Label {
                        id: name
                        anchors.centerIn: parent
                        anchors.horizontalCenterOffset: option.checked ? 7 : 0
                        width: Math.min(implicitWidth, Math.max(0, option.width - 38))
                        text: option.modelData
                        textFormat: Text.PlainText
                        font.pixelSize: 13
                        elide: Text.ElideMiddle
                    }
                }
            }
        }
        RowLayout {
            visible: !!view.discovered
            Label { text: view.app.t("Model", "Модель") }
            Field {
                id: modelField
                objectName: "connectionModel"
                Layout.fillWidth: true
                Layout.minimumWidth: 1
                placeholderText: view.app.t("Enter ID", "Введите ID")
                onTextChanged: view.outcome = ""
            }
            Choice {
                visible: !view.antigravity && model.length > 0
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
            enabled: !!modelField.text && !!effort.currentText && view.valid && !delay.running && !view.loading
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
