import SwiftUI
import UniformTypeIdentifiers
import SlexUi

extension Panel {
    var accessCommandIDs: [String] { accessCommands.map { $0["id"].str } }
    func accessCommandTitle(_ id: String, unavailable: Bool = false) -> String {
        guard !unavailable, let command = accessCommands.first(where: { $0["id"].str == id }) else {
            return "$" + id + " · " + t("Unavailable", "Недоступна")
        }
        let name = command["name"].str
        return name.isEmpty || name == id ? "$" + id : name + " · $" + id
    }
}

struct ProjectAccess: View {
    @Environment(Panel.self) private var p
    @State private var grants: [Doc]?
    @State private var busy = false
    @State private var editing = false
    @State private var choosingFolder = false
    @State private var draft = Draft()
    @State private var preview: Doc?
    @State private var selectedAccounts: [Bool] = []
    @State private var chooseAccounts = false
    private var keys: [String] { p.catalog["targets"].fields.keys.sorted() }

    private struct Draft {
        var editID = ""
        var allProjects = false
        var path = ""
        var team = ""
        var key = ""
        var modelChoice = ""
        var customID = ""
        var accounts: [String: Bool] = [:]
        var fullSnapshot = false
        var diff = false
        var patch = false
        var audience: String { key.isEmpty ? "team" : modelChoice.isEmpty ? "integration" : "model" }
        var modelID: String {
            modelChoice == "*" ? customID.trimmingCharacters(in: .whitespacesAndNewlines) : modelChoice
        }
        var arguments: [String: Doc] {
            ["edit_id": .string(editID), "all_projects": .bool(allProjects), "path": .string(allProjects ? "" : path),
             "command_id": .string(team), "key": .string(key), "audience": .string(audience),
             "models": .array(audience == "model" ? [.string(modelID)] : []),
             "full_snapshot": .bool(fullSnapshot), "diff": .bool(diff), "patch": .bool(patch)]
        }
    }

