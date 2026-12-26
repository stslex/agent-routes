import AppKit
import Combine
import SwiftUI

@MainActor struct WorkflowView: View {
    // Activity publishes every second. Only catalog and session changes matter here.
    let store: Store
    @State var session: UUID?
    @State var catalog = Catalog()
    @State var section = 0
    @Environment(\.dismiss) var dismiss
    @State var libraryVisible = true
    @State var librarySearch = ""
    @State var libraryItems: [WorkflowLibraryItem] = []
    @State var libraryRefresh = 0
    @State var libraryLoading = false
    @State var libraryError = ""
    @State var libraryPrompt: WorkflowLibraryPrompt?
    @State var workflow: WorkflowLibraryEdit?
    @State var document = WorkflowHistory()
    @State var project = ""
    var anyProject: Bool { project.hasPrefix("@workflow:") }
    @State var selected = ""
    @State var rename = ""
    @State var source = ""
    @State var replacing: String?
    @State var opened = 0
    @State var boardControls = BoardControls()
    @State var tab = "Graph"
    @State var output = ""
    @State var failed = false
    @State var busy = false
    @State var overview: WorkflowOverview?
    @State var delivery: DeliverySummary?
    @State var policy = WorkflowPolicy()
    @StateObject var memberListings = MemberListings()
    var listings: [String: ModelDiscovery] { memberListings.rows }
    @State var inspection: WorkflowInspection?
    @State var recipient = ""
    @State var accepted: [String] = []
    @State var choices: [String: String] = [:]
    @State var simulation: WorkflowSimulation?
    @State var proposal: WorkflowOverview.Proposal?
    @State var prose: [String: String] = [:]
    @State var clients: [String] = []
    @State var enabledPhases: [String] = []
    @State var instructions = ""
    @State var instructionHost = "codex"
    @State var instructionsSupportsAttach = true
    @State var template = ""
    @State var slots: [String] = []
    @State var bindings: [String] = []
    @State var first = ""
    @State var second = ""
    @State var confirm = ""
    let levels = ["low", "medium", "high", "xhigh", "max", "default"]
    let phases = ["investigate", "implement", "review"]
    var nodes: [WorkflowStep] { document.value.graph.nodes }
    var targets: [String] { catalog.targets.keys.sorted() }
    var step: WorkflowStep? { nodes.first { $0.id == selected } }

    nonisolated func hostName(_ id: String) -> String {
        ["codex": "Codex", "agy": "Antigravity", "opencode": "OpenCode 2", "zcode": "ZCode · Z.ai"][id] ?? id
    }

    func syncInstructionHost(_ next: String) {
        instructionHost = next
        instructions = ""
        instructionsSupportsAttach = next == "codex"
    }

    func select(_ id: String) {
        if selected != id { source = ""; replacing = nil }
        selected = id
        rename = id
    }

    func routeModel(_ key: String) -> String {
        let base = catalog.targets[key]?.modelLabel ?? ui("Unbound")
        let routes = policy.routes.compactMap { catalog.routes[$0] }.filter { $0.members.contains(key) }
        let ids = routes.map { $0.modelLabel(key, target: catalog.targets[key]) }
        return ids.isEmpty ? base : Set(ids).sorted().joined(separator: " / ")
    }

    func inheritedModel(_ key: String) -> String {
        let routed = policy.routes.contains { catalog.routes[$0]?.members.contains(key) == true }
        return ui(routed ? "From route" : "From integration") + " · " + routeModel(key)
    }

    func label(_ key: String, node: WorkflowStep? = nil) -> String {
        guard let t = catalog.targets[key] else { return key + " · " + ui("Unbound") }
        let model = node?.models?[key] ?? policy.targets[key]?.model ?? routeModel(key)
        return "\(key) · \(model) / \(t.kind)"
    }

