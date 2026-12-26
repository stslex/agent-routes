import SwiftUI
import SlexUi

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
    @Published var editingWorkflow = false
    @Published var rename: (source: String, text: String)?
    private var pending = false
    init(_ group: String) { self.group = group }
    var dirty: Bool { rename != nil || draft != saved || key != original }

    // Swift 6.3 crashes in IRGen if the isolated edit method is passed directly as the setter.
    var draftBinding: Binding<Doc> {
        Binding(get: { self.draft }, set: { self.edit($0) })
    }

    func allowedWorkflows(in entries: Doc) -> [String] {
        entries.fields.keys.filter { id in
            id != original && id != key && entries[id]["graph"]["kind"].str == "workflow"
                && entries[id]["variants"].list.isEmpty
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
        #if DEBUG
        if DemoFixtures.legacyLayout(draft), value["layout"] != draft["layout"] {
            draft = GraphCanvas.upgradedLayout(value, previous: draft)
            return
        }
        #endif
        draft = value
    }

    func undoEdit() {
        guard !busy else { return }
        if rename != nil { rename = nil }
        else if let last = undo.popLast() { redo.append(draft); draft = last }
    }

    func redoEdit() {
        guard !busy, rename == nil, let next = redo.popLast() else { return }
        undo.append(draft)
        draft = next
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
        if dirty || (editingWorkflow && original.isEmpty) {
            if pending == panel.migrationPending &&
                (original.isEmpty ? entries[key] == .null : entries[original] == saved) {
                revision = panel.revision
            }
        } else {
            if entries[original] == .null { editingWorkflow = false }
            load(entries[original] != .null ? original : entries.fields.keys.sorted().first ?? "", panel)
        }
    }

    func load(_ requested: String, _ panel: Panel, multi: Bool = false) {
        let entries = panel.catalog[group]
        let id = entries[requested] == .null ? "" : requested
        key = id; original = id; revision = panel.revision; pending = panel.migrationPending
        rename = nil; undo = []; redo = []
        if !id.isEmpty { draft = entries[id] }
        else if group == "routes" { draft = .object(["enabled":.bool(true),"participants":.array([])]) }
        else if group == "targets" { draft = .object(["kind":.string("codex"),"proxy":.string("default")]) }
        else { draft = .object(["key":.id(), "graph":.object(["kind":.string(multi ? "multi" : "workflow"),"nodes":.array([]),"workflows":.array([])])]) }
        saved = draft
    }

    var submission: Doc {
        var value = draft.normalizedPaths.normalizingGroups(since: saved)
        if group == "workflows" { GraphCanvas.makeLayoutPortable(&value) }
        return value
    }

    func save(_ panel: Panel, remove: Bool) async {
        guard !busy, revision != .null else { return }
        if remove {
            guard !original.isEmpty else { return }
        } else {
            guard !key.isEmpty, commitID() else { return }
            guard dirty else { refresh(panel); return }
        }
        let args: [String:Doc] = ["group":.string(group), "key":.string(remove ? original : key), "original":.string(original),
            "value":submission,"new":.bool(original.isEmpty),"delete":.bool(remove),"revision":revision]
        await commit(args, panel, select: remove ? nil : key)
    }

    func restore(_ item: Doc, _ panel: Panel) async {
        guard !busy, !dirty, revision != .null else { return }
        let args: [String:Doc] = ["group":.string(group), "key":item["key"], "restore":item["id"], "revision":revision]
        await commit(args, panel, select: item["key"].str)
    }

    private func commit(_ args: [String:Doc], _ panel: Panel, select: String?) async {
        var succeeded = false
        busy = true
        defer {
            busy = false
            // A recovery load during save skipped this editor while it was busy.
            if !succeeded { refresh(panel) }
        }
        await panel.call("save",args) { _ in
            succeeded = true
            if self.editingWorkflow { self.editingWorkflow = false }
            if args["restore"] != nil { panel.query = "" }
            self.load(select ?? panel.catalog[self.group].fields.keys.sorted().first ?? "", panel)
        }
    }
}

struct LibraryItem: Identifiable {
    let id: String
    let title: String
    let subtitle: String
    let symbol: String
    var tint: Color = SlexInk.accent
}

struct LibraryList: View {
    @Environment(\.slexMotion) private var motion
    let group: String
    let items: [LibraryItem]
    let selection: String
    let select: (String) -> Void
    static let height: CGFloat = 58
    static let spacing: CGFloat = 4

