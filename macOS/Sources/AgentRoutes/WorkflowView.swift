import AppKit
import Combine
import SwiftUI

@MainActor struct WorkflowView: View {
    // Activity publishes every second. Only catalog and session changes matter here.
    let store: Store
    @State var session: UUID?
    @State var catalog = Catalog()
    @State var section = 0
    @Environment(\.dismiss) private var dismiss
    @State var document = WorkflowHistory()
    @State var project = ""
    @State var selected = ""
    @State var rename = ""
    @State var source = ""
    @State var replacing: String?
    @State var opened = 0
    @State var boardControls = BoardControls()
    @State var tab = "Graph"
    @State var output = ""
    @State var busy = false
    @State var overview: WorkflowOverview?
    @State var delivery: DeliverySummary?
    @State var policy = WorkflowPolicy()
    @State var listings = [String: ModelDiscovery]()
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

    func select(_ id: String) {
        if selected != id { source = ""; replacing = nil }
        selected = id
        rename = id
    }

    func routeModel(_ key: String) -> String {
        let base = catalog.targets[key]?.model ?? ui("Unbound")
        let routes = policy.routes.compactMap { catalog.routes[$0] }.filter { $0.members.contains(key) }
        let ids = routes.map { $0.member_models[key] ?? base }
        return ids.isEmpty ? base : Set(ids).sorted().joined(separator: " / ")
    }

    func label(_ key: String, node: WorkflowStep? = nil) -> String {
        guard let t = catalog.targets[key] else { return key + " · " + ui("Unbound") }
        let model = node?.models?[key] ?? policy.targets[key]?.model ?? routeModel(key)
        return "\(key) · \(model) / \(t.kind)"
    }

    private func send(_ action: String, _ body: [String: Any]) async throws -> String {
        let payload = String(decoding: try JSONSerialization.data(withJSONObject: body), as: UTF8.self)
        return try await store.engine.call("coordinate", [
            "project": project, "operation": action, "payload": payload
        ], session: store.session)
    }

    private func loadOverview(reset: Bool) async throws {
        if project.isEmpty { return }
        let text = try await send("overview", [:])
        let updated = try JSONDecoder().decode(WorkflowOverview.self, from: Data(text.utf8))
        delivery = nil
        overview = updated
        if reset { policy = updated.policy }
        inspection = nil
    }

    func request(_ action: String, _ body: [String: Any] = [:]) {
        guard !busy else { return }
        busy = true
        output = ""
        Task { @MainActor in
            defer { busy = false }
            do {
                let encoder = JSONEncoder()
                var args = body
                if ["check", "structure", "save", "export", "review-policy", "confirm-policy"].contains(action) {
                    args["graph"] = try JSONSerialization.jsonObject(with: encoder.encode(document.value.graph))
                }
                if action == "save" { args["layout"] = document.value.layout }
                if action.hasSuffix("-policy") {
                    args["policy"] = try JSONSerialization.jsonObject(with: encoder.encode(policy))
                    args["stamp"] = inspection?.stamp
                }
                if action == "overview" {
                    try await loadOverview(reset: true)
                    return
                }
                let text = try await send(action, args)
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
                case "load", "demo", "transfer":
                    let decoded = try decoder.decode(WorkflowDocument.self, from: data)
                    document.edit { $0 = decoded }
                    select(nodes.first?.id ?? "")
                    section = 0
                    source = ""; replacing = nil
                    opened += 1
                    tab = "Graph"
                    accepted = []; choices = [:]
                    output = action == "transfer" ? ui("Fill in outcomes, acceptance criteria and patch paths.") : ui("Opened") + " " + decoded.graph.id
                case "instructions":
                    let info = try decoder.decode([String: String].self, from: data)
                    instructions = (info["skill"] ?? "") + (info["fragment"] ?? "")
                case "attach", "detach", "install", "uninstall":
                    output = ui("Updated local Codex instructions. Restart Codex.")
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
                case "quota-refresh":
                    let result = try decoder.decode(WorkflowQuota.self, from: data)
                    try await loadOverview(reset: false)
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
                    try await loadOverview(reset: ["confirm-policy", "pause", "resume", "revoke"].contains(action))
                    output = ui(action == "save" ? "Saved locally" : "Updated locally")
                }
            } catch {
                if action == "delivery-panel" { delivery = nil }
                output = error.localizedDescription
            }
        }
    }

    private var board: some View {
        WorkflowBoard(document: $document, selected: $selected, rename: $rename, source: $source,
                      replacing: $replacing, section: $section, opened: opened, controls: boardControls)
    }

    var body: some View {
        VStack(alignment: .leading) {
            HStack {
                Picker(ui("Project"), selection: $project) {
                    Text(ui("Choose a root")).tag("")
                    ForEach(catalog.projects.keys.sorted(), id: \.self) { Text($0) }
                }.onChange(of: project) { _, _ in
                    delivery = nil
                    document = WorkflowHistory()
                    opened += 1
                    select("")
                    tab = "Graph"; section = 0; source = ""; replacing = nil; overview = nil; inspection = nil
                    proposal = nil; recipient = ""; template = ""; accepted = []; choices = [:]
                    first = ""; second = ""; confirm = ""; output = ""
                    if !project.isEmpty { request("overview") }
                }
                Text(ui("Template ID")).foregroundStyle(.secondary)
                TextField(ui("Template ID"), text: Binding(get: { document.value.graph.id }, set: { v in
                    document.edit { $0.graph.id = v }
                })).frame(width: 128)
                Button(ui("Android demo")) { request("demo") }
                Button(ui("Open")) { request("load") }.disabled(project.isEmpty)
                Button(ui("Save")) { request("save") }.disabled(project.isEmpty)
                Button(ui("Close")) { dismiss() }
            }
            Picker(ui("Workflow"), selection: $tab) {
                ForEach(["Graph", "Check plan", "Policy", "Runs", "Recipes", "Transfer", "Host"], id: \.self) { Text(ui($0)).tag($0) }
            }.pickerStyle(.segmented).labelsHidden()
            Text(ui("Workers read the full filtered tree including untracked files. Paths limit patches only. Shared ChatGPT quota for Codex login. Native by host instruction."))
                .foregroundStyle(.secondary)
            if tab == "Graph" {
                HStack(alignment: .top, spacing: 16) { board; Divider(); inspector }
            } else {
                tools
            }
            Text(output).textSelection(.enabled).lineLimit(4)
        }
        .padding(20).frame(minWidth: 1000, minHeight: 680).disabled(busy)
        .onReceive(store.$catalog.removeDuplicates()) { if catalog != $0 { catalog = $0 } }
        .onReceive(store.$session.removeDuplicates()) { if session != $0 { session = $0 } }
        .task(id: session) {
            guard let session else { return }
            do {
                let rows: [String: ModelDiscovery] = try await store.engine.call("modelOptions", session: session)
                if !Task.isCancelled { listings = rows }
            } catch { if !Task.isCancelled { output = error.localizedDescription } }
        }
        .onChange(of: tab) { _, _ in delivery = nil }
        .onChange(of: nodes.flatMap(\.alternatives), initial: true) { _, ids in
            InterfaceSettings.shared.assignWorkflowColors(to: ids)
        }
        .onDisappear { InterfaceSettings.shared.assignWorkflowColors(to: []) }
        .onChange(of: policy) { _, _ in inspection = nil }
        .onChange(of: document.value.graph) { _, graph in
            simulation = nil; inspection = nil
            let ids = Set(graph.nodes.map(\.id))
            accepted = accepted.filter(ids.contains)
            choices = document.value.validChoices(choices)
        }
    }
}