    func send(_ action: String, _ body: [String: Any], project: String, session: UUID) async throws -> String {
        guard store.session == session else { throw CancellationError() }
        try Task.checkCancellation()
        let payload = String(decoding: try JSONSerialization.data(withJSONObject: body), as: UTF8.self)
        let text: String = try await store.engine.call("coordinate", [
            "project": project, "operation": action, "payload": payload
        ], session: session)
        guard store.session == session else { throw CancellationError() }
        try Task.checkCancellation()
        return text
    }

    func loadOverview(reset: Bool, project: String, session: UUID) async throws {
        if project.isEmpty { return }
        let text = try await send("overview", [:], project: project, session: session)
        let updated = try JSONDecoder().decode(WorkflowOverview.self, from: Data(text.utf8))
        guard self.project == project else { throw CancellationError() }
        delivery = nil
        overview = updated
        simulation = nil
        if reset {
            policy = updated.policy
            let preferred = (updated.host?.isEmpty == false ? updated.host : nil)
                ?? (updated.policy.host.isEmpty ? nil : updated.policy.host)
                ?? "codex"
            if preferred != instructionHost || !instructions.isEmpty {
                syncInstructionHost(preferred)
            }
        }
        inspection = nil
    }

    func request(_ action: String, _ body: [String: Any] = [:]) {
        if action == "transfer", let text = body["text"] as? String, let bindings = body["bindings"] as? [String] {
            switchWorkflow(.transfer(text, bindings))
        } else {
            perform(action, body)
        }
    }

