import AppKit
import SwiftUI

struct WorkflowLibraryItem: Decodable, Identifiable {
    let id, key, name: String
    let count: Int
    let version: String
    let draft: Bool
    let issue: String?
    var installed: Bool
    var needsUpdate: Bool?

    var command: String { "$workflow-" + id }
    var anyProjectSelection: String? { installed && !draft ? "@workflow:" + id : nil }
    var revision: [String: Any] { ["id": id, "version": version] }
}

struct WorkflowLibraryRecord: Decodable {
    let item: WorkflowLibraryItem
    let document: WorkflowDocument

    init(from decoder: Decoder) throws {
        item = try WorkflowLibraryItem(from: decoder)
        document = try WorkflowDocument(from: decoder)
    }
}

struct WorkflowLibraryEdit {
    var name: String
    var saved: WorkflowLibraryItem?
    private let initialName: String
    private let initialDocument: WorkflowDocument?

    init(name: String, document: WorkflowDocument?, saved: WorkflowLibraryItem? = nil) {
        self.name = name
        self.saved = saved
        initialName = name
        initialDocument = document
    }

    func isDirty(_ document: WorkflowDocument) -> Bool {
        name != initialName || initialDocument != document
    }
}

struct WorkflowLibraryRefresh: Equatable {
    let session: UUID?
    let revision: Int
}

enum WorkflowDestination {
    case new, demo, saved(WorkflowLibraryItem), transfer(String, [String])
}

enum WorkflowLibraryPrompt {
    case replace(WorkflowDestination), delete(WorkflowLibraryItem), close

    var title: String {
        switch self {
        case .delete: return ui("Delete workflow?")
        case .replace, .close: return ui("Discard unsaved changes?")
        }
    }
}

extension WorkflowView {
    var workflowDirty: Bool { workflow?.isDirty(document.value) == true }

    var readyWorkflow: WorkflowLibraryItem? {
        guard let item = workflow?.saved, !item.draft, !workflowDirty else { return nil }
        return item
    }