    var body: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(spacing: Self.spacing) {
                    ForEach(items) { item in
                        let selected = item.id == selection
                        Button { if !selected { select(item.id) } } label: {
                            HStack(spacing: 10) {
                                StatusGlyph(item.symbol, tint: item.tint, size: 32)
                                    .symbolEffect(.bounce, value: selected)
                                    .symbolEffectsRemoved(!selected || !motion.enabled)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(item.title).font(SlexType.rowTitle).fontWeight(selected ? .semibold : .medium)
                                    Text(item.subtitle).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                                }.lineLimit(1).truncationMode(.middle)
                            }
                            .padding(.horizontal, 12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .frame(height: Self.height)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(SlexActionStyle(.row))
                        .accessibilityAddTraits(selected ? .isSelected : [])
                        .accessibilityIdentifier("library." + group + "." + item.id)
                        .id(item.id)
                    }
                }
                .background(alignment: .top) {
                    if let index = items.firstIndex(where: { $0.id == selection }) {
                        SlexListSelection(index: index, rowHeight: Self.height, spacing: Self.spacing)
                            .id(items.map(\.id))
                    }
                }
                .padding(.horizontal, 10).padding(.bottom, 12)
            }
            .onMoveCommand { direction in
                guard direction == .up || direction == .down,
                      let index = items.firstIndex(where: { $0.id == selection }) else { return }
                let destination = index + (direction == .down ? 1 : -1)
                guard items.indices.contains(destination) else { return }
                select(items[destination].id)
            }
            .onChange(of: selection, initial: true) {
                guard !selection.isEmpty else { return }
                reader.scrollTo(selection)
            }
        }
    }
}

// Only animate the arrival. Keeping the outgoing form alive would let its
// controls edit a different record while the selection is changing.
struct LibraryArrival: ViewModifier {
    @Environment(\.slexMotion) private var motion
    let selection: String
    func body(content: Content) -> some View {
        let animate = motion.enabled
        return content.keyframeAnimator(initialValue: CGFloat.zero, trigger: selection) { view, amount in
            view.opacity(animate ? 1 - amount * 0.45 : 1)
                .offset(y: animate ? amount * 6 : 0)
        } keyframes: { _ in
            MoveKeyframe(1)
            CubicKeyframe(0, duration: 0.21)
        }
    }
}

struct Library: View {
    @Environment(Panel.self) var p
    @ObservedObject var editor: EditorSession
    @State private var deleting = false
    @State private var archiveOpen = false
    @State private var discard = false
    @State private var next: String?
    @State private var createSet = false
    private var group: String { editor.group }
    private var original: String { editor.original }
    private var draft: Doc { editor.draft }
    private var entries: Doc { p.catalog[group] }
    private var editable: Binding<Doc> { editor.draftBinding }

    private func select(_ id: String?, multi: Bool = false) {
        next = id
        createSet = multi
        if editor.dirty { discard = true } else { load() }
    }

    // nil returns from the canvas. An empty ID starts a new document.
    private func load() {
        let first = entries.fields.keys.sorted().first ?? ""
        editor.load(next ?? (original.isEmpty ? first : original), p, multi: createSet)
        editor.editingWorkflow = group == "workflows" && next == ""
    }

    private func save(_ remove: Bool) {
        Task { await editor.save(p, remove: remove) }
    }

    private func item(_ id: String, _ record: Doc) -> LibraryItem {
        let name = record["name"].str.isEmpty ? id : record["name"].str
        if group == "targets" {
            let client = IntegrationKind(rawValue: record["kind"].str) ?? .codex
            let subtitle = switch client {
            case .hermes where record["codex_login"].yes: p.t("Via Codex", "Через Codex")
            case .hermes where !record["profile"].str.isEmpty: p.t("Profile · ", "Профиль · ") + record["profile"].str
            case .agy: record["google_login"].yes ? "Google" : "Gemini API"
            default: client.title.lowercased() == id ? "ID · " + id : client.title + " · " + id
            }
            return LibraryItem(id: id, title: name, subtitle: subtitle,
                               symbol: client.symbol, tint: client.tint)
        }
        let command = "$" + (record["conflict_name"].str.isEmpty ? id : record["conflict_name"].str)
        if group == "workflows" {
            let multi = record["graph"]["kind"].str == "multi"
            return LibraryItem(id: id, title: name, subtitle: command,
                symbol: multi ? "square.stack.3d.up" : "point.3.connected.trianglepath.dotted",
                tint: multi ? SlexInk.review : SlexInk.accent)
        }
        if record["enabled"] == .bool(false) {
            return LibraryItem(id: id, title: name, subtitle: command + p.t(" · Off", " · Выкл."),
                               symbol: "pause.circle", tint: SlexInk.caution)
        }
        if record["participants"].list.count == 1,
           let client = IntegrationKind(rawValue: p.catalog["targets"][record["participants"][0]["integration"].str]["kind"].str) {
            return LibraryItem(id: id, title: name, subtitle: command, symbol: client.symbol, tint: client.tint)
        }
        return LibraryItem(id: id, title: name, subtitle: command, symbol: "person.2", tint: SlexInk.accent)
    }