    func perform(_ action: String, _ body: [String: Any] = [:]) {
        guard !busy else { return }
        guard let session = store.session else {
            failed = true
            output = ui("Reload settings before using the local engine.")
            return
        }
        let project = self.project
        let originalPolicy = policy
        let global = action.hasPrefix("library-") || ["demo", "transfer", "export", "structure"].contains(action)
        busy = true
        failed = false
        output = ""
        if action == "check" || action == "structure" { simulation = nil }
        Task { @MainActor in
            defer {
                busy = false
                if store.session != session && store.session != nil && !self.project.isEmpty && overview == nil {
                    request("overview")
                }
            }
            do {
                let encoder = JSONEncoder()
                var args = body
                if ["check", "structure", "library-save", "export"].contains(action) {
                    args["graph"] = try JSONSerialization.jsonObject(with: encoder.encode(document.value.graph.prepared))
                }
                if action == "library-save" { args["layout"] = document.value.layout }
                if action.hasSuffix("-policy") {
                    args["policy"] = try JSONSerialization.jsonObject(with: encoder.encode(policy))
                    args["stamp"] = inspection?.stamp
                }
                if action == "overview" {
                    try await loadOverview(reset: true, project: project, session: session)
                    return
                }
                let text = try await send(action, args, project: global ? "" : project, session: session)
                let data = Data(text.utf8)
                let decoder = JSONDecoder()
                switch action {
                case "transfer" where args["bindings"] == nil:
                    struct Transfer: Decodable { let slots: [String]; let count: Int }
                    let info = try decoder.decode(Transfer.self, from: data)
                    template = args["text"] as? String ?? ""
                    slots = info.slots
                    bindings = slots.map { _ in "" }
                    output = "\(info.count) " + ui("nodes · choose local integrations")
                case "demo", "transfer":
                    let decoded = try decoder.decode(WorkflowDocument.self, from: data)
                    openDraft(decoded, imported: action == "transfer")
                    if action == "transfer" { output = ui("Fill in outcomes and acceptance criteria. Check patch paths for each implementation.") }
                case "library-load":
                    let record = try decoder.decode(WorkflowLibraryRecord.self, from: data)
                    setWorkflow(record.document, name: record.item.name, saved: record.item)
                    if let issue = record.item.issue { output = uiMessage(issue); failed = true }
                case "library-save":
                    let record = try decoder.decode(WorkflowLibraryRecord.self, from: data)
                    recordWorkflowSave(record)
                    output = ui(record.item.draft ? "Draft saved" : "Saved locally")
                    if let issue = record.item.issue { output += "\n" + uiMessage(issue); failed = true }
                case "library-delete":
                    if let id = args["id"] as? String { recordWorkflowDelete(id) }
                    output = ui("Workflow deleted")
                case "library-install":
                    if let id = args["id"] as? String, workflow?.saved?.id == id, workflow?.saved?.version == args["version"] as? String {
                        workflow?.saved?.installed = true
                        workflow?.saved?.needsUpdate = false
                    }
                    libraryRefresh += 1
                    output = ui("Command installed. Restart your host to use it.")
                case "instructions":
                    struct Instructions: Decodable {
                        let skill, fragment: String
                        let supports_attach: Bool?
                    }
                    let info = try decoder.decode(Instructions.self, from: data)
                    instructions = info.skill + info.fragment
                    instructionsSupportsAttach = info.supports_attach ?? (instructionHost == "codex")
                case "attach", "detach":
                    output = ui("Updated local Codex instructions. Restart Codex.")
                case "install", "uninstall":
                    output = ui("Updated shared coordinator skill. Restart your host.")
                case "export":
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                    output = ui("Copied portable template.")
                case "check", "structure":
                    simulation = try decoder.decode(WorkflowSimulation.self, from: data)
                    output = ui(simulation?.notice ?? "Valid against the approved policy · no workers started")
                case "delivery-panel":
                    delivery = try decoder.decode(DeliverySummary.self, from: data)
                    output = ui("Checked locally")
                case "verify-account":
                    struct Verification: Decodable { let integration, keyring_account: String }
                    let result = try decoder.decode(Verification.self, from: data)
                    let key = result.integration
                    guard self.project == project, policy == originalPolicy,
                          key == (args["integration"] as? String), catalog.targets[key]?.google_login == true,
                          var member = policy.targets[key] else {
                        failed = true
                        output = ui("Policy changed. Verify the account again.")
                        return
                    }
                    member.keyring_account = result.keyring_account
                    policy.set(key, recipient: member)
                    inspection = nil
                    output = ui("Account verified. Review changes before approval.")
                case "quota-refresh":
                    let result = try decoder.decode(WorkflowQuota.self, from: data)
                    try await loadOverview(reset: false, project: project, session: session)
                    output = result.label
                case "review-policy":
                    inspection = try decoder.decode(WorkflowInspection.self, from: data)
                case "compare":
                    struct Comparison: Decodable {
                        struct Entry: Decodable { let client: String; let elapsed: Double }
                        let comparison: [Entry]
                    }
                    output = try decoder.decode(Comparison.self, from: data).comparison
                        .map { "\($0.client) · \(String(format: "%.1f", $0.elapsed)) s" }.joined(separator: " / ")
                default:
                    proposal = nil
                    try await loadOverview(reset: ["confirm-policy", "pause", "resume", "revoke"].contains(action),
                                           project: project, session: session)
                    output = ui("Updated locally")
                }
            } catch {
                guard store.session == session else {
                    if ["library-save", "library-delete", "library-install"].contains(action) {
                        failed = true
                        output = ui("Settings changed while updating the library. Reload the library before retrying.")
                    }
                    return
                }
                if action == "delivery-panel" { delivery = nil }
                failed = true
                output = uiMessage(error.localizedDescription)
            }
        }
    }

    private var board: some View {
        WorkflowBoard(document: Binding(get: { document }, set: { value in
            if !busy && !libraryVisible { document = value }
        }), selected: $selected, rename: $rename, source: $source,
        replacing: $replacing, section: $section, opened: opened, controls: boardControls)
            .allowsHitTesting(!busy)
    }

    private func resetProject() {
        delivery = nil; overview = nil; inspection = nil; proposal = nil; simulation = nil
        policy = WorkflowPolicy()
        syncInstructionHost("codex")
        recipient = ""; first = ""; second = ""; confirm = ""
        if !project.isEmpty && store.session != nil { request("overview") }
    }

