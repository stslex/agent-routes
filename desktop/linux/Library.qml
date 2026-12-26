import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: lib
    required property var app
    required property string group
    readonly property bool routes: group === "routes"
    readonly property bool graphs: group === "workflows"
    readonly property var entries: app.cfg[group]
    readonly property var keys: Object.keys(entries).filter(k => (k + " " + entries[k].name).toLowerCase().includes(app.search))
    property string original: ""
    property string key: ""
    property var draft: null
    property string revision
    property string savedEntryJSON
    property bool migrationPending
    property bool saving: false
    enabled: app.loaded && !saving
    property bool changed: false
    property var rename: null
    readonly property bool dirty: changed || rename !== null
    readonly property bool validID: !rename || (/^[a-z][a-z0-9-]{0,39}$/.test(rename.text)
        && draft.graph.nodes.some(n => n.id === rename.source) && !draft.graph.nodes.some(n => n.id === rename.text))
    readonly property var form: panelLoader.item
    property string nextKey: ""
    property var undo: []
    property var redo: []
    property var kinds: ["codex", "hermes", "opencode", "zai", "agy"]
    function reset(k) {
        rename = null;
        changed = false;
        edit(k);
    }
    function edit(k) {
        if (dirty) {
            nextKey = k;
            discard.open();
            return;
        }
        if (k && !entries[k])
            k = "";
        original = k;
        key = k;
        revision = app.revision;
        migrationPending = app.migrationPending;
        savedEntryJSON = k ? JSON.stringify(entries[k]) : "";
        undo = [];
        redo = [];
        draft = k ? JSON.parse(JSON.stringify(entries[k])) : routes ? {
            enabled: true,
            participants: []
        } : graphs ? {
            key: app.uuid(),
            graph: {
                kind: "workflow",
                nodes: [],
                workflows: []
            },
            layout: {},
            installed: false
        } : {
            kind: "codex",
            proxy: "default"
        };
    }
    function change(k, v) {
        if (!draft || draft[k] === v)
            return;
        changeFields({
            [k]: v
        });
    }
    function changeFields(values) {
        if (graphs) {
            undo = undo.slice(-49).concat([draft]);
            redo = [];
        }
        draft = Object.assign({}, draft, values);
        changed = true;
    }
    function undoChange() {
        if (rename) {
            rename = null;
        } else if (undo.length) {
            redo = redo.concat([draft]);
            draft = undo[undo.length - 1];
            undo = undo.slice(0, -1);
        }
    }
    function send(remove) {
        if (!app.loaded || saving || !draft || (graphs && !remove && (!form || !form.commitID())))
            return;
        saving = true;
        app.call("save-" + group, {
            action: "save",
            group: group,
            key: remove ? original : key,
            original: original,
            new: !original,
            delete: remove,
            value: graphs && !remove ? Object.assign({}, draft, {graph: form.normalizedGraph()}) : draft,
            revision: revision
        });
    }
    onEntriesChanged: refresh()
    function refresh() {
        if (!entries || saving || !app.loaded)
            return;
        if (dirty) {
            if (migrationPending === app.migrationPending && (original ? JSON.stringify(entries[original]) === savedEntryJSON : !entries[key]))
                revision = app.revision;
        } else if (original && entries[original]) {
            if (JSON.stringify(entries[original]) !== savedEntryJSON || migrationPending !== app.migrationPending)
                edit(original);
            else
                revision = app.revision;
        } else if (!draft || original)
            edit(keys[0] || "");
        else {
            revision = app.revision;
            migrationPending = app.migrationPending;
        }
    }
    Connections {
        target: lib.app
        function onLoadedChanged() {
            if (!lib.draft && lib.keys.length)
                lib.edit(lib.keys[0]);
        }
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "save-" + lib.group && lib.saving) {
                if (message) {
                    lib.saving = false;
                    return;
                }
                // Keep the component alive until all listeners have received
                // the new catalog, then replace the document exactly once.
                Qt.callLater(() => {
                    let k = lib.entries[lib.key] ? lib.key : lib.keys[0];
                    lib.reset(k || "");
                    lib.saving = false;
                });
            }
        }
    }
    Dialog {
        id: discard
        title: app.t("Discard changes?", "Отменить изменения?")
        standardButtons: Dialog.Ok | Dialog.Cancel
        modal: true
        anchors.centerIn: Overlay.overlay
        onAccepted: lib.reset(lib.nextKey)
    }
    Dialog {
        id: remove
        title: app.t("Delete", "Удалить") + " " + lib.original + "?"
        standardButtons: Dialog.Ok | Dialog.Cancel
        modal: true
        anchors.centerIn: Overlay.overlay
        onAccepted: lib.send(true)
    }
    ColumnLayout {
        id: sidebar
        x: 12
        y: 12
        width: Math.min(295, lib.width * .28)
        height: Math.max(1, lib.height - 24)
        Button {
            text: "+   " + app.t("New", "Создать")
            Layout.fillWidth: true
            onClicked: lib.edit("")
        }
        ListView {
            Layout.fillHeight: true
            Layout.fillWidth: true
            model: lib.keys
            clip: true
            spacing: 4
            delegate: ItemDelegate {
                required property string modelData
                property var entry: lib.entries[modelData] || ({})
                width: ListView.view.width
                height: 64
                onClicked: lib.edit(modelData)
                background: Rectangle {
                    radius: 10
                    color: lib.original === modelData ? app.chosen : app.group
                }
                contentItem: ColumnLayout {
                    Label {
                        Layout.fillWidth: true
                        font.bold: true
                        elide: Text.ElideRight
                        text: entry.name || modelData
                    }
                    Label {
                        Layout.fillWidth: true
                        color: app.quiet
                        elide: Text.ElideRight
                        text: (entry.kind ? entry.kind + "  ·  " : "$") + (entry.conflict_name || modelData)
                    }
                }
            }
        }
    }
    Rectangle {
        id: divider
        anchors.left: sidebar.right
        anchors.leftMargin: 12
        width: 1
        height: lib.height
        color: app.line
    }
    ColumnLayout {
        anchors.left: divider.right
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.margins: 16
        Label {
            visible: !lib.draft
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            text: app.t("Create your first entry", "Создайте первую запись")
            color: app.quiet
        }
        RowLayout {
            visible: !!lib.draft
            Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                font.bold: true
                font.pixelSize: 20
                text: lib.draft?.name || lib.key || app.t("New", "Новая запись")
            }
            ToolButton {
                visible: !!lib.original
                text: app.t("Delete", "Удалить")
                onClicked: remove.open()
            }
            ToolButton {
                visible: lib.dirty
                text: app.t("Reset", "Сброс")
                onClicked: lib.reset(lib.original)
            }
            Button {
                highlighted: true
                text: app.t("Save", "Сохранить")
                enabled: lib.dirty && lib.validID && !lib.saving && !!lib.key
                onClicked: lib.send(false)
            }
        }
        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            ColumnLayout {
                visible: !!lib.draft
                width: Math.max(1, parent.width - 12)
                spacing: 10
                RowLayout {
                    TextField {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        text: lib.key
                        placeholderText: "ID"
                        onTextEdited: {
                            lib.key = text;
                            lib.changed = true;
                        }
                    }
                    TextField {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        text: lib.draft?.name || ""
                        placeholderText: app.t("Name", "Название")
                        onTextEdited: lib.change("name", text)
                    }
                }
                Loader {
                    id: panelLoader
                    Layout.fillWidth: true
                    active: lib.app.loaded
                    sourceComponent: lib.graphs ? graph : lib.routes ? team : connection
                }
                Item {
                    implicitHeight: 14
                }
            }
        }
    }
    Component {
        id: graph
        Workflow {
            app: lib.app
            editor: lib
        }
    }
    Component {
        id: team
        ColumnLayout {
            CheckBox {
                text: app.t("Enabled", "Включён")
                checked: !!lib.draft?.enabled
                onClicked: lib.change("enabled", checked)
            }
            RowLayout {
                Label {
                    text: app.t("Parallel limit", "Параллельно")
                }
                SpinBox {
                    from: 0
                    to: 100
                    value: lib.draft?.limit || 0
                    onValueModified: lib.change("limit", value || null)
                }
                Label {
                    text: app.t("0 · lead decides", "0 · решает ведущий")
                    color: app.quiet
                }
            }
            RowLayout {
                Label {
                    text: app.t("Call limit", "Лимит вызовов")
                }
                SpinBox {
                    from: 0
                    to: 10000
                    value: lib.draft?.calls || 0
                    onValueModified: lib.change("calls", value || null)
                }
            }
            TextField {
                Layout.fillWidth: true
                text: lib.draft?.public_instructions || ""
                placeholderText: app.t("Shared instructions", "Общие инструкции")
                onTextEdited: lib.change("public_instructions", text)
            }
            Participants {
                Layout.fillWidth: true
                app: lib.app
                rows: lib.draft?.participants || []
                onEdited: result => lib.change("participants", result)
            }
        }
    }
    Component {
        id: connection
        ColumnLayout {
            ComboBox {
                Layout.fillWidth: true
                model: lib.kinds
                currentIndex: model.indexOf(lib.draft?.kind)
                onActivated: if (currentText !== lib.draft.kind)
                    lib.changeFields({kind: currentText, google_login: false, codex_login: false})
            }
            TextField {
                visible: lib.draft?.kind === "hermes"
                Layout.fillWidth: true
                placeholderText: app.t("Hermes profile", "Профиль Hermes")
                text: lib.draft?.profile || ""
                onTextEdited: lib.change("profile", text)
            }
            Label {
                objectName: "loginWarning"
                Layout.fillWidth: true
                visible: !!lib.draft?.codex_login
                wrapMode: Text.Wrap
                text: app.t("This Hermes connection uses Codex login, which requires macOS. To use it on Linux, select a Hermes profile.",
                            "Для входа в Hermes через Codex нужна macOS. Для Linux выберите профиль Hermes.")
            }
            Button {
                visible: !!lib.draft?.codex_login
                text: app.t("Use Hermes profile", "Использовать профиль Hermes")
                onClicked: lib.change("codex_login", false)
            }
            TextField {
                Layout.fillWidth: true
                text: lib.draft?.proxy || ""
                placeholderText: app.t("Proxy name", "Имя прокси")
                onTextEdited: lib.change("proxy", text)
            }
            Button {
                text: app.t("Available models", "Доступные модели")
                enabled: !!lib.original && !lib.dirty
                onClicked: app.call("models", {
                    key: lib.key
                })
            }
        }
    }
}
