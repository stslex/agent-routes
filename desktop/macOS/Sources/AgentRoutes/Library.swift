import SwiftUI
import RyokuDesign

extension Binding where Value == Doc {
    subscript(_ field: String) -> Binding<Doc> {
        Binding(get: { wrappedValue[field] }, set: { wrappedValue[field] = $0 })
    }
    subscript(_ position: Int) -> Binding<Doc> {
        Binding(get: { wrappedValue[position] }, set: { wrappedValue[position] = $0 })
    }
    var text: Binding<String> {
        Binding<String>(get: { wrappedValue.str }, set: { wrappedValue = .string($0) })
    }
    var optional: Binding<String> {
        Binding<String>(get: { wrappedValue.str }, set: { wrappedValue = $0.isEmpty ? .null : .string($0) })
    }
    var toggle: Binding<Bool> { Binding<Bool>(get: { wrappedValue.yes }, set: { wrappedValue = .bool($0) }) }
    var count: Binding<Int> {
        Binding<Int>(get: { wrappedValue.int }, set: { wrappedValue = $0 == 0 ? .null : .number($0) })
    }
    func includes(_ value: String) -> Binding<Bool> {
        Binding<Bool>(get: { wrappedValue.list.contains(.string(value)) }, set: { enabled in
            var values = wrappedValue.list.filter { $0 != .string(value) }
            if enabled { values.append(.string(value)) }
            wrappedValue = .array(values)
        })
    }
}

// The panel owns editor sessions. Closing a window or reconnecting the pipe
// must not discard a draft or make an old revision valid after rollback.
@MainActor final class EditorSession: ObservableObject {
    let group: String
    @Published var key = ""
    @Published var original = ""
    @Published var draft = Doc.null
    @Published var saved = Doc.null
    @Published var revision = Doc.null
    @Published var undo: [Doc] = []
    @Published var redo: [Doc] = []
    @Published var busy = false
    @Published var rename: (source: String, text: String)?
    private var pending = false
    init(_ group: String) { self.group = group }
    var dirty: Bool { rename != nil || draft != saved || key != original }

    func allowedWorkflows(in entries: Doc) -> [String] {
        entries.fields.keys.filter { id in
            id != original && id != key && entries[id]["graph"]["kind"].str == "workflow"
        }.sorted()
    }

    func unavailableWorkflows(in entries: Doc) -> [String] {
        let selected = Set(draft["graph"]["workflows"].list.map(\.str))
        return selected.subtracting(allowedWorkflows(in: entries)).sorted()
    }

    func edit(_ value: Doc) {
        guard value != draft else { return }
        if undo.count >= 50 { undo.removeFirst() }
        undo.append(draft)
        redo = []
        draft = value
    }

    func stageID(_ text: String, for source: String) {
        guard !busy, rename == nil || rename?.source == source else { return }
        rename = text == source ? nil : (source, text)
    }

    var validID: Bool {
        guard let rename else { return true }
        let nodes = draft["graph"]["nodes"].list
        return Doc.validStepID(rename.text) && nodes.contains { $0["id"].str == rename.source }
            && !nodes.contains { $0["id"].str == rename.text }
    }

    @discardableResult func commitID() -> Bool {
        guard let rename else { return true }
        let nodes = draft["graph"]["nodes"].list
        guard validID, let index = nodes.firstIndex(where: { $0["id"].str == rename.source }) else { return false }
        var value = draft
        var node = nodes[index]
        node["id"] = .string(rename.text)
        value.updateStep(at: index, with: node)
        self.rename = nil
        edit(value)
        return true
    }

    func refresh(_ panel: Panel) {
        guard !busy, panel.revision != .null else { return }
        let entries = panel.catalog[group]
        if dirty {
            if pending == panel.migrationPending &&
                (original.isEmpty ? entries[key] == .null : entries[original] == saved) {
                revision = panel.revision
            }
        } else {
            load(entries[original] != .null ? original : entries.fields.keys.sorted().first ?? "", panel)
        }
    }