    var body: some View {
        #if DEBUG && AGENT_ROUTES_DEMO
        Text(p.t("Project access is unavailable in the demo.", "В демоверсии доступ к проектам отключён."))
        #else
        Section {
            Text(p.t("Permissions apply when you invoke the selected team. Other apps may still ask for approval.",
                     "Разрешения действуют при вызове выбранной команды. Другие приложения могут запросить подтверждение."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            if let preview {
                confirmation(preview)
            } else if editing {
                editor
            } else if let grants {
                saved(grants)
            } else if busy {
                ProgressView().controlSize(.small)
            } else {
                Button(p.t("Reload permissions", "Загрузить разрешения"), systemImage: "arrow.clockwise") {
                    send("project_access_list")
                }.buttonStyle(SlexActionStyle())
            }
        }
        .disabled(busy)
        .onAppear { send("project_access_list") }
        #endif
    }

    private func cancel() {
        preview = nil
        chooseAccounts = false
        draft = Draft()
        editing = false
    }

    private func suggestedModels(_ key: String) -> [String] {
        let routes = Array(p.catalog["routes"].fields.values)
        let steps = p.catalog["workflows"].fields.values.flatMap { $0["graph"]["nodes"].list }
        let ids = (routes + steps).flatMap { $0["participants"].list }
            .filter { $0["integration"].str == key }
            .map { $0["model"].str }.filter { !$0.isEmpty && !$0.contains(",") }
        return Set(ids).sorted()
    }

    private func chooseIntegration(_ key: String) {
        guard draft.key != key else { return }
        draft.key = key
        draft.modelChoice = ""
        draft.customID = ""
    }

    private func edit(_ row: Doc) {
        var next = Draft()
        next.editID = row["id"].str
        next.allProjects = row["all_projects"].yes
        next.path = row["path"].str
        if !row["legacy_team"].yes && !row["unavailable"].yes && p.accessCommandIDs.contains(row["team"].str) {
            next.team = row["team"].str
        }
        next.key = row["audience"].str == "team" ? "" : row["key"].str
        if row["audience"].str == "model" || row["audience"].str.isEmpty {
            let id = row["model"].str
            if suggestedModels(next.key).contains(id) {
                next.modelChoice = id
            } else {
                next.modelChoice = "*"
                next.customID = id
            }
        }
        next.fullSnapshot = row["full_snapshot"].yes
        next.diff = row["diff"].yes
        next.patch = row["patch"].yes
        draft = next
        editing = true
    }

    private func audienceNote(_ mode: String) -> String {
        switch mode {
        case "team":
            p.t("All current and future members inherit access, including changes to providers and accounts.",
                "Доступ получат все нынешние и будущие участники, в том числе при смене провайдера или аккаунта.")
        case "integration":
            p.t("All models of the approved provider accounts, including new models.",
                "Все модели подтверждённых аккаунтов провайдеров, включая новые модели.")
        default:
            p.t("Only this model and account.", "Только эта модель и аккаунт.")
        }
    }

    private func send(_ action: String, _ arguments: [String: Doc] = [:]) {
        guard !busy else { return }
        busy = true
        Task {
            defer { busy = false }
            var result: Doc?
            await p.call(action, arguments) { result = $0 }
            if action == "project_access_preview" {
                if let result, !result["token"].str.isEmpty, !result["entries"].list.isEmpty {
                    selectedAccounts = result["account_ids"].list.enumerated().map { i, id in
                        draft.accounts[id.str] ?? result["account_selection"][i].yes
                    }
                    chooseAccounts = selectedAccounts.count > 1 || selectedAccounts.first == false
                    preview = result
                }
            } else {
                grants = result?.list
                if action == "project_access_grant" {
                    chooseAccounts = false
                    preview = nil
                    if result != nil { cancel() }
                }
            }
        }
    }

    @ViewBuilder private func saved(_ rows: [Doc]) -> some View {
        if !rows.isEmpty {
            Text(p.t("The nearest project takes priority over all projects. Within it, model rules take priority over integration rules, then team rules.",
                     "Сначала действует правило ближайшего проекта, затем общее. Внутри проекта приоритет у модели, затем у интеграции и команды."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }
        if keys.isEmpty {
            Text(p.t("Save an integration first.", "Сначала сохраните интеграцию."))
        } else if p.accessCommands.isEmpty {
            Text(p.t("Enable a route or save a valid workflow first.", "Сначала включите маршрут или сохраните рабочий сценарий."))
        } else {
            Button(p.t("Add permission", "Добавить разрешение"), systemImage: "plus") {
                editing = true
            }.buttonStyle(SlexActionStyle())
            if rows.isEmpty {
                Text(p.t("No saved permissions.", "Сохранённых разрешений нет.")).foregroundStyle(SlexInk.secondary)
            }
        }
        ForEach(rows.indices, id: \.self) { i in
            VStack(alignment: .leading, spacing: 8) {
                entry(rows[i])
                HStack {
                    Button(p.t("Edit", "Изменить")) { edit(rows[i]) }.buttonStyle(SlexActionStyle())
                    Button(p.t("Revoke", "Отозвать")) {
                        send("project_access_revoke", ["grant_id": rows[i]["id"]])
                    }.buttonStyle(SlexActionStyle(.destructive))
                }
            }
        }
    }

    private var folderSelection: some View {
        HStack {
            TextField(p.t("Project", "Проект"), text: $draft.path,
                      prompt: Text(p.t("Absolute path", "Абсолютный путь")))
            Button(p.t("Choose folder…", "Выбрать папку…"), systemImage: "folder") {
                choosingFolder = true
            }.buttonStyle(SlexActionStyle()).fixedSize()
        }
        .fileImporter(isPresented: $choosingFolder, allowedContentTypes: [.folder]) { result in
            switch result {
            case .success(let folder):
                draft.path = folder.path(percentEncoded: false)
            case .failure(let error):
                p.error = error.localizedDescription
            }
        }
        .fileDialogDefaultDirectory(draft.path.hasPrefix("/") ? URL(filePath: draft.path, directoryHint: .isDirectory) : nil)
    }

    @ViewBuilder private var editor: some View {
        Toggle(p.t("All projects", "Все проекты"), isOn: $draft.allProjects)
        if !draft.allProjects { folderSelection }
        Text(draft.allProjects
             ? p.t("Each run is limited to its current Git repository.", "При каждом запуске доступ ограничен текущим Git-репозиторием.")
             : p.t("Applies to this folder and its subfolders.", "Действует для этой папки и её подпапок."))
            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        Picker(p.t("Command", "Команда"), selection: $draft.team) {
            Text(p.t("Choose…", "Выберите…")).tag("")
            if !draft.team.isEmpty && !p.accessCommandIDs.contains(draft.team) {
                Text(verbatim: p.accessCommandTitle(draft.team)).tag(draft.team).disabled(true)
            }
            ForEach(p.accessCommandIDs, id: \.self) { id in
                Text(verbatim: p.accessCommandTitle(id)).tag(id)
            }
        }
        if !draft.editID.isEmpty, grants?.contains(where: { $0["id"].str == draft.editID && $0["legacy_team"].yes }) == true {
            Text(p.t("Saving replaces the old group rule with a rule for the selected command only.",
                     "После сохранения правило прежней группы будет действовать только для выбранной команды."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }
        Picker(p.t("Recipient", "Получатель"), selection: Binding(get: { draft.key }, set: { chooseIntegration($0) })) {
            Text(p.t("Whole team", "Вся команда")).tag("")
            if !draft.key.isEmpty && !keys.contains(draft.key) {
                Text(verbatim: draft.key).tag(draft.key).disabled(true)
            }
            ForEach(keys, id: \.self) { key in
                let name = p.catalog["targets"][key]["name"].str
                Text(verbatim: name.isEmpty || name == key ? key : name + " · " + key).tag(key)
            }
        }
        if !draft.key.isEmpty {
            Picker(p.t("Models", "Модели"), selection: $draft.modelChoice) {
                Text(p.t("All models", "Все модели")).tag("")
                ForEach(suggestedModels(draft.key), id: \.self) { id in
                    Text(verbatim: id).tag(id)
                }
                Text(p.t("Other ID…", "Другой ID…")).tag("*")
            }
            if draft.modelChoice == "*" {
                TextField(p.t("Model ID", "ID модели"), text: $draft.customID)
            }
        }
        Text(audienceNote(draft.audience) + " " +
             p.t("Selected files and folders are readable by default.", "По умолчанию можно читать выбранные файлы и папки."))
            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        Toggle(p.t("Share full filtered project", "Передавать весь проект с учётом фильтров"), isOn: $draft.fullSnapshot)
        Toggle(p.t("Share Git diff", "Передавать Git diff"), isOn: $draft.diff)
        Toggle(p.t("Allow proposed changes without writing files", "Разрешить предлагать правки без записи в файлы"),
               isOn: $draft.patch)
        HStack {
            Button(p.t("Cancel", "Отмена")) { cancel() }.buttonStyle(SlexActionStyle())
            Spacer()
            Button(p.t("Review access", "Проверить доступ"), systemImage: "checkmark.shield") {
                send("project_access_preview", draft.arguments)
            }.buttonStyle(SlexActionStyle())
                .disabled((!draft.allProjects && !draft.path.hasPrefix("/")) || !p.accessCommandIDs.contains(draft.team) ||
                          (!draft.key.isEmpty && !keys.contains(draft.key)) ||
                          (draft.audience == "model" && draft.modelID.isEmpty))
        }
    }

    @ViewBuilder private func confirmation(_ result: Doc) -> some View {
        Text(p.t("Check who can receive project data before saving.",
                 "Перед сохранением проверьте, кому можно передавать данные проекта."))
        ForEach(result["entries"].list.indices, id: \.self) { i in entry(result["entries"][i]) }
        HStack {
            Button(p.t("Back", "Назад")) {
                for (id, selected) in zip(result["account_ids"].list, selectedAccounts) {
                    draft.accounts[id.str] = selected
                }
                chooseAccounts = false
                preview = nil
            }.buttonStyle(SlexActionStyle())
            Spacer()
            Button(draft.editID.isEmpty ? p.t("Save permission", "Сохранить разрешение")
                                        : p.t("Save changes", "Сохранить изменения"), systemImage: "checkmark") {
                var args = draft.arguments
                args["token"] = result["token"]
                args["account_selection"] = .array(selectedAccounts.map(Doc.bool))
                send("project_access_grant", args)
            }.buttonStyle(SlexActionStyle(.prominent))
                .disabled(chooseAccounts && !selectedAccounts.contains(true))
        }
    }

    private func account(_ row: Doc) -> String {
        let account = row["account"].str
        let models = row["models"].list.map(\.str).joined(separator: ", ")
        let labeled = !row["recipient_label"].str.isEmpty
        let parts = [row["name"].str, labeled ? "" : row["key"].str, row["client"].str, row["profile"].str,
                     row["source"].str, labeled ? "" : row["provider"].str,
                     account.isEmpty ? "" : p.t("Account ", "Аккаунт ") + account, models]
        return parts.filter { !$0.isEmpty }.joined(separator: " · ")
    }

    private func entry(_ row: Doc) -> some View {
        var scope = [p.t("Selected files and folders", "Выбранные файлы и папки")]
        if row["full_snapshot"].yes { scope.append(p.t("full filtered project", "весь проект с учётом фильтров")) }
        if row["diff"].yes { scope.append("Git diff") }
        if row["patch"].yes { scope.append(p.t("propose changes", "предложения правок")) }
        let mode = row["audience"].str
        let model = mode == "integration" ? p.t("All models", "Все модели") : row["model"].str
        let label = row["recipient_label"].str
        let recipient = mode == "team" ? p.t("Whole team", "Вся команда")
            : label.isEmpty ? row["key"].str + " · " + model : label
        let members = row["members"].list
        let accounts = (members.isEmpty ? [row] : members).map { account($0) }.joined(separator: "\n")
        let title = row["legacy_team"].yes
            ? p.t("Legacy group", "Прежняя группа") + " · " + row["team"].str
            : p.accessCommandTitle(row["team"].str, unavailable: row["unavailable"].yes)
        return VStack(alignment: .leading, spacing: 3) {
            Text(verbatim: title + " · " + recipient).font(SlexType.rowTitle)
            Text(verbatim: row["all_projects"].yes
                 ? p.t("All projects · current Git repository only", "Все проекты · только текущий Git-репозиторий")
                 : row["path"].str)
            if preview != nil { Text(audienceNote(mode)) }
            if chooseAccounts {
                ForEach(members.indices, id: \.self) { i in
                    Toggle(isOn: $selectedAccounts[i]) { Text(verbatim: account(members[i])) }
                }
            } else if !accounts.isEmpty {
                Text(verbatim: accounts)
            }
            Text(verbatim: scope.joined(separator: " · ")).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }.lineLimit(nil).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
    }
}
