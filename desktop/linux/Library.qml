import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "Draft.js" as Draft

Item {
    id: lib
    required property var app
    required property string search
    required property string group
    readonly property bool routes: group === "routes"
    readonly property bool graphs: group === "workflows"
    readonly property var entries: app.cfg[group]
    property bool editingWorkflow: false
    property bool newSet: false
    property bool nextSet: false
    property bool returning: false
    property string selectAfterSave
    readonly property bool validKey: /^[a-z][a-z0-9-]{0,39}$/.test(key)
    readonly property var keys: Object.keys(entries).sort()
    readonly property var items: keys.map(k => descriptor(k, entries[k])).filter(row =>
        [row.key,row.title,row.subtitle].join(" ").toLowerCase().includes(search))
    readonly property var current: descriptor(key, draft || {})
    function descriptor(k, entry) {
        let symbol = entry.kind, subtitle = app.client(symbol) + " · " + k;
        if (routes || graphs) {
            subtitle = entry.conflict_name ? "$" + entry.conflict_name + " · ID " + k : "$" + k;
            if (graphs)
                symbol = entry.graph?.kind === "multi" ? "workflows" : "workflow";
            else if (entry.enabled === false) {
                symbol = "interrupted";
                subtitle += app.t(" · Off", " · Выкл.");
            } else
                symbol = (entry.participants?.length === 1 && app.cfg.targets[entry.participants[0].integration]?.kind) || "team";
        } else if (symbol === "hermes" && (entry.codex_login || entry.profile))
            subtitle = entry.codex_login ? app.t("Via Codex", "Через Codex") : app.t("Profile · ", "Профиль · ") + entry.profile;
        else if (symbol === "agy")
            subtitle = "Google";
        return {key:k, title:entry.name || k, subtitle:subtitle, symbol:symbol || "targets"};
    }
    function select(k, multi = false, back = false) {
        if (saving)
            return;
        nextKey = k;
        nextSet = multi;
        returning = back;
        if (dirty)
            discard.open();
        else
            loadNext();
    }
    function loadNext() {
        newSet = nextSet;
        reset(nextKey);
        editingWorkflow = graphs && !nextKey && !returning;
        if (editingWorkflow)
            app.clearSearch();
    }
    property string original: ""
    property string key: ""
    property var draft: null
    property string revision
    property string savedEntryJSON
    property bool migrationPending
    property bool saving: false
    property bool renamingEntry: false
    enabled: app.loaded && !saving
    property var saved: null
    property var rename: null
    readonly property string savedContent: JSON.stringify(saved)
    readonly property bool dirty: key !== original || rename !== null
        || (draft !== saved && JSON.stringify(draft) !== savedContent)
    readonly property bool validID: !rename || (/^[a-z][a-z0-9-]{0,39}$/.test(rename.text)
        && draft.graph.nodes[rename.index]?.id === rename.source && !draft.graph.nodes.some(n => n.id === rename.text))
    readonly property var form: panelLoader.item
    readonly property bool limitsValid: graphs ? !!form?.limitsValid : !routes || !!entryLoader.item?.limitsValid
    property string nextKey: ""
    property var undo: []
    property var redo: []
    property var kinds: ["codex", "hermes", "opencode", "zai", "agy"]
    function reset(k) {
        rename = null;
        saved = draft;
        key = original;
        edit(k);
    }
    function edit(k) {
        if (dirty) {
            select(k);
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
                kind: newSet ? "multi" : "workflow",
                nodes: [],
                workflows: []
            },
            layout: {},
            installed: false
        } : {
            kind: "codex",
            proxy: "default"
        };
        saved = draft;
        if (graphs && form)
            form.current = -1;
        if (fields.contentItem)
            fields.contentItem.contentY = 0;
    }
    function change(k, v) {
        if (!draft || draft[k] === v)
            return;
        changeFields({
            [k]: v
        });
    }
    function snapshot() {
        return {key:key, draft:draft};
    }
    function remember() {
        undo = undo.slice(-49).concat([snapshot()]);
        redo = [];
    }
    function changeKey(value) {
        if (key !== value) {
            remember();
            key = value;
        }
    }
    function changeFields(values) {
        remember();
        draft = Object.assign({}, draft, values);
    }
    function undoChange() {
        if (rename) {
            rename = null;
        } else if (undo.length) {
            redo = redo.concat([snapshot()]);
            const previous = undo[undo.length - 1];
            key = previous.key;
            draft = previous.draft;
            undo = undo.slice(0, -1);
        }
    }
    function redoChange() {
        if (!rename && redo.length) {
            undo = undo.concat([snapshot()]);
            const next = redo[redo.length - 1];
            key = next.key;
            draft = next.draft;
            redo = redo.slice(0, -1);
        }
    }
    function restore(record) {
        if (!app.loaded || saving || dirty || entries[record.key])
            return;
        saving = true;
        renamingEntry = false;
        selectAfterSave = record.key;
        app.call("save-" + group, {action:"save", group:group, key:record.key,
            restore:record.id, revision:revision});
    }
    function submission() {
        if (graphs)
            return Object.assign({}, draft, {graph: form.normalizedGraph(), layout: form.portableLayout()});
        if (routes)
            return Object.assign({}, draft, {participants: Draft.participants(draft.participants)});
        return draft;
    }
    function send(remove) {
        if (!app.loaded || saving || !draft || (remove && !original))
            return;
        if (!remove && (!limitsValid || !validKey || (graphs && !form.commitID())))
            return;
        saving = true;
        renamingEntry = !remove && !!original && key !== original;
        selectAfterSave = remove ? "" : key;
        app.call("save-" + group, {
            action: "save",
            group: group,
            key: remove ? original : key,
            original: original,
            new: !original,
            delete: remove,
            value: remove ? saved : submission(),
            revision: revision
        });
    }
    function followRename(source, catalog) {
        if (!draft || (!dirty && !undo.length && !redo.length) || revision !== source.revision)
            return;
        const update = entry => Draft.retarget(entry, source.group, source.original, source.selectAfterSave);
        const baseline = update(saved);
        // Never rebase an unrelated external change or a concurrent edit.
        if (original && JSON.stringify(baseline) !== JSON.stringify(catalog[group][original]))
            return;
        const history = state => ({key: state.key, draft: update(state.draft)});
        undo = undo.map(history);
        redo = redo.map(history);
        saved = baseline;
        savedEntryJSON = original ? JSON.stringify(baseline) : "";
        draft = update(draft);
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
        } else if (!draft || original) {
            editingWorkflow = false;
            edit(keys[0] || "");
        } else {
            revision = app.revision;
            migrationPending = app.migrationPending;
        }
    }
    Connections {
        target: lib.app
        function onLoadedChanged() {
            lib.refresh();
        }
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag === "save-" + lib.group && lib.saving) {
                if (message) {
                    lib.saving = false;
                    lib.refresh();
                    return;
                }
                // Keep the component alive until all listeners have received
                // the new catalog, then replace the document exactly once.
                Qt.callLater(() => {
                    lib.editingWorkflow = false;
                    // A create or rename can move the selected row outside
                    // the current filter. Don't clear another tab's search.
                    const k = lib.entries[lib.selectAfterSave] ? lib.selectAfterSave
                        : (lib.visible ? lib.items[0]?.key : "") || lib.keys[0];
                    if (lib.visible && k && lib.search && !lib.items.some(row => row.key === k))
                        lib.app.clearSearch();
                    lib.reset(k || "");
                    lib.saving = false;
                });
            }
        }
    }
    PanelDialog {
        app: lib.app
        id: discard
        width: 410
        confirmText: app.t("Discard", "Отменить изменения")
        title: app.t("Discard changes?", "Отменить изменения?")
        onAccepted: lib.loadNext()
    }
    PanelDialog {
        app: lib.app
        id: remove
        confirmText: app.t("Delete","Удалить")
        title: app.t("Delete", "Удалить") + " " + lib.original + "?"
        width: 400
        onAccepted: lib.send(true)
        Label {
            width: parent.width
            wrapMode: Text.Wrap
            text: lib.dirty ? app.t("Only the last saved version goes to the archive. Unsaved changes will be lost.",
                "В архив попадёт последняя сохранённая версия. Несохранённые изменения пропадут.")
                : app.t("You can restore this item from the archive.", "Запись можно будет восстановить из архива.")
        }
    }
    PanelDialog {
        app: lib.app
        id: archive
        title: app.t("Deleted items", "Архив удалённых")
        property var records: []
        width: 540
        height: 394
        Connections {
            target: native
            function onReply(tag, data, message) {
                if (tag === "archive-" + lib.group && !message) {
                    archive.records = data;
                    archive.open();
                }
            }
        }
        contentItem: ColumnLayout {
            Label {
                visible: lib.dirty
                color: app.caution
                text: app.t("Save or reset your edits before restoring.", "Перед восстановлением сохраните или сбросьте правки.")
            }
            ListView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: archive.records
                ScrollBar.vertical: ScrollBar {}
                Label {
                    visible: !parent.count
                    anchors.centerIn: parent
                    text: app.t("Archive is empty", "Архив пуст")
                }
                delegate: RowLayout {
                    id: archived
                    required property var modelData
                    readonly property bool conflict: !!lib.entries[modelData.key]
                    height: 74
                    width: ListView.view.width
                    spacing: 10
                    Mark { symbol: lib.routes ? "team" : lib.graphs ? "workflows" : archived.modelData.kind }
                    ColumnLayout {
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideMiddle
                            textFormat: Text.PlainText
                            text: archived.modelData.name || archived.modelData.key
                            font.weight: Font.DemiBold
                        }
                        Label {
                            Layout.fillWidth: true
                            color: app.quiet
                            elide: Text.ElideMiddle
                            text: archived.modelData.key + " · " + Qt.formatDateTime(new Date(archived.modelData.deleted_at), "dd.MM.yyyy hh:mm:ss")
                        }
                        Label {
                            visible: archived.conflict
                            color: app.caution
                            text: app.t("Rename the active item first.", "Сначала измените ID действующей записи.")
                        }
                    }
                    ActionButton {
                        objectName: "restore-" + archived.modelData.key
                        symbol: "undo"
                        text: app.t("Restore", "Восстановить")
                        enabled: !lib.dirty && !archived.conflict
                        onClicked: {
                            archive.close();
                            lib.restore(archived.modelData);
                        }
                    }
                }
            }
        }
    }
    Divider { id: divider; visible: !lib.editingWorkflow }
    Item {
        visible: !lib.editingWorkflow
        width: divider.x
        height: parent.height
        RowLayout {
            x: 14
            width: parent.width - 28
            height: 64
            ActionButton {
                objectName: "createEntry"
                symbol: "plus"
                text: app.t("Create","Создать")
                onClicked: lib.graphs ? createMenu.open() : lib.select("")
                Menu {
                    id: createMenu
                    y: parent.height + 4
                    width: 210
                    padding: 5
                    palette.highlightedText: app.ink
                    background: Glass {}
                    MenuItem {
                        text: app.t("Workflow", "Сценарий")
                        onTriggered: lib.select("")
                        background: Rectangle { radius: 8; color: parent.highlighted ? app.chosen : "transparent" }
                    }
                    MenuItem {
                        objectName: "createSet"
                        text: app.t("Workflow set", "Набор сценариев")
                        onTriggered: lib.select("", true)
                        background: Rectangle { radius: 8; color: parent.highlighted ? app.chosen : "transparent" }
                    }
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: app.t("Deleted items", "Архив удалённых")
                objectName: "archive-" + lib.group
                symbol: "archive"; iconOnly: true
                onClicked: app.call("archive-" + lib.group, {action:"archive", group:lib.group})
            }
        }
        SideList {
            x: 10; y: 64
            width: parent.width - 20
            height: parent.height - y - 10
            app: lib.app
            model: lib.items
            selection: lib.original
            onChosen: key => { if (key !== lib.original) lib.select(key); }
        }
        Label {
            visible: !lib.items.length
            anchors.centerIn: parent
            color: app.quiet
            text: lib.search ? app.t("No matches","Ничего не найдено") : app.t("No entries","Нет записей")
        }
    }
    Item {
        id: detail
        x: lib.editingWorkflow ? 0 : divider.x + 1
        width: parent.width - x
        height: parent.height
        readonly property bool summary: lib.graphs && !lib.editingWorkflow
        RowLayout {
            id: toolbar
            visible: !detail.summary
            x: 16
            width: parent.width - 32
            height: 64
            spacing: 7
            ActionButton {
                visible: lib.editingWorkflow
                text: app.t("Workflows", "Сценарии")
                symbol: "left"
                onClicked: lib.select(lib.original || lib.keys[0] || "", false, true)
            }
            Mark { symbol: lib.current.symbol; tone: app.toneFor(symbol); implicitWidth: 36 }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label {
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                    text: lib.current.title || (lib.routes ? app.t("New route", "Новый маршрут") : lib.graphs
                        ? (lib.newSet ? app.t("New workflow set","Новый набор") : app.t("New workflow","Новый сценарий"))
                        : app.t("New integration", "Новая интеграция"))
                }
                Label {
                    visible: !!lib.key
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    color: app.quiet
                    font.family: "monospace"
                    font.pixelSize: 11
                    text: lib.current.subtitle
                }
            }
            ActionButton {
                text: app.t("Undo", "Отменить правку")
                iconOnly: true; symbol: "undo"
                enabled: !!lib.rename || lib.undo.length > 0
                onClicked: lib.undoChange()
            }
            ActionButton {
                text: app.t("Redo", "Повторить правку")
                iconOnly: true; symbol: "redo"
                enabled: !lib.rename && lib.redo.length > 0
                onClicked: lib.redoChange()
            }
            ActionButton {
                visible: lib.dirty
                iconOnly: true; symbol: "refresh"
                text: app.t("Reset", "Сброс")
                onClicked: lib.reset(lib.original)
            }
            ActionButton {
                objectName: "deleteEntry"
                visible: !lib.graphs && !!lib.original
                destructive: true; symbol: "delete"
                iconOnly: detail.width < 600
                text: app.t("Delete", "Удалить")
                onClicked: remove.open()
            }
            ActionButton {
                prominent: true; symbol: "check"
                objectName: "saveEntry"
                text: app.t("Save", "Сохранить")
                enabled: lib.dirty && lib.validID && lib.validKey && lib.limitsValid && !lib.saving
                    && (!lib.routes || !!lib.draft?.participants?.length)
                    && (!lib.draft?.profile || /^[a-z][a-z0-9-]{0,39}$/.test(lib.draft.profile))
                onClicked: lib.send(false)
            }
        }
        Rectangle { visible: !detail.summary; y: 64; width: parent.width; height: 1; color: app.line }
        WorkflowSummary {
            visible: detail.summary
            anchors.fill: parent
            editor: lib
            onRemove: remove.open()
        }
        ScrollView {
            id: fields
            visible: !lib.graphs && !!lib.draft
            y: 65
            height: parent.height - y - 8
            width: parent.width
            contentWidth: availableWidth
            clip: true
            ColumnLayout {
                x: 18
                width: Math.max(1, fields.availableWidth - 36)
                spacing: 12
                Item { implicitHeight: 6 }
                EntryFields { editor: lib }
                Loader {
                    id: entryLoader
                    Layout.fillWidth: true
                    active: lib.app.loaded && !lib.graphs
                    sourceComponent: lib.routes ? team : connection
                }
                Item { implicitHeight: 8 }
            }
        }
        Loader {
            id: panelLoader
            y: 65
            width: parent.width
            height: parent.height - y
            visible: lib.editingWorkflow
            active: lib.graphs && lib.app.loaded
            sourceComponent: Workflow { app: lib.app; editor: lib }
        }
    }
    Component {
        id: team
        ColumnLayout {
            readonly property bool limitsValid: routeLimits.valid
            spacing: 12
            Participants {
                app: lib.app
                rows: lib.draft?.participants || []
                onEdited: result => lib.change("participants", result)
            }
            Label { text: app.t("Instructions", "Инструкции"); font.weight: Font.DemiBold }
            FormGroup {
                Field {
                    Layout.fillWidth: true
                    text: lib.draft?.public_instructions || ""
                    placeholderText: app.t("Route instructions","Инструкции маршрута")
                    onTextEdited: lib.change("public_instructions", text)
                }
            }
            Label { text: app.t("Limits", "Ограничения"); font.weight: Font.DemiBold }
            Limits { id: routeLimits; app: lib.app; document: lib.draft; onEdited: (key, value) => lib.change(key, value) }
        }
    }
    Component {
        id: connection
        Integration { editor: lib }
    }
}