    func load(_ requested: String, _ panel: Panel) {
        let entries = panel.catalog[group]
        let id = entries[requested] == .null ? "" : requested
        key = id; original = id; revision = panel.revision; pending = panel.migrationPending
        rename = nil; undo = []; redo = []
        if !id.isEmpty { draft = entries[id] }
        else if group == "routes" { draft = .object(["enabled":.bool(true),"participants":.array([])]) }
        else if group == "targets" { draft = .object(["kind":.string("codex"),"proxy":.string("default")]) }
        else { draft = .object(["key":.id(), "graph":.object(["kind":.string("workflow"),"nodes":.array([]),"workflows":.array([])])]) }
        saved = draft
    }

    func save(_ panel: Panel, remove: Bool) async {
        guard !busy, revision != .null else { return }
        if remove {
            guard !original.isEmpty else { return }
        } else {
            guard !key.isEmpty, commitID() else { return }
            guard dirty else { refresh(panel); return }
        }
        var succeeded = false
        busy = true
        defer {
            busy = false
            // A recovery load during save skipped this editor while it was busy.
            if !succeeded { refresh(panel) }
        }
        let args: [String:Doc] = ["group":.string(group), "key":.string(remove ? original : key), "original":.string(original),
            "value":draft.normalizedPaths,"new":.bool(original.isEmpty),"delete":.bool(remove),"revision":revision]
        await panel.call("save",args) { _ in
            succeeded = true
            self.load(remove ? (panel.catalog[self.group].fields.keys.sorted().first ?? "") : self.key, panel)
        }
    }
}