    private var items: [LibraryItem] {
        entries.fields.keys.sorted().map { item($0, entries[$0]) }.filter {
            p.query.isEmpty || [$0.id, $0.title, $0.subtitle].joined(separator: " ").localizedCaseInsensitiveContains(p.query)
        }
    }

    var body: some View {
        Group {
            if editor.editingWorkflow {
                VStack(spacing: 0) {
                    toolbar
                    SlexDivider()
                    Workflow(entry: editable, editor: editor)
                }
            } else {
                HSplitView {
                    sidebar
                    Group {
                        if group == "workflows" {
                            if original.isEmpty {
                                ContentUnavailableView {
                                    Label(p.t("No workflows", "Нет сценариев"), systemImage: "square.3.layers.3d")
                                } actions: { createButton }
                            } else {
                                WorkflowSummary(id: original, entry: draft, edit: { editor.editingWorkflow = true },
                                                remove: { deleting = true })
                            }
                        } else {
                            VStack(spacing: 0) {
                                toolbar
                                SlexDivider()
                                fields
                            }
                        }
                    }
                    .id(original)
                    .modifier(LibraryArrival(selection: original))
                    .frame(minWidth: 430, maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
        .modifier(LibraryArrival(selection: editor.editingWorkflow ? "editor" : "summary"))
        .disabled(editor.busy || p.revision == .null)
        .sheet(isPresented: $archiveOpen) {
            LibraryArchive(editor: editor) { item in
                archiveOpen = false
                Task { await editor.restore(item, p) }
            }
        }
        .confirmationDialog(p.t("Delete","Удалить") + " " + original + "?", isPresented: $deleting, titleVisibility: .visible) {
            Button(p.t("Delete","Удалить"), role: .destructive) { save(true) }
        } message: {
            Text(editor.dirty
                 ? p.t("Only the last saved version goes to the archive. Unsaved changes will be lost.",
                       "В архив попадёт последняя сохранённая версия. Несохранённые изменения пропадут.")
                 : p.t("You can restore this item from the archive.", "Запись можно будет восстановить из архива."))
        }.confirmationDialog(p.t("Discard changes?", "Отменить изменения?"), isPresented: $discard, titleVisibility: .visible) {
            Button(p.t("Discard", "Отменить изменения"), role: .destructive) { load() }
        }
    }

    private var sidebar: some View {
        VStack(spacing: 0) {
            HStack {
                createButton
                Spacer()
                let label = p.t("Deleted items", "Архив удалённых")
                Button(label, systemImage: "archivebox") { archiveOpen = true }
                    .buttonStyle(SlexActionStyle(.icon))
                    .help(label).accessibilityLabel(label)
                    .accessibilityIdentifier("library." + group + ".archive")
            }.padding(.horizontal, 14).frame(height: 64)
            if items.isEmpty {
                ContentUnavailableView(p.query.isEmpty ? p.t("No entries", "Нет записей") : p.t("No matches", "Ничего не найдено"),
                                       systemImage: p.query.isEmpty ? "tray" : "magnifyingglass")
            } else {
                LibraryList(group: group, items: items, selection: original) { select($0) }
            }
        }.frame(minWidth: 200, idealWidth: 248, maxWidth: 296)
    }

    @ViewBuilder private var createButton: some View {
        if group == "workflows" {
            Menu {
                Button(p.t("Workflow", "Сценарий"), systemImage: "point.3.connected.trianglepath.dotted") { select("") }
                Button(p.t("Workflow set", "Набор сценариев"), systemImage: "square.stack.3d.up") { select("", multi: true) }
            } label: {
                Label(p.t("Create", "Создать"), systemImage: "plus")
            }
            .menuStyle(.button).buttonStyle(SlexActionStyle()).accessibilityIdentifier("workflow.create")
        } else {
            Button(p.t("Create", "Создать"), systemImage: "plus") { select("") }
                .buttonStyle(SlexActionStyle())
        }
    }

    private var newTitle: String {
        switch group {
        case "routes": return p.t("New route", "Новый маршрут")
        case "targets": return p.t("New integration", "Новая интеграция")
        default: return draft["graph"]["kind"].str == "multi"
            ? p.t("New workflow set", "Новый набор") : p.t("New workflow", "Новый сценарий")
        }
    }

    private var toolbar: some View {
        let descriptor = item(editor.key, draft)
        return HStack(spacing: 8) {
            if editor.editingWorkflow {
                Button(p.t("Workflows", "Сценарии"), systemImage: "chevron.left") { select(nil) }
                    .buttonStyle(SlexActionStyle()).accessibilityIdentifier("workflow.back")
            }
            StatusGlyph(descriptor.symbol, tint: descriptor.tint, size: 36)
            VStack(alignment: .leading, spacing: 3) {
                Text(descriptor.title.isEmpty ? newTitle : descriptor.title).font(SlexType.title)
                    .lineLimit(1).truncationMode(.middle)
                if !editor.key.isEmpty {
                    Text(descriptor.subtitle).font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
                        .lineLimit(1).truncationMode(.middle)
                }
            }.frame(minWidth: 62, maxWidth: .infinity, alignment: .leading)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 5) { history }.buttonStyle(SlexActionStyle(.icon)).fixedSize()
                Menu { history } label: { Label(p.t("Edit", "Правка"), systemImage: "ellipsis") }
                    .menuStyle(.button).buttonStyle(SlexActionStyle(.icon))
            }
            if !editor.editingWorkflow && !original.isEmpty {
                Button(role: .destructive) { deleting = true } label: {
                    Label(p.t("Delete", "Удалить"), systemImage: "trash")
                }.buttonStyle(SlexActionStyle(.destructive)).fixedSize()
            }
            Button(p.t("Save", "Сохранить"), systemImage: "checkmark") { save(false) }
                .buttonStyle(SlexActionStyle(.prominent))
                .fixedSize()
                .disabled(!canSave)
        }.padding(.horizontal, 16).frame(height: 64)
    }

    private var canSave: Bool {
        guard editor.dirty, !editor.busy, editor.validID, Doc.validStepID(editor.key) else { return false }
        if group == "targets" {
            return draft["profile"].str.isEmpty || Doc.validStepID(draft["profile"].str)
        }
        return group != "routes" || !draft["participants"].list.isEmpty
    }

    @ViewBuilder private var history: some View {
        Button(p.t("Undo", "Отменить правку"), systemImage: "arrow.uturn.backward") {
            editor.undoEdit()
        }
        .disabled(editor.undo.isEmpty && editor.rename == nil)
        .accessibilityLabel(p.t("Undo", "Отменить правку")).help(p.t("Undo", "Отменить правку"))
        Button(p.t("Redo", "Повторить правку"), systemImage: "arrow.uturn.forward") {
            editor.redoEdit()
        }
        .disabled(editor.redo.isEmpty || editor.rename != nil)
        .accessibilityLabel(p.t("Redo", "Повторить правку")).help(p.t("Redo", "Повторить правку"))
        if editor.dirty {
            Button(p.t("Reset", "Сброс"), systemImage: "arrow.counterclockwise") {
                editor.load(original, p, multi: editor.saved["graph"]["kind"].str == "multi")
            }
            .accessibilityLabel(p.t("Reset", "Сброс")).help(p.t("Reset", "Сброс"))
        }
    }

    private var fields: some View {
        Form {
            Section {
                TextField(p.t("Name", "Название"), text: editable["name"].text)
                TextField("ID", text: $editor.key)
                if !editor.key.isEmpty && !Doc.validStepID(editor.key) { InvalidIdentifier() }
                if group == "routes" {
                    Toggle(p.t("Enabled", "Включён"), isOn: editable["enabled"].toggle)
                }
            }
            if group == "routes" {
                Participants(rows: editable["participants"])
                Section(p.t("Instructions", "Инструкции")) {
                    TextField(p.t("Route instructions", "Инструкции маршрута"),
                              text: editable["public_instructions"].text, axis: .vertical)
                        .labelsHidden().lineLimit(2...10)
                }
                Section(p.t("Limits", "Ограничения")) { Limits(doc: editable) }
            } else {
                IntegrationFields(connection: editable, editor: editor)
            }
        }.formStyle(.grouped).scrollContentBackground(.hidden)
    }
}

struct InvalidIdentifier: View {
    @Environment(Panel.self) private var p
    var body: some View {
        Label(p.t("Start with a–z. Use a–z, digits or hyphens, up to 40 characters.",
                  "Начните с a–z. До 40 символов из a–z, цифр и дефиса."), systemImage: "exclamationmark.triangle")
            .font(SlexType.detail).foregroundStyle(SlexInk.caution)
    }
}