    private var editor: some View {
        VStack(alignment: .leading) {
            workflowHeader
            VStack(alignment: .leading) {
                Picker(ui("Workflow"), selection: $tab) {
                    ForEach(["Graph", "Check plan", "Policy", "Runs", "Recipes", "Transfer", "Host"], id: \.self) { Text(ui($0)).tag($0) }
                }.pickerStyle(.segmented).labelsHidden()
                workflowActions
                if tab == "Policy" {
                    Text(ui("Workers read the full filtered tree including untracked files. Paths limit patches only. Shared ChatGPT quota for Codex login. Native by host instruction."))
                        .foregroundStyle(.secondary)
                }
                if tab == "Graph" {
                    HStack(alignment: .top, spacing: 16) { board; Divider(); inspector }
                } else {
                    tools
                }
            }.disabled(busy)
        }
    }

    var body: some View {
        let refresh = WorkflowLibraryRefresh(session: session, revision: libraryRefresh)
        VStack(alignment: .leading) {
            if libraryVisible { libraryPane }
            else { editor }
            HStack {
                if busy { ProgressView().controlSize(.small) }
                if failed && !output.isEmpty {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    ScrollView {
                        Text(verbatim: output).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 100)
                    Button(ui("Copy")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(output, forType: .string)
                    }
                    Button(ui("Dismiss")) { failed = false; output = "" }
                } else {
                    Text(output).textSelection(.enabled)
                }
                Spacer()
                Button(ui("Close")) {
                    if workflowDirty { libraryPrompt = .close } else { dismiss() }
                }.keyboardShortcut(.cancelAction).disabled(busy)
            }
        }
        .padding(20).frame(minWidth: 1000, minHeight: 680)
        .interactiveDismissDisabled(busy || workflowDirty)
        .alert(libraryPrompt?.title ?? "", isPresented: Binding(get: { libraryPrompt != nil }, set: {
            if !$0 { libraryPrompt = nil }
        }), presenting: libraryPrompt) { prompt in
            workflowPromptButtons(prompt)
        } message: { prompt in
            workflowPromptMessage(prompt)
        }
        .onReceive(store.$catalog.removeDuplicates()) { if catalog != $0 { catalog = $0 } }
        .onReceive(store.$session.removeDuplicates()) { if session != $0 { session = $0 } }
        .onChange(of: project) { _, _ in resetProject() }
        .onChange(of: session) { _, current in
            if current == nil { libraryLoading = false }
            resetProject()
        }
        .task(id: refresh) { await loadLibrary(refresh) }
        .task(id: session) {
            memberListings.rows = [:]
            guard let session else { return }
            do {
                let rows: [String: ModelDiscovery] = try await store.engine.call("modelOptions", session: session)
                if !Task.isCancelled && store.session == session {
                    memberListings.rows.merge(rows) { current, _ in current }
                }
            } catch {
                if !Task.isCancelled && store.session == session && output.isEmpty {
                    failed = true
                    output = uiMessage(error.localizedDescription)
                }
            }
        }
        .onChange(of: tab) { _, next in
            delivery = nil
            if next != "Policy" && anyProject { project = "" }
        }
        .onChange(of: readyWorkflow?.anyProjectSelection) { _, selector in
            if anyProject && selector != project { project = "" }
        }
        .onChange(of: nodes.flatMap(\.alternatives), initial: true) { _, ids in
            InterfaceSettings.shared.assignWorkflowColors(to: ids)
        }
        .onDisappear { InterfaceSettings.shared.assignWorkflowColors(to: []) }
        .onChange(of: policy) { _, _ in inspection = nil; simulation = nil }
        .onChange(of: document.value.graph) { _, graph in
            simulation = nil; inspection = nil
            let ids = Set(graph.nodes.map(\.id))
            accepted = accepted.filter(ids.contains)
            choices = document.value.validChoices(choices)
        }
    }
}
