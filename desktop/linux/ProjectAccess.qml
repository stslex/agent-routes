pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: access
    objectName: "projectAccess"
    required property var app
    Layout.fillWidth: true
    spacing: 12

    property var grants: null
    property string pending: ""
    readonly property bool writing: pending === "project_access_grant" || pending === "project_access_revoke"
    property bool editing: false
    property string team: ""
    property string integration: ""
    readonly property var keys: Object.keys(app.cfg.targets).sort()
    readonly property var models: modelIds.text.split(",").map(s => s.trim()).filter(Boolean)
    property var draft: null
    property var preview: null
    readonly property bool ready: visible && app.loaded
    onReadyChanged: {
        if (ready && !pending)
            send("project_access_list");
        else if (!ready && editing)
            cancel();
    }

    function send(action, args) {
        if (pending) return;
        pending = action;
        app.call(action, args);
    }
    function chooseIntegration(key) {
        if (integration === key) return;
        integration = key;
        const ids = new Set();
        function collect(row) {
            for (const person of row.participants || []) {
                if (person.integration === key && person.model && !person.model.includes(","))
                    ids.add(person.model);
            }
        }
        Object.values(app.cfg.routes).forEach(collect);
        for (const flow of Object.values(app.cfg.workflows))
            (flow.graph?.nodes || []).forEach(collect);
        modelIds.text = [...ids].sort().join(", ");
    }
    function cancel() {
        preview = draft = null;
        editing = false;
        project.clear();
        modelIds.clear();
        team = integration = "";
        snapshot.checked = diff.checked = patch.checked = false;
    }
    function scope(row) {
        const parts = [app.t("Selected files and folders", "Выбранные файлы и папки")];
        if (row.full_snapshot) parts.push(app.t("full filtered project", "весь проект с учётом фильтров"));
        if (row.diff) parts.push("Git diff");
        if (row.patch) parts.push(app.t("propose changes", "предложения правок"));
        return parts.join(" · ");
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (!access.pending || tag !== access.pending) return;
            access.pending = "";
            if (message) {
                access.preview = null;
                if (tag !== "project_access_preview") access.grants = null;
                return;
            }
            if (tag === "project_access_preview") {
                if (access.editing && data?.token && data?.entries?.length)
                    access.preview = data;
            } else {
                access.grants = data;
                if (tag === "project_access_grant") access.cancel();
            }
        }
    }

    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: access.app.quiet
        text: access.app.t("Permissions apply to future runs from this folder and its subfolders with the same account. Other apps may still ask for approval.",
                           "Разрешения действуют для запусков из этой папки и её подпапок с тем же аккаунтом. Другие приложения могут запросить подтверждение.")
    }
    ActionButton {
        objectName: "addAccess"
        visible: !access.editing && access.grants !== null
        enabled: !access.pending && access.keys.length > 0
        text: access.app.t("Add permission", "Добавить разрешение")
        symbol: "plus"
        onClicked: access.editing = true
    }
    FormGroup {
        visible: access.editing && !access.preview
        enabled: !access.pending
        Field {
            id: project
            objectName: "accessPath"
            Layout.fillWidth: true
            placeholderText: access.app.t("Absolute path to the project", "Абсолютный путь к проекту")
            Accessible.name: placeholderText
        }
        RowLayout {
            Label { text: access.app.t("Team", "Команда"); Layout.fillWidth: true }
            Choice {
                model: [access.app.t("Choose…", "Выберите…"), "work", "personal"]
                selectedIndex: ["", "work", "personal"].indexOf(access.team)
                onActivated: access.team = ["", "work", "personal"][currentIndex]
            }
        }
        RowLayout {
            Label { text: access.app.t("Integration", "Интеграция") }
            Choice {
                Layout.fillWidth: true
                model: [access.app.t("Choose…", "Выберите…")].concat(access.keys)
                selectedIndex: access.keys.indexOf(access.integration) + 1
                onActivated: access.chooseIntegration(access.keys[currentIndex - 1] || "")
            }
        }
        Label { text: access.app.t("Model IDs", "ID моделей") + " · " + access.models.length }
        Field {
            id: modelIds
            Layout.fillWidth: true
            placeholderText: access.app.t("Exact model IDs, separated by commas", "Точные ID моделей через запятую")
            Accessible.name: placeholderText
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: access.app.t("By default, the recipient can only read selected files and folders.",
                               "По умолчанию получателю доступно только чтение выбранных файлов и папок.")
            color: access.app.quiet
        }
        Toggle { id: snapshot; text: access.app.t("Share full filtered project", "Передавать весь проект с учётом фильтров") }
        Toggle { id: diff; text: access.app.t("Share Git diff", "Передавать Git diff") }
        Toggle { id: patch; text: access.app.t("Allow proposed changes without writing files", "Разрешить предлагать правки без записи в файлы") }
        RowLayout {
            ActionButton {
                text: access.app.t("Cancel", "Отмена")
                onClicked: access.cancel()
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "previewAccess"
                text: access.app.t("Review access", "Проверить доступ")
                symbol: "review"
                enabled: project.text.startsWith("/") && !!access.team &&
                         access.keys.includes(access.integration) && access.models.length > 0
                onClicked: {
                    access.draft = {path: project.text, team: access.team, key: access.integration,
                                    models: access.models, full_snapshot: snapshot.checked,
                                    diff: diff.checked, patch: patch.checked};
                    access.send("project_access_preview", access.draft);
                }
            }
        }
    }
    Label {
        visible: !!access.preview
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: access.app.t("Check who can receive project data. Saving replaces any matching permissions.",
                           "Проверьте, кому можно передавать данные проекта. При сохранении совпадающие разрешения обновятся.")
    }
    Repeater {
        model: access.preview?.entries || (access.editing ? [] : access.grants || [])
        delegate: FormGroup {
            required property var modelData
            id: entry
            RowLayout {
                Label {
                    Layout.fillWidth: true
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.weight: Font.DemiBold
                    text: [entry.modelData.team, entry.modelData.key, entry.modelData.model].join(" · ")
                }
                ActionButton {
                    objectName: "revokeAccess"
                    visible: !access.preview && !!entry.modelData.id
                    enabled: !access.pending
                    compact: true
                    destructive: true
                    text: access.app.t("Revoke", "Отозвать")
                    onClicked: access.send("project_access_revoke", {grant_id: entry.modelData.id})
                }
            }
            Label {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: entry.modelData.path + "\n" +
                      [entry.modelData.client, entry.modelData.provider, entry.modelData.profile,
                       access.app.t("Account ", "Аккаунт ") + entry.modelData.account].filter(Boolean).join(" · ")
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: access.app.quiet
                text: access.scope(entry.modelData)
            }
        }
    }
    RowLayout {
        visible: !!access.preview
        enabled: !access.pending
        ActionButton {
            objectName: "editAccess"
            text: access.app.t("Back", "Назад")
            onClicked: access.preview = null
        }
        Item { Layout.fillWidth: true }
        ActionButton {
            objectName: "saveAccess"
            text: access.app.t("Save permission", "Сохранить разрешение")
            symbol: "check"
            prominent: true
            onClicked: access.send("project_access_grant", Object.assign({}, access.draft, {token: access.preview.token}))
        }
    }
    Label {
        visible: !access.editing && access.grants !== null && (!access.keys.length || !access.grants.length)
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: access.app.quiet
        text: !access.keys.length
              ? access.app.t("Save an integration first.", "Сначала сохраните интеграцию.")
              : access.app.t("No saved permissions.", "Сохранённых разрешений нет.")
    }
    ActionButton {
        visible: !access.pending && access.grants === null && !access.editing
        text: access.app.t("Reload permissions", "Загрузить разрешения")
        symbol: "refresh"
        onClicked: access.send("project_access_list")
    }
}
