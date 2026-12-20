import AppKit
import SwiftUI

struct WorkflowView: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State var document = WorkflowHistory()
    @State var project = ""
    @State var selected = ""
    @State var rename = ""
    @State var source = ""
    @State var replacing: String?
    @State var pointer: CGPoint?
    @State var zoom: CGFloat = 1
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
    var targets: [String] { store.catalog.targets.keys.sorted() }
    var step: WorkflowStep? { nodes.first { $0.id == selected } }

    private func select(_ id: String) {
        selected = id
        rename = id
    }

    func routeModel(_ key: String) -> String {
        let base = store.catalog.targets[key]?.model ?? "unbound"
        let routes = policy.routes.compactMap { store.catalog.routes[$0] }.filter { $0.members.contains(key) }
        let ids = routes.map { $0.member_models[key] ?? base }
        return ids.isEmpty ? base : Set(ids).sorted().joined(separator: " / ")
    }

    func label(_ key: String, node: WorkflowStep? = nil) -> String {
        guard let t = store.catalog.targets[key] else { return "\(key) · unbound" }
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
                    output = "\(info.count) nodes · choose local integrations"
                case "load", "demo", "transfer":
                    let decoded = try decoder.decode(WorkflowDocument.self, from: data)
                    document.edit { $0 = decoded }
                    select(nodes.first?.id ?? "")
                    zoom = 0.8
                    tab = "Graph"
                    accepted = []; choices = [:]
                    output = action == "transfer" ? "Fill in outcomes, acceptance criteria and patch paths." : "Opened " + decoded.graph.id
                case "instructions":
                    let info = try decoder.decode([String: String].self, from: data)
                    instructions = (info["skill"] ?? "") + (info["fragment"] ?? "")
                case "attach", "detach", "install", "uninstall":
                    output = "Updated local Codex instructions. Restart Codex."
                case "export":
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                    output = "Copied portable template."
                case "check", "structure":
                    simulation = try decoder.decode(WorkflowSimulation.self, from: data)
                    output = simulation?.notice ?? "Valid against the approved policy · no workers started"
                case "delivery-panel":
                    delivery = try decoder.decode(DeliverySummary.self, from: data)
                    output = "Checked locally"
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
                    output = action == "save" ? "Saved locally" : "Updated locally"
                }
            } catch {
                if action == "delivery-panel" { delivery = nil }
                output = error.localizedDescription
            }
        }
    }

    private func connect(_ id: String) {
        guard !source.isEmpty && id != source else { return }
        document.edit { $0.link(source, to: id, replacing: replacing) }
        source = ""
        replacing = nil
        select(id)
    }

    private func card(_ node: WorkflowStep) -> some View {
        let p = document.value.point(node.id)
        return HStack {
            Button { connect(node.id) } label: {
                Circle().fill(Color.accentColor).frame(width: 14, height: 14)
            }.buttonStyle(.plain).accessibilityLabel("Connect to " + node.id)
            VStack(alignment: .leading, spacing: 2) {
                Text(node.id).bold().lineLimit(1)
                Text(node.outcome).lineLimit(1)
                Text(node.phase + " · " + node.owners.joined(separator: " / ")).lineLimit(1).foregroundStyle(.secondary)
                if let models = node.models {
                    Text(verbatim: node.alternatives.compactMap { models[$0] }.joined(separator: " / "))
                        .font(.caption.monospaced()).lineLimit(1).truncationMode(.middle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .onTapGesture { select(node.id) }
            .gesture(DragGesture(coordinateSpace: .named("workflow-board")).onEnded { v in
                document.edit {
                    $0.layout[node.id] = [max(8, Int(p.x + v.translation.width)),
                                          max(8, Int(p.y + v.translation.height))]
                }
            })
            Circle().fill(Color.accentColor).frame(width: 14, height: 14)
                .accessibilityLabel("Connect from " + node.id)
                .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .named("workflow-board"))
                    .onChanged { event in
                        if source != node.id { replacing = nil }
                        source = node.id
                        pointer = event.location
                    }.onEnded { event in
                        pointer = nil
                        if let target = nodes.first(where: { n in
                            let b = document.value.point(n.id)
                            return abs(b.x + 7 - event.location.x) < 22 && abs(b.y + 42 - event.location.y) < 22
                        }) { connect(target.id) }
                    })
        }
        .frame(width: 198, height: 84)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(selected == node.id ? Color.accentColor : Color.secondary.opacity(0.35)).allowsHitTesting(false))
        .position(x: p.x + 99, y: p.y + 42)
    }

    private var board: some View {
        let width = (nodes.map { document.value.point($0.id).x }.max() ?? 0) + 225
        let height = (nodes.map { document.value.point($0.id).y }.max() ?? 0) + 108
        return GeometryReader { frame in
            VStack {
                HStack {
                    Button("+ Node") {
                        let new = WorkflowStep(id: "task-" + UUID().uuidString.lowercased().prefix(8), outcome: "", acceptance: "")
                        document.edit { $0.graph.nodes.append(new) }
                        select(new.id)
                    }
                    Button("Undo") { document.undo(); select(nodes.first?.id ?? "") }.disabled(document.past.isEmpty)
                    Button("Redo") { document.redo(); select(nodes.first?.id ?? "") }.disabled(document.future.isEmpty)
                    Button("Reset") { document.edit { $0.layout = [:] } }
                    Button("−") { zoom = max(0.05, zoom / 1.2) }
                    Button("+") { zoom = min(3, zoom * 1.2) }
                    Button("Fit") { zoom = min(frame.size.width / width, (frame.size.height - 70) / height, 1) }
                }
                Text(source.isEmpty ? "Connect right port to left port" : "Choose destination for " + source)
                    .foregroundStyle(.secondary)
                ScrollView([.horizontal, .vertical]) {
                    ZStack(alignment: .topLeading) {
                        Canvas { context, _ in
                            var lines = Path()
                            for n in nodes {
                                for key in n.requires {
                                    let a = document.value.point(key)
                                    let b = document.value.point(n.id)
                                    lines.move(to: CGPoint(x: a.x + 191, y: a.y + 42))
                                    lines.addCurve(to: CGPoint(x: b.x + 7, y: b.y + 42),
                                                   control1: CGPoint(x: a.x + 260, y: a.y + 42),
                                                   control2: CGPoint(x: b.x - 60, y: b.y + 42))
                                    lines.move(to: CGPoint(x: b.x - 9, y: b.y + 36))
                                    lines.addLine(to: CGPoint(x: b.x, y: b.y + 42))
                                    lines.addLine(to: CGPoint(x: b.x - 9, y: b.y + 48))
                                }
                            }
                            if let pointer {
                                let a = document.value.point(source)
                                lines.move(to: CGPoint(x: a.x + 191, y: a.y + 42))
                                lines.addLine(to: pointer)
                            }
                            context.stroke(lines, with: .color(.accentColor), lineWidth: 2)
                        }
                        ForEach(nodes) { node in card(node) }
                    }
                    .frame(width: width, height: height)
                    .coordinateSpace(name: "workflow-board")
                    .scaleEffect(zoom, anchor: .topLeading)
                    .frame(width: width * zoom, height: height * zoom, alignment: .topLeading)
                }
            }
        }
    }

    private func change(_ update: (inout WorkflowStep) -> Void) {
        guard var node = step else { return }
        update(&node)
        node.reconcileAlternatives()
        if node.phase != "review" || !node.requires.contains(node.reviews ?? "") { node.reviews = nil }
        document.edit { $0.replace(selected, with: node) }
    }

    private func field<T>(_ path: WritableKeyPath<WorkflowStep, T>, _ fallback: T) -> Binding<T> {
        Binding(get: { step?[keyPath: path] ?? fallback }, set: { v in change { $0[keyPath: path] = v } })
    }

    private func paths(_ path: WritableKeyPath<WorkflowStep, [String]>) -> Binding<String> {
        Binding(get: { step?[keyPath: path].joined(separator: ",") ?? "" }, set: { v in
            change { $0[keyPath: path] = v.isEmpty ? [] : v.components(separatedBy: ",") }
        })
    }

    @ViewBuilder private func alternatives(_ node: WorkflowStep) -> some View {
        Section("Integrations · pick a model to add an alternative") {
            ForEach(Array(Set(targets + node.alternatives)).sorted(), id: \.self) { key in
                let included = node.alternatives.contains(key)
                let fallback = policy.targets[key]?.model.map { "Use policy · " + $0 } ?? "Use route · " + routeModel(key)
                VStack(alignment: .leading) {
                    Toggle((store.catalog.targets[key]?.name ?? "Unbound") + " · " + key,
                           isOn: Binding(get: { included }, set: { on in
                        change { n in
                            if on { n.chooseModel("", for: key) }
                            else { n.alternatives.removeAll { $0 == key } }
                        }
                    }))
                    if store.catalog.targets[key] != nil {
                        quotaLabel(key)
                        InlineModels(choices: listings[key]?.choices ?? [], selected: node.models?[key] ?? "",
                                     inheritLabel: fallback, included: included) { id in
                            change { $0.chooseModel(id, for: key) }
                        }
                    }
                }
            }
            if node.owners.contains("route") { effort(field(\.effort, "inherit"), field(\.levels, [])) }
        }
    }

    private var side: some View {
        Form {
            TextField("Template ID", text: Binding(get: { document.value.graph.id }, set: { v in
                document.edit { $0.graph.id = v }
            }))
            Picker("Node", selection: Binding(get: { selected }, set: select)) {
                Text("Choose…").tag("")
                ForEach(nodes) { Text($0.id).tag($0.id) }
            }
            if let node = step {
                HStack {
                    TextField("ID", text: $rename)
                    Button("Rename") {
                        guard !nodes.contains(where: { $0.id == rename }),
                              rename.range(of: "^[a-z][a-z0-9-]{0,39}$", options: .regularExpression) != nil
                        else { output = "Choose a unique lowercase ID."; return }
                        change { $0.id = rename }
                        select(rename)
                    }.disabled(rename == selected)
                    Button("Remove", role: .destructive) {
                        document.edit { $0.replace(selected, with: nil) }
                        select(nodes.first?.id ?? "")
                    }
                }
                Picker("Phase", selection: field(\.phase, "investigate")) {
                    ForEach(phases, id: \.self) { Text($0) }
                }
                TextField("Expected result", text: field(\.outcome, ""), axis: .vertical)
                TextField("Acceptance criteria", text: field(\.acceptance, ""), axis: .vertical)
                Toggle("Optional", isOn: field(\.optional, false))
                Section("Allowed owners") {
                    checks(["self", "native", "route"], field(\.owners, []))
                }
                alternatives(node)
                Section("Requires accepted results") {
                    checks(nodes.map(\.id).filter { $0 != selected }, field(\.requires, []))
                    if node.phase == "review" {
                        Picker("Review of", selection: Binding(get: { step?.reviews ?? "" }, set: { id in
                            change { n in
                                n.reviews = id
                                if !id.isEmpty && !n.requires.contains(id) { n.requires.append(id) }
                            }
                        })) {
                            Text("Choose…").tag("")
                            ForEach(nodes.filter { $0.id != selected }) { Text($0.id).tag($0.id) }
                        }
                    }
                    ForEach(node.requires, id: \.self) { key in
                        HStack {
                            Text(key + " → " + selected)
                            Button("Reconnect") { source = key; replacing = selected }
                            Button("Delete") { document.edit { $0.link(key, to: nil, replacing: selected) } }
                        }
                    }
                }
                Section("Relative paths separated by commas") {
                    TextField("Read hints", text: paths(\.reads))
                    if node.phase == "implement" || !node.writes.isEmpty {
                        TextField("Patch paths", text: paths(\.writes))
                    }
                }
            }
        }.formStyle(.grouped).frame(width: 380)
    }

    var body: some View {
        VStack(alignment: .leading) {
            HStack {
                Picker("Project", selection: $project) {
                    Text("Choose a root").tag("")
                    ForEach(store.catalog.projects.keys.sorted(), id: \.self) { Text($0) }
                }.onChange(of: project) { _, _ in
                    delivery = nil
                    document = WorkflowHistory()
                    select("")
                    tab = "Graph"; source = ""; replacing = nil; overview = nil; inspection = nil
                    proposal = nil; recipient = ""; template = ""; accepted = []; choices = [:]
                    first = ""; second = ""; confirm = ""; output = ""
                    if !project.isEmpty { request("overview") }
                }
                Button("Android demo") { request("demo") }
                Button("Open") { request("load") }.disabled(project.isEmpty)
                Button("Save") { request("save") }.disabled(project.isEmpty)
                Button("Close") { dismiss() }
            }
            Picker("Workflow", selection: $tab) {
                ForEach(["Graph", "Check plan", "Policy", "Runs", "Recipes", "Transfer", "Host"], id: \.self) { Text($0) }
            }.pickerStyle(.segmented).labelsHidden()
            Text("Workers read the full filtered tree including untracked files. Paths limit patches only. Shared ChatGPT quota for Codex login. Native by host instruction.")
                .foregroundStyle(.secondary)
            if tab == "Graph" {
                HStack { board; side }
            } else {
                tools
            }
            Text(output).textSelection(.enabled).lineLimit(4)
        }
        .padding(20).frame(minWidth: 1000, minHeight: 680).disabled(busy)
        .task(id: store.session) {
            do { listings = try await store.engine.call("modelOptions", session: store.session) }
            catch { output = error.localizedDescription }
        }
        .onChange(of: tab) { _, _ in delivery = nil }
        .onChange(of: policy) { _, _ in inspection = nil }
        .onChange(of: document.value.graph) { _, graph in
            simulation = nil; inspection = nil
            let ids = graph.nodes.map(\.id)
            accepted = accepted.filter(ids.contains)
            choices = choices.filter { ids.contains($0.key) }
        }
    }
}
