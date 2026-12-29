pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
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
    property string editId: ""
    property string team: ""
    readonly property var commands: app.commands.filter(cmd => cmd.ready !== false)
    readonly property var commandIds: commands.map(cmd => cmd.id)
    function commandTitle(id, unavailable = false) {
        const cmd = commands.find(cmd => cmd.id === id);
        if (!cmd || unavailable)
            return "$" + id + " · " + app.t("Unavailable", "Недоступна");
        return cmd.name && cmd.name !== id ? cmd.name + " · $" + id : "$" + id;
    }
    property string integration: ""
    property string modelChoice: ""
    readonly property var keys: Object.keys(app.cfg.targets).sort()
    readonly property var recipients: [app.t("Whole team", "Вся команда")].concat(keys.map(key => {
        const name = app.cfg.targets[key].name;
        return name && name !== key ? name + " · " + key : key;
    }))
    readonly property var modelOptions: suggestedModels(integration)
    readonly property string modelId: modelChoice === "*" ? customId.text.trim() : modelChoice
    readonly property string audience: !integration ? "team" : !modelChoice ? "integration" : "model"
    property var draft: null
    property var preview: null
    property var selectedAccounts: []
    property var accountDraft: ({})
    property bool chooseAccounts: false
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
    function suggestedModels(key) {
        if (!key) return [];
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
        return [...ids].sort();
    }
    function chooseIntegration(key) {
        if (integration === key) return;
        integration = key;
        modelChoice = "";
        customId.clear();
    }
    function edit(row) {
        editId = row.id;
        team = !row.legacy_team && !row.unavailable && commandIds.includes(row.team) ? row.team : "";
        allProjects.checked = !!row.all_projects;
        project.text = row.path || "";
        integration = row.audience === "team" ? "" : row.key;
        const id = (row.audience || "model") === "model" ? row.model : "";
        modelChoice = id && !modelOptions.includes(id) ? "*" : id;
        customId.text = modelChoice === "*" ? id : "";
        snapshot.checked = row.full_snapshot;
        diff.checked = row.diff;
        patch.checked = row.patch;
        editing = true;
    }
    function cancel() {
        folderPortal.cancel();
        folderPicker.close();
        preview = draft = null;
        accountDraft = {};
        chooseAccounts = false;
        editing = false;
        project.clear();
        customId.clear();
        editId = team = integration = modelChoice = "";
        allProjects.checked = snapshot.checked = diff.checked = patch.checked = false;
    }
    function audienceNote(mode) {
        if (mode === "team")
            return app.t("All current and future members inherit access, including changes to providers and accounts.",
                         "Доступ получат все нынешние и будущие участники, в том числе при смене провайдера или аккаунта.");
        if (mode === "integration")
            return app.t("All models of the approved provider accounts, including new models.",
                         "Все модели подтверждённых аккаунтов провайдеров, включая новые модели.");
        return app.t("Only this model and account.", "Только эта модель и аккаунт.");
    }
    function recipient(row) {
        const parts = [row.legacy_team ? app.t("Legacy group", "Прежняя группа") + " · " + row.team
                                       : commandTitle(row.team, row.unavailable)];
        if (row.audience === "team") parts.push(app.t("Whole team", "Вся команда"));
        else if (row.audience === "model" && row.recipient_label) parts.push(row.recipient_label);
        else parts.push(row.key, row.audience === "integration" ? app.t("All models", "Все модели") : row.model);
        return parts.join(" · ");
    }
    function account(row) {
        return [row.name, row.recipient_label ? "" : row.key, row.client, row.profile, row.source,
                row.recipient_label ? "" : row.provider,
                row.account ? app.t("Account ", "Аккаунт ") + row.account : "",
                (row.models || []).join(", ")].filter(Boolean).join(" · ");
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
                if (access.editing && data?.token && data?.entries?.length) {
                    const ids = data.account_ids || [];
                    access.selectedAccounts = ids.map((id, i) => access.accountDraft[id] ?? data.account_selection[i]);
                    access.chooseAccounts = ids.length > 1 || access.selectedAccounts[0] === false;
                    access.preview = data;
                }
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
        text: access.app.t("Permissions apply when you invoke the selected team. Other apps may still ask for approval.",
                           "Разрешения действуют при вызове выбранной команды. Другие приложения могут запросить подтверждение.")
    }
    Label {
        visible: !access.editing && !!access.grants?.length
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: access.app.quiet
        text: access.app.t("The nearest project takes priority over all projects. Within it, model rules take priority over integration rules, then team rules.",
                           "Сначала действует правило ближайшего проекта, затем общее. Внутри проекта приоритет у модели, затем у интеграции и команды.")
    }
    ActionButton {
        objectName: "addAccess"
        visible: !access.editing && access.grants !== null
        enabled: !access.pending && access.keys.length > 0 && access.commands.length > 0
        text: access.app.t("Add permission", "Добавить разрешение")
        symbol: "plus"
        onClicked: access.editing = true
    }
    FolderDialog {
        id: folderPicker
        objectName: "projectFolderPicker"
        property bool fallback: false
        options: fallback ? FolderDialog.DontUseNativeDialog : 0
        title: access.app.t("Choose project folder", "Выберите папку проекта")
        acceptLabel: access.app.t("Choose", "Выбрать")
        rejectLabel: access.app.t("Cancel", "Отмена")
        function apply(url) {
            const path = native.localFolder(url);
            if (path && access.editing && !allProjects.checked && !access.preview && !access.pending)
                project.text = path;
        }
        onAccepted: apply(selectedFolder)
    }
    Connections {
        target: folderPortal
        function onFinished(fallback, folder) {
            if (fallback && access.editing && access.ready) {
                folderPicker.fallback = true;
                folderPicker.open();
            } else {
                folderPicker.apply(folder);
            }
        }
    }
    FormGroup {
        visible: access.editing && !access.preview
        enabled: !access.pending && !folderPortal.active
        Toggle {
            id: allProjects
            objectName: "allProjects"
            text: access.app.t("All projects", "Все проекты")
        }
        RowLayout {
            visible: !allProjects.checked
            Field {
                id: project
                objectName: "accessPath"
                Layout.fillWidth: true
                placeholderText: access.app.t("Absolute path to the project", "Абсолютный путь к проекту")
                Accessible.name: placeholderText
            }
            ActionButton {
                objectName: "chooseProjectFolder"
                text: access.app.t("Choose folder…", "Выбрать папку…")
                symbol: "folder"
                compact: true
                onClicked: {
                    folderPicker.currentFolder = native.folderUrl(project.text);
                    folderPicker.fallback = false;
                    if (!folderPortal.open(access.app, folderPicker.currentFolder, folderPicker.title, folderPicker.acceptLabel))
                        folderPicker.open();
                }
            }
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: access.app.quiet
            text: allProjects.checked
                  ? access.app.t("Each run is limited to its current Git repository.",
                                 "При каждом запуске доступ ограничен текущим Git-репозиторием.")
                  : access.app.t("Applies to this folder and its subfolders.",
                                 "Действует для этой папки и её подпапок.")
        }
        RowLayout {
            Label { text: access.app.t("Command", "Команда") }
            Choice {
                objectName: "accessCommand"
                Layout.fillWidth: true
                model: [access.app.t("Choose…", "Выберите…")].concat(access.commandIds.map(id => access.commandTitle(id)))
                selectedIndex: access.commandIds.indexOf(access.team) + 1
                onActivated: index => access.team = access.commandIds[index - 1] || ""
            }
        }
        Label {
            visible: !!access.editId && !!access.grants?.some(row => row.id === access.editId && row.legacy_team)
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: access.app.quiet
            text: access.app.t("Saving replaces the old group rule with a rule for the selected command only.",
                               "После сохранения правило прежней группы будет действовать только для выбранной команды.")
        }
        RowLayout {
            Label { text: access.app.t("Recipient", "Получатель") }
            Choice {
                Layout.fillWidth: true
                model: access.recipients
                selectedIndex: !access.integration ? 0 : access.keys.includes(access.integration)
                                ? access.keys.indexOf(access.integration) + 1 : -1
                onActivated: access.chooseIntegration(currentIndex ? access.keys[currentIndex - 1] : "")
            }
        }
        RowLayout {
            visible: !!access.integration
            Label { text: access.app.t("Models", "Модели") }
            Choice {
                Layout.fillWidth: true
                model: [access.app.t("All models", "Все модели")].concat(access.modelOptions, access.app.t("Other ID…", "Другой ID…"))
                selectedIndex: !access.modelChoice ? 0 : access.modelChoice === "*" ? access.modelOptions.length + 1
                                : access.modelOptions.indexOf(access.modelChoice) + 1
                onActivated: access.modelChoice = currentIndex ? access.modelOptions[currentIndex - 1] || "*" : ""
            }
        }
        Field {
            id: customId
            visible: !!access.integration && access.modelChoice === "*"
            Layout.fillWidth: true
            placeholderText: access.app.t("Model ID", "ID модели")
            Accessible.name: placeholderText
        }
        Label {
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: access.audienceNote(access.audience) + " " +
                  access.app.t("Selected files and folders are readable by default.",
                               "По умолчанию можно читать выбранные файлы и папки.")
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
                enabled: (allProjects.checked || project.text.startsWith("/")) && access.commandIds.includes(access.team) &&
                         (!access.integration || access.keys.includes(access.integration)) &&
                         (access.audience !== "model" || !!access.modelId)
                onClicked: {
                    access.draft = {path: allProjects.checked ? "" : project.text, all_projects: allProjects.checked,
                                    command_id: access.team, key: access.integration, audience: access.audience,
                                    edit_id: access.editId, models: access.audience === "model" ? [access.modelId] : [],
                                    full_snapshot: snapshot.checked,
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
        text: access.app.t("Check who can receive project data before saving.",
                           "Перед сохранением проверьте, кому можно передавать данные проекта.")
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
                    text: access.recipient(entry.modelData)
                }
                ActionButton {
                    objectName: "changeAccess"
                    visible: !access.preview && !!entry.modelData.id
                    enabled: !access.pending
                    compact: true
                    text: access.app.t("Edit", "Изменить")
                    onClicked: access.edit(entry.modelData)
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
                text: entry.modelData.all_projects
                      ? access.app.t("All projects · current Git repository only", "Все проекты · только текущий Git-репозиторий")
                      : entry.modelData.path
            }
            Label {
                visible: !!access.preview
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: access.audienceNote(entry.modelData.audience)
            }
            Label {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                visible: !!text && !access.chooseAccounts
                text: (entry.modelData.members?.length ? entry.modelData.members : [entry.modelData])
                      .map(member => access.account(member)).join("\n")
            }
            Repeater {
                model: access.chooseAccounts ? entry.modelData.members : []
                delegate: Toggle {
                    required property int index
                    required property var modelData
                    objectName: "accessAccount" + index
                    text: access.account(modelData)
                    checked: access.selectedAccounts[index] === true
                    onToggled: {
                        const next = access.selectedAccounts.slice();
                        next[index] = checked;
                        access.selectedAccounts = next;
                    }
                }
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
            onClicked: {
                (access.preview.account_ids || []).forEach((id, i) => access.accountDraft[id] = access.selectedAccounts[i]);
                access.chooseAccounts = false;
                access.preview = null;
            }
        }
        Item { Layout.fillWidth: true }
        ActionButton {
            objectName: "saveAccess"
            enabled: !access.chooseAccounts || access.selectedAccounts.includes(true)
            text: access.editId ? access.app.t("Save changes", "Сохранить изменения")
                                : access.app.t("Save permission", "Сохранить разрешение")
            symbol: "check"
            prominent: true
            onClicked: access.send("project_access_grant", Object.assign({}, access.draft,
                                   {token: access.preview.token, account_selection: access.selectedAccounts}))
        }
    }
    Label {
        visible: !access.editing && access.grants !== null && (!access.keys.length || !access.commands.length || !access.grants.length)
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: access.app.quiet
        text: !access.keys.length
              ? access.app.t("Save an integration first.", "Сначала сохраните интеграцию.")
              : !access.commands.length
              ? access.app.t("Enable a route or save a valid workflow first.", "Сначала включите маршрут или сохраните рабочий сценарий.")
              : access.app.t("No saved permissions.", "Сохранённых разрешений нет.")
    }
    ActionButton {
        visible: !access.pending && access.grants === null && !access.editing
        text: access.app.t("Reload permissions", "Загрузить разрешения")
        symbol: "refresh"
        onClicked: access.send("project_access_list")
    }
}