struct Library: View {
    @EnvironmentObject var p: Panel
    @ObservedObject var editor: EditorSession
    var group: String { editor.group }
    var original: String { editor.original }
    var key: String { editor.key }
    var dirty: Bool { editor.dirty }
    var draft: Doc {
        get { editor.draft }
        nonmutating set { editor.draft = newValue }
    }
    @State private var deleting = false
    @State private var discard = false
    @State private var next = ""
    var entries: Doc { p.catalog[group] }
    var editable: Binding<Doc> {
        Binding(get: { draft }, set: { editor.edit($0) })
    }
    func select(_ id: String) {
        if dirty { next = id; discard = true } else { load(id) }
    }
    func load(_ requested: String) {
        editor.load(requested, p)
    }
    func save(_ remove: Bool) {
        Task { await editor.save(p, remove: remove) }
    }
    var body: some View {
        HSplitView {
            VStack {
                Button(p.t("New","Создать"), systemImage: "plus") { select("") }
                List {
                    ForEach(entries.fields.keys.sorted().filter { id in
                        p.query.isEmpty || (id + " " + entries[id]["name"].str).localizedCaseInsensitiveContains(p.query)
                    }, id: \.self) { id in
                        Button { select(id) } label: {
                            VStack(alignment: .leading) {
                                Text(entries[id]["name"].str).bold()
                                Text(group == "targets" ? id : "$" + (entries[id]["conflict_name"].str.isEmpty ? id : entries[id]["conflict_name"].str))
                                    .foregroundStyle(RyokuInk.secondary)
                            }.padding(9).frame(maxWidth: .infinity,alignment: .leading)
                                .background(RyokuInk.accent.opacity(id == original ? 0.13 : 0), in: RoundedRectangle(cornerRadius: 10))
                        }.buttonStyle(.plain)
                    }
                }
            }.padding(.vertical).frame(minWidth: 210, idealWidth: 270, maxWidth: 320)
            VStack {
                HStack {
                    Text(draft["name"].str).font(RyokuType.title).lineLimit(1)
                    Spacer()
                    Button {
                        if editor.rename != nil { editor.rename = nil }
                        else if let last = editor.undo.popLast() { editor.redo.append(draft); draft = last }
                    } label: { Image(systemName: "arrow.uturn.backward") }
                        .disabled(editor.undo.isEmpty && editor.rename == nil).accessibilityLabel(p.t("Undo", "Отменить правку"))
                    Button { if let last = editor.redo.popLast() { editor.undo.append(draft); draft = last } } label: { Image(systemName: "arrow.uturn.forward") }
                        .disabled(editor.redo.isEmpty || editor.rename != nil).accessibilityLabel(p.t("Redo", "Повторить правку"))
                    if !original.isEmpty { Button(p.t("Delete","Удалить"),role:.destructive) { deleting = true } }
                    if dirty { Button(p.t("Reset","Сброс")) { load(original) } }
                    Button(p.t("Save","Сохранить")) { save(false) }.buttonStyle(.borderedProminent).disabled(!dirty || key.isEmpty || editor.busy || !editor.validID)
                }.padding([.top,.horizontal])
                Form {
                    TextField("ID", text: $editor.key)
                    TextField(p.t("Name","Название"), text: editable["name"].text)
                    if group == "routes" {
                        Toggle(p.t("Enabled","Включён"), isOn: editable["enabled"].toggle)
                        Limits(doc: editable)
                        TextField(p.t("Instructions","Инструкции"), text: editable["public_instructions"].text, axis:.vertical)
                        Participants(rows: editable["participants"])
                    } else if group == "targets" {
                        Picker(p.t("Client","Клиент"),selection:editable["kind"].text) {
                            ForEach(["codex","hermes","agy","opencode","zai"],id:\.self) { Text($0) }
                        }.onChange(of: draft["kind"]) {
                            if draft["kind"].str != "hermes" && draft["codex_login"].yes { draft["codex_login"] = .bool(false) }
                            if draft["kind"].str != "agy" && draft["google_login"].yes { draft["google_login"] = .bool(false) }
                        }
                        if draft["kind"].str == "hermes" {
                            TextField(p.t("Profile","Профиль"),text:editable["profile"].text)
                            Toggle(p.t("Use Codex login","Вход через Codex"),isOn:editable["codex_login"].toggle)
                        }
                        if draft["kind"].str == "agy" {
                            Toggle(p.t("Use Google login","Вход через Google"),isOn:editable["google_login"].toggle)
                        }
                        TextField(p.t("Proxy","Прокси"),text:editable["proxy"].text)
                        Button(p.t("Available models","Доступные модели")) { p.send("models",["key":.string(key)]) }.disabled(dirty || original.isEmpty)
                    } else if draft != .null { Workflow(entry: editable, editor: editor) }
                }.formStyle(.grouped).id(original)
            }.frame(minWidth: 480)
        }.disabled(editor.busy || p.revision == .null)
        .confirmationDialog(p.t("Delete","Удалить")+" "+original+"?", isPresented:$deleting) {
            Button(p.t("Delete","Удалить"),role:.destructive) { save(true) }
        }.confirmationDialog(p.t("Discard changes?","Отменить изменения?"),isPresented:$discard) {
            Button(p.t("Discard","Отменить изменения"),role:.destructive) { load(next) }
        }
    }
}

struct Limits: View {
    @EnvironmentObject var p: Panel
    @Binding var doc: Doc
    var body: some View {
        Stepper(p.t("Parallel limit","Параллельно") + " · \(doc["limit"].int)", value:$doc["limit"].count,in:0...100)
        Stepper(p.t("Call limit","Вызовы") + " · \(doc["calls"].int)", value:$doc["calls"].count,in:0...10000)
        Text(p.t("0 leaves the limit unset","0 снимает ограничение")).foregroundStyle(RyokuInk.secondary)
    }
}

