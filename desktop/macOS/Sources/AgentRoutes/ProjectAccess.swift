import SwiftUI
import SlexUi

struct ProjectAccess: View {
    @Environment(Panel.self) private var p
    @State private var grants: [Doc]?
    @State private var busy = false
    @State private var editing = false
    @State private var draft = Draft()
    @State private var preview: Doc?
    private var keys: [String] { p.catalog["targets"].fields.keys.sorted() }

    private struct Draft {
        var path = ""
        var team = ""
        var key = ""
        var models = ""
        var fullSnapshot = false
        var diff = false
        var patch = false
        var modelIDs: [String] {
            models.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
        }
        var arguments: [String: Doc] {
            ["path": .string(path), "team": .string(team), "key": .string(key),
             "models": .array(modelIDs.map(Doc.string)), "full_snapshot": .bool(fullSnapshot),
             "diff": .bool(diff), "patch": .bool(patch)]
        }
    }

    var body: some View {
        #if DEBUG && AGENT_ROUTES_DEMO
        Text(p.t("Project access is unavailable in the demo.", "В демоверсии доступ к проектам отключён."))
        #else
        Section {
            Text(p.t("Permissions apply to future runs from this folder and its subfolders with the same account. Other apps may still ask for approval.",
                     "Разрешения действуют для запусков из этой папки и её подпапок с тем же аккаунтом. Другие приложения могут запросить подтверждение."))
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
        draft = Draft()
        editing = false
    }

    private func chooseIntegration(_ key: String) {
        guard draft.key != key else { return }
        draft.key = key
        let routes = Array(p.catalog["routes"].fields.values)
        let steps = p.catalog["workflows"].fields.values.flatMap { $0["graph"]["nodes"].list }
        let ids = (routes + steps).flatMap { $0["participants"].list }
            .filter { $0["integration"].str == key }
            .map { $0["model"].str }.filter { !$0.isEmpty && !$0.contains(",") }
        draft.models = Set(ids).sorted().joined(separator: ", ")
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
                    preview = result
                }
            } else {
                grants = result?.list
                if action == "project_access_grant" {
                    preview = nil
                    if result != nil { cancel() }
                }
            }
        }
    }

    @ViewBuilder private func saved(_ rows: [Doc]) -> some View {
        if keys.isEmpty {
            Text(p.t("Save an integration first.", "Сначала сохраните интеграцию."))
        } else {
            Button(p.t("Add permission", "Добавить разрешение"), systemImage: "plus") {
                editing = true
            }.buttonStyle(SlexActionStyle())
            if rows.isEmpty {
                Text(p.t("No saved permissions.", "Сохранённых разрешений нет.")).foregroundStyle(SlexInk.secondary)
            }
        }
        ForEach(rows.indices, id: \.self) { i in
            HStack {
                entry(rows[i])
                Spacer(minLength: 4)
                Button(p.t("Revoke", "Отозвать")) {
                    send("project_access_revoke", ["grant_id": rows[i]["id"]])
                }.buttonStyle(SlexActionStyle(.destructive)).fixedSize()
            }
        }
    }

    @ViewBuilder private var editor: some View {
        TextField(p.t("Project", "Проект"), text: $draft.path,
                  prompt: Text(p.t("Absolute path", "Абсолютный путь")))
        Picker(p.t("Team", "Команда"), selection: $draft.team) {
            Text(p.t("Choose…", "Выберите…")).tag("")
            Text("work").tag("work")
            Text("personal").tag("personal")
        }
        Picker(p.t("Integration", "Интеграция"), selection: Binding(get: { draft.key }, set: { chooseIntegration($0) })) {
            Text(p.t("Choose…", "Выберите…")).tag("")
            ForEach(keys, id: \.self) { key in Text(verbatim: key).tag(key) }
        }
        TextField(p.t("Model IDs", "ID моделей") + " · \(draft.modelIDs.count)", text: $draft.models,
                  prompt: Text(p.t("Exact IDs, separated by commas", "Точные ID через запятую")))
        Text(p.t("By default, the recipient can only read selected files and folders.",
                 "По умолчанию получателю доступно только чтение выбранных файлов и папок."))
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
                .disabled(!draft.path.hasPrefix("/") || draft.team.isEmpty || !keys.contains(draft.key) || draft.modelIDs.isEmpty)
        }
    }

    @ViewBuilder private func confirmation(_ result: Doc) -> some View {
        Text(p.t("Check who can receive project data. Saving replaces any matching permissions.",
                 "Проверьте, кому можно передавать данные проекта. При сохранении совпадающие разрешения обновятся."))
        ForEach(result["entries"].list.indices, id: \.self) { i in entry(result["entries"][i]) }
        HStack {
            Button(p.t("Back", "Назад")) { preview = nil }.buttonStyle(SlexActionStyle())
            Spacer()
            Button(p.t("Save permission", "Сохранить разрешение"), systemImage: "checkmark") {
                var args = draft.arguments
                args["token"] = result["token"]
                send("project_access_grant", args)
            }.buttonStyle(SlexActionStyle(.prominent))
        }
    }

    private func entry(_ row: Doc) -> some View {
        var scope = [p.t("Selected files and folders", "Выбранные файлы и папки")]
        if row["full_snapshot"].yes { scope.append(p.t("full filtered project", "весь проект с учётом фильтров")) }
        if row["diff"].yes { scope.append("Git diff") }
        if row["patch"].yes { scope.append(p.t("propose changes", "предложения правок")) }
        let recipient = [row["client"].str, row["provider"].str, row["profile"].str, p.t("Account ", "Аккаунт ") + row["account"].str]
            .filter { !$0.isEmpty }
        return VStack(alignment: .leading, spacing: 3) {
            Text(verbatim: [row["team"].str, row["key"].str, row["model"].str].joined(separator: " · ")).font(SlexType.rowTitle)
            Text(verbatim: row["path"].str)
            Text(verbatim: recipient.joined(separator: " · "))
            Text(verbatim: scope.joined(separator: " · ")).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }.lineLimit(nil).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
    }
}