    private var commandIDValid: Bool {
        document.value.graph.id.range(of: #"\A[a-z][a-z0-9-]{0,39}\z"#, options: .regularExpression) != nil
    }

    private var commandIDTaken: Bool {
        libraryItems.contains { $0.id == document.value.graph.id && $0.id != workflow?.saved?.id }
    }

    private var canSaveWorkflow: Bool {
        guard let workflow, workflow.saved == nil || workflowDirty else { return false }
        let name = workflow.name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty || !document.value.graph.id.isEmpty else { return false }
        return document.value.graph.id.isEmpty || (commandIDValid && !commandIDTaken)
    }

    func loadLibrary(_ refresh: WorkflowLibraryRefresh) async {
        guard let session = refresh.session, store.session == session else { return }
        libraryLoading = true
        libraryError = ""
        defer {
            if libraryRefresh == refresh.revision && store.session == session && !Task.isCancelled {
                libraryLoading = false
            }
        }
        do {
            struct Listing: Decodable { let items: [WorkflowLibraryItem]; let warnings: Int }
            let response = try await send("library-list", [:], project: "", session: session)
            let listing = try JSONDecoder().decode(Listing.self, from: Data(response.utf8))
            guard libraryRefresh == refresh.revision else { return }
            libraryItems = listing.items
            if listing.warnings > 0 {
                libraryError = ui("Some older workflows could not be read. The original files were kept.")
            }
            if let saved = workflow?.saved,
               let listed = libraryItems.first(where: { $0.id == saved.id && $0.version == saved.version }) {
                workflow?.saved?.installed = listed.installed
                workflow?.saved?.needsUpdate = listed.needsUpdate
            }
        } catch {
            guard libraryRefresh == refresh.revision, store.session == session, !Task.isCancelled else { return }
            libraryError = uiMessage(error.localizedDescription)
        }
    }

    private func suggestedID(_ base: String) -> String {
        let ids = Set(libraryItems.map(\.id))
        if !ids.contains(base) { return base }
        var number = 2
        while true {
            let suffix = "-\(number)"
            let id = String(base.prefix(40 - suffix.count)) + suffix
            if !ids.contains(id) { return id }
            number += 1
        }
    }

    func switchWorkflow(_ destination: WorkflowDestination) {
        guard !busy else { return }
        if workflowDirty { libraryPrompt = .replace(destination) }
        else { openWorkflow(destination) }
    }

    func openWorkflow(_ destination: WorkflowDestination) {
        guard !busy else { return }
        switch destination {
        case .new:
            var draft = WorkflowDocument()
            draft.graph.id = ""
            setWorkflow(draft, name: "")
            failed = false
            output = ""
        case .demo:
            perform("demo")
        case .saved(let item):
            perform("library-load", ["id": item.id])
        case .transfer(let text, let bindings):
            perform("transfer", ["text": text, "bindings": bindings])
        }
    }

    func setWorkflow(_ value: WorkflowDocument, name: String, saved: WorkflowLibraryItem? = nil,
                     unsaved: Bool = false) {
        project = ""
        policy = WorkflowPolicy()
        syncInstructionHost("codex")
        overview = nil
        document = WorkflowHistory(value)
        workflow = WorkflowLibraryEdit(name: name, document: unsaved ? nil : value, saved: saved)
        libraryVisible = false
        select(nodes.first?.id ?? "")
        source = ""; replacing = nil
        section = 0; opened += 1
        tab = "Graph"
        simulation = nil; inspection = nil
        accepted = []; choices = [:]
        template = ""; slots = []; bindings = []
    }

    func openDraft(_ value: WorkflowDocument, imported: Bool) {
        var draft = value
        draft.graph.id = suggestedID(value.graph.id)
        setWorkflow(draft, name: ui(imported ? "Imported workflow" : "Android demo"), unsaved: true)
    }

    func recordWorkflowSave(_ record: WorkflowLibraryRecord) {
        let originalID = workflow?.saved?.id
        if let originalID { libraryItems.removeAll { $0.id == originalID } }
        libraryItems.removeAll { $0.id == record.item.id }
        libraryItems.append(record.item)
        document.saved(record.document)
        workflow = WorkflowLibraryEdit(name: record.item.name, document: record.document, saved: record.item)
        inspection = nil
        libraryRefresh += 1
    }

    func recordWorkflowDelete(_ id: String) {
        libraryItems.removeAll { $0.id == id }
        if workflow?.saved?.id == id {
            showLibrary()
            workflow = nil
            document = WorkflowHistory()
            select("")
            simulation = nil; inspection = nil
        } else {
            libraryRefresh += 1
        }
    }

    func showLibrary() {
        libraryVisible = true
        librarySearch = ""
        failed = false
        output = ""
        libraryRefresh += 1
    }

    private var matchedWorkflows: [WorkflowLibraryItem] {
        let term = librarySearch.trimmingCharacters(in: .whitespacesAndNewlines)
        return libraryItems.filter { item in
            term.isEmpty || item.name.localizedCaseInsensitiveContains(term)
                || item.command.localizedCaseInsensitiveContains(term)
        }
    }

    private func commandButton(_ item: WorkflowLibraryItem) -> some View {
        Button(ui(item.needsUpdate == true ? "Update command" : item.installed ? "Copy command" : "Install command")) {
            if item.installed && item.needsUpdate != true {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(item.command, forType: .string)
                failed = false
                output = ui("Command copied")
            } else {
                perform("library-install", item.revision)
            }
        }
        .help(ui("Install the command, restart your host, then invoke it in an approved project. Installation gives no access to files."))
    }

    var libraryPane: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(ui("Workflows")).font(.title2.bold())
                Spacer()
                Button(ui("New workflow")) { switchWorkflow(.new) }.buttonStyle(.borderedProminent)
                    .disabled(busy || (libraryLoading && libraryItems.isEmpty))
                Button(ui("Android demo")) { switchWorkflow(.demo) }
                    .disabled(busy || session == nil)
                Button(ui("Reload")) { libraryRefresh += 1 }.disabled(session == nil || libraryLoading)
                if workflow != nil {
                    Button(ui("Resume editing")) { libraryVisible = false }.disabled(busy)
                }
            }
            Text(ui("Workflows are saved on this device. A command uses the folder of the current task."))
                .foregroundStyle(.secondary)
            if libraryLoading { ProgressView().controlSize(.small) }
            if !libraryError.isEmpty {
                Text(libraryError).foregroundStyle(.secondary).textSelection(.enabled)
            }
            if session == nil {
                Text(ui("Reload settings before using the local engine.")).foregroundStyle(.secondary)
            }
            if !libraryItems.isEmpty {
                TextField(ui("Search by name or command"), text: $librarySearch)
                    .textFieldStyle(.roundedBorder)
            }
            if matchedWorkflows.isEmpty && !libraryLoading && libraryError.isEmpty {
                ContentUnavailableView {
                    Label(ui(libraryItems.isEmpty ? "Create your first workflow" : "No matching workflows"),
                          systemImage: libraryItems.isEmpty ? "point.3.connected.trianglepath.dotted" : "magnifyingglass")
                } description: {
                    if libraryItems.isEmpty {
                        Text(ui("Start with a blank graph or the Android example. You can save an unfinished workflow as a draft."))
                    }
                }
            } else {
                List(matchedWorkflows) { item in
                    HStack(spacing: 14) {
                        VStack(alignment: .leading, spacing: 5) {
                            Text(verbatim: item.name).font(.headline).lineLimit(1)
                            Text(verbatim: item.command).monospaced().foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text(ui("Nodes") + "  " + String(item.count)).foregroundStyle(.secondary)
                        if item.draft {
                            Text(ui("Draft")).foregroundStyle(.secondary)
                        } else {
                            commandButton(item)
                        }
                        Button(ui("Open")) { switchWorkflow(.saved(item)) }.buttonStyle(.borderedProminent)
                        Button(ui("Delete workflow"), role: .destructive) { libraryPrompt = .delete(item) }
                    }.padding(.vertical, 7).buttonStyle(.bordered)
                        .disabled(busy || session == nil)
                }.listStyle(.inset)
            }
            Text(ui("Install the command, restart your host, then invoke it in an approved project. Installation gives no access to files."))
                .font(.callout).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    var workflowHeader: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Button { showLibrary() } label: { Label(ui("Library"), systemImage: "chevron.left") }
                Text(ui("Name")).foregroundStyle(.secondary)
                TextField(ui("Workflow name"), text: Binding(get: { workflow?.name ?? "" }, set: { workflow?.name = $0 }))
                    .textFieldStyle(.roundedBorder)
                Text(verbatim: "$workflow-").monospaced().foregroundStyle(.secondary)
                TextField(ui("From name"), text: Binding(get: { document.value.graph.id }, set: { value in
                    document.edit { $0.graph.id = value }
                })).frame(width: 155).textFieldStyle(.roundedBorder).accessibilityLabel(ui("Command ID"))
                if workflowDirty {
                    Text(ui("Unsaved")).foregroundStyle(.secondary)
                } else if let item = workflow?.saved {
                    Text(ui(item.draft ? "Draft" : "Saved")).foregroundStyle(.secondary)
                }
                Button(ui("Save")) {
                    guard let workflow else { return }
                    var payload = workflow.saved?.revision ?? [:]
                    payload["name"] = workflow.name
                    perform("library-save", payload)
                }.keyboardShortcut("s", modifiers: .command).buttonStyle(.borderedProminent)
                    .disabled(session == nil || !canSaveWorkflow)
            }
            if !document.value.graph.id.isEmpty && !commandIDValid {
                Text(ui("Use 1–40 lowercase ASCII letters, digits or hyphens, starting with a letter."))
                    .foregroundStyle(.secondary)
            } else if commandIDTaken {
                Text(ui("This command ID is already in use.")).foregroundStyle(.secondary)
            }
        }.disabled(busy)
    }

    @ViewBuilder var workflowActions: some View {
        HStack {
            if ["Policy", "Runs", "Recipes"].contains(tab) {
                Picker(ui("Project access"), selection: $project) {
                    Text(ui("Choose a root")).tag("")
                    if tab == "Policy", let selector = readyWorkflow?.anyProjectSelection {
                        Text(ui("Any project")).tag(selector)
                    }
                    ForEach(catalog.projects.keys.sorted(), id: \.self) { Text($0) }
                }
            } else if tab == "Graph", let item = readyWorkflow {
                commandButton(item)
            } else if tab == "Graph" {
                Text(ui(workflow?.saved?.draft == true ? "Complete the draft and check the plan." : "Save the workflow to install its command."))
                    .foregroundStyle(.secondary)
            }
        }.disabled(busy || session == nil)
    }

    @ViewBuilder func workflowPromptButtons(_ prompt: WorkflowLibraryPrompt) -> some View {
        Button(ui("Cancel"), role: .cancel) {}
        switch prompt {
        case .replace(let destination):
            Button(ui("Discard changes"), role: .destructive) { openWorkflow(destination) }
        case .delete(let item):
            Button(ui("Delete workflow"), role: .destructive) { perform("library-delete", item.revision) }
        case .close:
            Button(ui("Discard changes"), role: .destructive) { dismiss() }
        }
    }

    @ViewBuilder func workflowPromptMessage(_ prompt: WorkflowLibraryPrompt) -> some View {
        if case .delete(let item) = prompt {
            let discards = item.id == workflow?.saved?.id && workflowDirty
            Text(verbatim: item.name + "\n" + ui(discards ? "This also discards your unsaved changes." : "This removes the workflow and its installed command."))
        }
    }
}