struct Participants: View {
    @EnvironmentObject var p: Panel
    @Binding var rows: Doc
    @State private var selected = ""
    var index: Int { rows.list.firstIndex(where: { $0["id"].str == selected }) ?? 0 }
    var keys: [String] { p.catalog["targets"].fields.keys.sorted() }
    func move(_ step: Int) {
        let i = index
        selected = rows[i]["id"].str
        rows.list.swapAt(i, i + step)
    }
    var body: some View {
        Section(p.t("Participants","Участники") + " · \(rows.list.count)") {
            HStack {
                Button("+") {
                    let id = Doc.id()
                    rows.list.append(.object(["id":id,"integration":.string(keys.first ?? "")]))
                    selected = id.str
                }.disabled(keys.isEmpty).accessibilityLabel(p.t("Add participant", "Добавить участника"))
                Button(p.t("Duplicate","Копия")) {
                    let i = index
                    rows.duplicate(i); selected = rows[i+1]["id"].str
                }.disabled(rows.list.isEmpty)
                Button("↑") { move(-1) }.disabled(index == 0).accessibilityLabel(p.t("Move up", "Выше"))
                Button("↓") { move(1) }.disabled(index+1 >= rows.list.count).accessibilityLabel(p.t("Move down", "Ниже"))
                Button("−") { rows.list.remove(at:index) }.disabled(rows.list.isEmpty)
                    .accessibilityLabel(p.t("Remove participant", "Удалить участника"))
            }
            if !rows.list.isEmpty {
                Picker(p.t("Assignment","Назначение"),selection:Binding(get:{ rows[index]["id"].str },set:{ selected = $0 })) {
                    ForEach(rows.list.indices,id:\.self) { i in
                        let r = rows[i]
                        Text("\(i+1)   \(r["name"].str)   \(r["integration"].str)   \(r["id"].str.suffix(8))").tag(r["id"].str)
                    }
                }
                ParticipantFields(person:$rows[index], keys:keys).id(rows[index]["id"].str)
            }
        }
    }
}

struct ParticipantFields: View {
    @EnvironmentObject var p: Panel
    @Binding var person: Doc
    let keys: [String]
    @State private var options = Doc.null
    var levels: [String] {
        options["levels"].list.filter { person["levels"].list.isEmpty || person["levels"].list.contains($0) }.map(\.str)
    }
    var body: some View {
        Group {
            Picker(p.t("Integration","Интеграция"), selection:$person["integration"].text) {
                if !keys.contains(person["integration"].str) {
                    Text(p.t("Missing", "Отсутствует") + " · " + person["integration"].str).tag(person["integration"].str)
                }
                ForEach(keys,id:\.self) { Text($0) }
            }
            TextField(p.t("Display name","Имя"),text:$person["name"].text)
            TextField(p.t("Specialization","Специализация"),text:$person["specialization"].text)
            HStack {
                TextField(p.t("Model","Модель"),text:$person["model"].optional)
                Menu(p.t("Models","Модели")) {
                    ForEach(options["models"].list.indices,id:\.self) { i in
                        Button(options["models"][i].str) { person["model"] = options["models"][i] }
                    }
                }.fixedSize()
            }
            Picker(p.t("Effort","Усилие"),selection:$person["effort"].optional) {
                Text(p.t("Lead decides","Решает ведущий")).tag("")
                let current = person["effort"].str
                if !current.isEmpty && !levels.contains(current) {
                    Text(options == .null ? current : current + p.t(" · unsupported", " · недоступно")).tag(current)
                }
                ForEach(levels,id:\.self) { Text($0) }
            }
            if !person["phase_effort"].fields.isEmpty {
                Text(person["phase_effort"].formatted)
                Button(p.t("Clear phase overrides","Убрать настройки по этапам")) { person["phase_effort"] = .object([:]) }
            }
            TextField(p.t("Instructions","Инструкции"),text:$person["instructions"].text,axis:.vertical)
        }.task(id:[person["integration"], p.revision]) {
            options = .null
            guard keys.contains(person["integration"].str) else { return }
            do {
                let result = try await p.engine.send("models",["key":person["integration"]])
                if !Task.isCancelled { options = result }
            } catch {
                if !Task.isCancelled { p.error = p.message(error.localizedDescription) }
            }
        }
    }
}
