import AppKit
import ServiceManagement
import SwiftUI

extension Integration {
    var clientDescription: String {
        switch kind {
        case "agy": return "Antigravity · ACP · " + ui(antigravityLogin.rawValue)
        case "hermes": return usesCodex ? "Hermes · " + ui("Codex login") : "Hermes · " + ui("Profile") + " " + profile
        default: return Self.label(kind)
        }
    }

    enum AntigravityLogin: String {
        case google = "Google login (agy)"
        case geminiAPIKey = "Gemini API key"

        var quotaSource: String {
            switch self {
            case .google: return "Google account quota"
            case .geminiAPIKey: return "Gemini API quota and billing"
            }
        }
    }

    var antigravityLogin: AntigravityLogin {
        get { google_login == true ? .google : .geminiAPIKey }
        set { google_login = newValue == .google }
    }
}

private struct Edit: Identifiable {
    let id = UUID()
    let original: String?
}

private enum PresetFlow: String, Identifiable {
    case importing, exporting
    var id: Self { self }
}

struct Library: View {
    @ObservedObject var store: Store
    @State private var edit: Edit?
    @State private var install: Host?
    @State private var connection: Edit?
    @State private var preset: PresetFlow?
    @State private var bulkAccess = false
    @State private var workflow = false
    @State private var modelLists = [String: ModelDiscovery]()

    private func loadModelLists() async {
        guard store.page == .targets, let session = store.session else { return }
        let rows: [String: ModelDiscovery]? = try? await store.engine.call("modelOptions", session: session)
        if store.session == session { modelLists = rows ?? [:] }
    }

    private var installTitle: String {
        ui("Install Agent Routes in") + " " + (install?.name ?? "") + "?"
    }

    private func memberSummary(_ route: Route) -> String {
        return route.members.map { id -> String in
            let name = store.catalog.targets[id]?.name ?? id
            let model = route.member_models[id] ?? store.catalog.targets[id]?.model ?? ""
            if route.review_mode == "specialized", let role = route.review_roles[id] {
                return "\(name) (\(ui(role.capitalized))) · \(model)"
            }
            return name + " · " + model
        }.joined(separator: "  →  ")
    }

    @ViewBuilder private var routesSection: some View {
        Section(ui("Explicit route commands")) {
            ForEach(store.catalog.routes.keys.sorted(), id: \.self) { key in
                if let route = store.catalog.routes[key] {
                    let members = memberSummary(route)
                    let review = [ui("Review"), uiLabel(route.review_policy), uiLabel(route.review_mode)].joined(separator: " · ")
                    let limit = ui("Concurrent worker limit") + " · \(route.limit.formatted())"
                    let status = route.enabled ? limit : ui("Disabled") + " · " + limit
                    card(key, route.name, "$" + key, [status, review, members].joined(separator: "\n"))
                }
            }
            Button(ui("Sync Route Skills")) { store.perform("sync") }
            Button(ui("Workflows")) { workflow = true }
        }
        Text(ui("Enabled routes create explicit commands in ~/.agents/skills. Refresh your host session after changing a command.")).foregroundStyle(.secondary)
        Section(ui("Portable presets")) {
            HStack {
                Button(ui("Import Preset…")) { preset = .importing }
                Button(ui("Export Preset…")) { preset = .exporting }.disabled(store.catalog.routes.isEmpty)
            }.buttonStyle(.bordered)
        }
    }

    @ViewBuilder private var integrationsSection: some View {
        Section(ui("Worker clients")) {
            ForEach(store.catalog.targets.keys.sorted(), id: \.self) { key in
                if let target = store.catalog.targets[key] {
                    let label = target.clientDescription + ui(target.networkLabel)
                    let effort = Integration.Phase.allCases.map { phase in
                        "\(ui(phase.label)) · \(uiLabel(target.effectiveEffort(for: phase)))"
                    }.joined(separator: "  ·  ")
                    card(key, target.name, key, label + "  ·  " + target.model + "\n" + effort)
                }
            }
        }
        Text(ui("The host plans and checks the work. Integrations are the worker clients that run the assigned tasks, even when they use the same client as the host. Install the worker CLI separately."))
            .foregroundStyle(.secondary)
    }

    @ViewBuilder private var projectsSection: some View {
        Section(ui("Permitted repositories")) {
            Button(ui("Bulk Access…")) { bulkAccess = true }
            if store.catalog.projects.isEmpty {
                ContentUnavailableView(ui("No projects yet"), systemImage: "folder.badge.plus",
                                       description: Text(ui("Choose the exact root of a Git repository.")))
            }
            ForEach(store.catalog.projects.keys.sorted(), id: \.self) { key in
                let count = (store.catalog.access[key]?.count ?? 0) + (store.catalog.projects[key] == true ? 1 : 0)
                let access = count == 0 ? ui("Default") : ui("Extra permissions") + " · \(count)"
                let label = store.catalog.policies[key] == nil ? access : ui("Restricted")
                card(key, URL(fileURLWithPath: key).lastPathComponent, "", key, label)
            }
        }
        Text(ui("Project grants control which hosts can coordinate and which workers may receive a repository snapshot. Installing MCP connects the host. Project access is a separate choice."))
            .foregroundStyle(.secondary)
        Text(ui("By default, Codex can coordinate and Hermes can use custom providers. Edit a project to restrict access or preview a route.")).foregroundStyle(.secondary)
    }

    @ViewBuilder private var hostsSection: some View {
        Section(ui("Local configuration")) {
            ForEach(store.hosts) { host in
                HStack(spacing: 16) {
                    Image(systemName: host.state == "installed" ? "checkmark.circle.fill" : "cable.connector")
                        .font(.title2).foregroundStyle(host.state == "installed" ? Color.green : .secondary)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(host.name).font(.headline)
                        Text(host.path).font(.callout.monospaced()).textSelection(.enabled)
                        Text(host.message).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if host.state == "available" {
                        Button(ui("Install MCP…")) { install = host }
                    } else { Text(ui(host.state.capitalized)).foregroundStyle(.secondary) }
                }.padding(.vertical, 6)
            }
        }
        Text(ui("Installation adds one server entry pointing to this app. Keep the app in its current location. Grant project access separately.")).foregroundStyle(.secondary)
        Text(Engine.cli.path).font(.caption.monospaced()).textSelection(.enabled)
    }

    var body: some View {
        Form {
            switch store.page {
            case .routes:
                routesSection
            case .targets:
                integrationsSection
            case .projects:
                projectsSection
            case .hosts:
                hostsSection
            default: EmptyView()
            }
        }
        .formStyle(.grouped)
        .toolbar {
            if store.page == .hosts {
                Button(ui("Refresh"), systemImage: "arrow.clockwise") { Task { await store.load() } }
            } else {
                Button(ui("Add " + singular), systemImage: "plus") { edit = Edit(original: nil) }.keyboardShortcut("n")
            }
        }
        .sheet(item: $connection) { entry in
            if let key = entry.original {
                ConnectionView(store: store, key: key)
            }
        }
        .task(id: store.page) { await loadModelLists() }
        .onChange(of: store.session) { _, _ in Task { await loadModelLists() } }
        .sheet(item: $edit, onDismiss: { Task { await loadModelLists() } }) { entry in
            Editor(store: store, original: entry.original, label: singular)
        }
        .sheet(isPresented: $bulkAccess) { BulkGrants(store: store) }
        .sheet(isPresented: $workflow) { WorkflowView(store: store) }
        .sheet(item: $preset) { flow in
            switch flow {
            case .importing: PresetImport(store: store)
            case .exporting: PresetExport(store: store)
            }
        }
        .alert(installTitle, isPresented: Binding(
            get: { install != nil }, set: { if !$0 { install = nil } }
        ), presenting: install) { host in
            Button(ui("Cancel"), role: .cancel) {}
            Button(ui("Install MCP")) { store.perform("install", ["host": host.id]) }
        } message: { host in Text(ui("This will update") + " \(host.path).") }
    }

    var singular: String {
        switch store.page {
        case .routes: return "Route"
        case .targets: return "Integration"
        default: return "Project"
        }
    }

    func card(_ key: String, _ title: String, _ caption: String, _ detail: String, _ status: String? = nil) -> some View {
        HStack(spacing: 14) {
            Image(systemName: store.page.symbol).foregroundStyle(Color.accentColor).font(.title2).frame(width: 26)
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(title).font(.headline)
                    Text(caption).font(.callout.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                }
                Text(detail).foregroundStyle(.secondary).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: store.page == .routes)
                if store.page == .targets, let rows = modelLists[key]?.choices {
                    let ids = rows.map(\.id).filter { $0 != store.catalog.targets[key]?.model }
                    if !ids.isEmpty {
                        Text(verbatim: ids.joined(separator: "  ·  ")).font(.caption.monospaced())
                            .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            Spacer()
            if let status { Text(status).font(.callout).foregroundStyle(.secondary) }
            if store.page == .targets && store.catalog.targets[key]?.kind == "agy" {
                Button(ui("Test connection…")) { connection = Edit(original: key) }
                    .accessibilityLabel(ui("Test connection for") + " " + title)
            }
            Button(ui("Edit…")) { edit = Edit(original: key) }
        }.padding(.vertical, 6)
    }
}

private struct Grants: Encodable {
    var allow = false
    var access = [String]()
    var policy: ProjectPolicy?
    enum CodingKeys: CodingKey { case allow, access, policy }
    func encode(to encoder: Encoder) throws {
        var fields = encoder.container(keyedBy: CodingKeys.self)
        try fields.encode(allow, forKey: .allow)
        try fields.encode(access, forKey: .access)
        try fields.encode(policy, forKey: .policy) // Explicit null restores legacy access.
    }
}

private let hostIDs = ["codex", "agy", "opencode", "zcode"]

private struct Recipient: Decodable {
    let label, fingerprint, issue: String
}

private struct Plan: Decodable {
    let allowed: Bool
    let summary: String
}

private struct RoutePreview: View {
    @ObservedObject var store: Store
    let project: String
    @State private var route = ""
    @State private var host = "codex"
    @State private var phase = "implement"
    @State private var plan: Plan?
    @State private var loading = false
    var body: some View {
        Section(ui("Route preview · saved permissions")) {
            Text(ui("Checks a sample assignment using saved permissions. It does not create a snapshot, verify login, or check or reserve quota."))
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Group {
                Picker(ui("Route"), selection: $route) {
                    Text(ui("Choose a route")).tag("")
                    ForEach(store.catalog.routes.keys.sorted(), id: \.self) { Text("$" + $0) }
                }
                Picker(ui("Host"), selection: $host) {
                    ForEach(hostIDs, id: \.self) { Text(Integration.label($0)) }
                }
                Picker(ui("Phase"), selection: $phase) {
                    ForEach(["implement", "investigate", "review"], id: \.self) { Text(uiLabel($0)).tag($0) }
                }
                Button(ui("Check Route")) {
                    loading = true
                    Task {
                        defer { loading = false }
                        do {
                            let args = ["project": project, "route": route, "host": host, "phase": phase]
                            plan = try await store.engine.call("preview", args)
                        } catch { plan = Plan(allowed: false, summary: error.localizedDescription) }
                    }
                }.disabled(route.isEmpty)
            }.disabled(loading).onChange(of: [route, host, phase]) { plan = nil }
            if let plan {
                Text(ui(plan.allowed ? "Local checks passed" : "Blocked")).font(.headline)
                Text(plan.summary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
    }
}

@MainActor
private struct Editor: View {
    @ObservedObject var store: Store
    let original: String?
    let label: String
    @Environment(\.dismiss) private var dismiss
    @State private var key = ""
    @State private var route = Route()
    @State private var workerLimitText = String(Route.defaultWorkerLimit)
    @State private var target = Integration()
    @State private var customProxy = ""
    @State private var models = ModelPickerState()
    @State private var listings = [String: ModelDiscovery]()
    @State private var modelRevision = UUID()
    @State private var project = Grants()
    @State private var recipients = [String: Recipient]()
    @State private var loadedRecipients = false
    @State private var draftSession: UUID?
    @State private var baseline: Catalog?
    @State private var issue: String?
    @State private var removing = false
    @State private var busy = false

    var body: some View {
        let lookup = modelLookup
        VStack(spacing: 0) {
            Text(ui((original == nil ? "New " : "Edit ") + label)).font(.title2.bold()).padding(.top, 22)
            Form {
                if store.page != .projects {
                    Section {
                        TextField(ui(label + " ID"), text: $key)
                        if let original, original != key {
                            Text(store.page == .routes ? ui("The command will change from") + " $\(original) " + ui("to") + " $\(key)." : ui("All routes using this integration will be updated.")).foregroundStyle(.secondary)
                        }
                    }
                }
                switch store.page {
                case .routes: routeFields
                case .targets: integrationFields
                default: projectFields
                }
            }.formStyle(.grouped).disabled(busy)
            if let issue { Text(issue).foregroundStyle(.red).padding(.horizontal).textSelection(.enabled) }
            HStack {
                if original != nil {
                    Button(ui("Remove…"), role: .destructive) { removing = true }
                        .disabled(!store.loaded)
                        .confirmationDialog(ui("Remove this \(label.lowercased())?"), isPresented: $removing) {
                            Button(ui("Remove"), role: .destructive) { save(remove: true) }
                        }
                }
                Spacer()
                Button(ui("Cancel")) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(ui("Save")) { save() }.keyboardShortcut(.defaultAction)
                    .disabled(!canSave)
            }.disabled(busy).padding(20)
        }
        .frame(minWidth: 350, idealWidth: 530, maxWidth: 530, minHeight: 420, idealHeight: 565, maxHeight: 565)
        .interactiveDismissDisabled(busy)
        .onAppear {
            draftSession = store.session
            baseline = store.catalog
            guard let original else { return }
            key = original
            route = store.catalog.routes[key] ?? Route()
            workerLimitText = String(route.limit)
            target = store.catalog.targets[key] ?? Integration()
            if target.proxyMode == "custom" { customProxy = target.proxy }
            project = Grants(allow: store.catalog.projects[key] ?? false, access: store.catalog.access[key] ?? [],
                             policy: store.catalog.policies[key])
        }
        .onDisappear { invalidateModels() }
        .task(id: lookup) {
            guard let lookup, modelLookup == lookup, !Task.isCancelled else { return }
            let request = models.begin(lookup, refresh: false)
            await readModels(request)
        }
        .task {
            if store.page == .routes {
                do { listings = try await store.engine.call("modelOptions", session: store.session) }
                catch { issue = error.localizedDescription }
            }
            guard store.page == .projects else { return }
            do {
                recipients = try await store.engine.call("recipients", ["project": original ?? ""])
                loadedRecipients = true
            }
            catch { issue = error.localizedDescription }
        }
    }

    var routeFields: some View {
        Group {
            Section {
                TextField(ui("Display name"), text: $route.name)
                Toggle(ui("Enabled"), isOn: $route.enabled)
                TextField(ui("Concurrent worker limit"), text: $workerLimitText)
                if workerLimit == nil {
                    Text(ui("Enter a whole number from 1 to") + " \(Route.workerLimitRange.upperBound.formatted()).")
                        .foregroundStyle(.red).fixedSize(horizontal: false, vertical: true)
                }
                editorNote("Extra tasks queue until a worker slot opens.")
            }
            Section(ui("Review")) {
                Picker(ui("Policy"), selection: $route.review_policy) {
                    Text(ui("Always")).tag("always")
                    Text(ui("Manual")).tag("manual")
                }
                Text(ui(route.review_policy == "manual"
                     ? "Review runs only when explicitly requested."
                     : "The host launches a separate review after implementation."))
                    .foregroundStyle(.secondary)
                Picker(ui("Mode"), selection: $route.review_mode) {
                    Text(ui("Independent")).tag("independent")
                    Text(ui("Specialized")).tag("specialized")
                }
                Text(ui(route.review_mode == "specialized"
                     ? "Everyone sees the same full diff. Roles add focus without filtering files."
                     : "Everyone reviews the full diff against the same goal."))
                    .foregroundStyle(.secondary)
            }
            routeMembers
            if !route.public_instructions.isEmpty {
                Section(ui("Public instructions · for reference only")) {
                    Text(verbatim: route.public_instructions).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var routeMembers: some View {
        let added = Set(route.members)
        let available = store.catalog.targets.keys.filter { !added.contains($0) }.sorted()
        return Section(ui("Integrations in assignment order")) {
            ForEach(Array(route.members.enumerated()), id: \.element) { index, id in
                let name = store.catalog.targets[id]?.name ?? id
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text("\(index + 1).  \(name)")
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        Button(ui("Move Up"), systemImage: "arrow.up") { route.members.swapAt(index, index - 1) }
                            .disabled(index == 0).help(ui("Move Up") + " · " + name)
                            .accessibilityLabel(ui("Move Up") + " · " + name)
                        Button(ui("Move Down"), systemImage: "arrow.down") { route.members.swapAt(index, index + 1) }
                            .disabled(index + 1 == route.members.count).help(ui("Move Down") + " · " + name)
                            .accessibilityLabel(ui("Move Down") + " · " + name)
                        Button(ui("Remove"), systemImage: "minus.circle") { route.removeMember(id) }
                            .help(ui("Remove") + " · " + name).accessibilityLabel(ui("Remove") + " · " + name)
                    }.labelStyle(.iconOnly).buttonStyle(.borderless)
                    modelRows(for: id, included: true)
                    if route.review_mode == "specialized" {
                        Picker(ui("Review focus"), selection: Binding(
                            get: { route.review_roles[id] ?? "" },
                            set: { route.review_roles[id] = $0.isEmpty ? nil : $0 }
                        )) {
                            Text(ui("General review")).tag("")
                            ForEach(Route.reviewRoleOptions, id: \.self) { role in
                                Text(ui(role.capitalized)).tag(role)
                            }
                        }.accessibilityLabel(ui("Review focus") + " · " + name)
                    }
                    if let integration = store.catalog.targets[id], route.member_models[id] != nil || route.member_effort[id]?.isEmpty == false {
                        routeEffortOverrides(for: id, integration: integration)
                    }
                }
            }
            ForEach(available, id: \.self) { id in
                VStack(alignment: .leading, spacing: 6) {
                    Button("+  \(store.catalog.targets[id]?.name ?? id) (\(id))") { route.addMember(id) }
                    modelRows(for: id, included: false)
                }
            }
        }
    }

    private func modelRows(for id: String, included: Bool) -> some View {
        InlineModels(choices: listings[id]?.choices ?? [], selected: route.member_models[id] ?? "",
                     inheritLabel: ui("From integration") + " · " + (store.catalog.targets[id]?.model ?? id),
                     included: included) { model in
            route.addMember(id)
            route.member_models[id] = model.isEmpty ? nil : model
        }
    }

    private func routeLevels(_ id: String, _ integration: Integration) -> [String] {
        ModelRules.routeLevels(route, member: id, integration: integration, choices: listings[id]?.choices ?? [])
    }

    private func invalidLevels(_ id: String, _ integration: Integration) -> Bool {
        guard route.member_models[id] != nil else { return false }
        let levels = routeLevels(id, integration)
        return Integration.Phase.allCases.contains { phase in
            !levels.contains(route.member_effort[id]?[phase.rawValue] ?? integration.effectiveEffort(for: phase))
        }
    }

    @ViewBuilder private func routeEffortOverrides(for id: String, integration: Integration) -> some View {
        let levels = routeLevels(id, integration)
        if invalidLevels(id, integration) {
            Text(ui("Check phase efforts for this model.") + " " + ui("Supported levels") + " · " + levels.map(uiLabel).joined(separator: ", "))
                .foregroundStyle(.secondary)
        }
        DisclosureGroup(ui("Route effort overrides")) {
            ForEach(Integration.Phase.allCases, id: \.self) { phase in
                let current = route.member_effort[id]?[phase.rawValue]
                Picker(ui(phase.label), selection: Binding(
                    get: { route.member_effort[id]?[phase.rawValue] ?? "" },
                    set: { choice in
                        var overrides = route.member_effort[id] ?? [:]
                        overrides[phase.rawValue] = choice.isEmpty ? nil : choice
                        route.member_effort[id] = overrides.isEmpty ? nil : overrides
                    }
                )) {
                    Text(ui("Use integration effort") + " (\(uiLabel(integration.effectiveEffort(for: phase))))").tag("")
                    if let current, !levels.contains(current) { Text(verbatim: current).tag(current) }
                    ForEach(levels, id: \.self) { Text(uiLabel($0)).tag($0) }
                }
            }
        }
    }

    var integrationFields: some View {
        let state = currentModels
        let levels = ModelRules.allowedLevels(for: target, choice: state.choice(for: target.model))
        return Group {
            Section {
                TextField(ui("Display name"), text: $target.name)
                Picker(ui("Client"), selection: Binding(get: { target.kind }, set: { kind in
                    guard target.kind != kind else { return }
                    target.kind = kind
                    target.proxy = "default"
                    customProxy = ""
                    target.codex_login = false
                    target.google_login = false
                    resetModelForClientChange()
                })) {
                    ForEach(Integration.kinds, id: \.self) { Text(Integration.label($0)).tag($0) }
                }
                if target.kind == "agy" {
                    editorNote("Antigravity runs through the standalone CLI using agy acp.")
                    Picker(ui("Login"), selection: Binding(
                        get: { target.antigravityLogin },
                        set: { login in
                            guard login != target.antigravityLogin else { return }
                            target.antigravityLogin = login
                            invalidateModels(clearID: true)
                        }
                    )) {
                        Text(ui(Integration.AntigravityLogin.google.rawValue)).tag(Integration.AntigravityLogin.google)
                        Text(ui(Integration.AntigravityLogin.geminiAPIKey.rawValue)).tag(Integration.AntigravityLogin.geminiAPIKey)
                    }
                    if target.antigravityLogin == .google {
                        editorNote("Local sign-in files establish credential presence only. Google login is unavailable for restricted projects and worker retries.")
                        editorNote("Run agy login in Terminal. Apple’s security tool can read the encrypted login keychain and request other items subject to macOS access controls.")
                    } else {
                        editorNote("Set GEMINI_API_KEY in the MCP server environment. API charges may apply.")
                    }
                }
                if target.kind == "hermes" {
                    Toggle(ui("Use Codex CLI login"), isOn: Binding(get: { target.usesCodex }, set: { enabled in
                        guard enabled != target.usesCodex else { return }
                        target.codex_login = enabled
                        resetModelForClientChange()
                    }))
                    if !target.usesCodex {
                        TextField(ui("Hermes profile"), text: Binding(get: { target.profile }, set: { profile in
                            guard profile != target.profile else { return }
                            target.profile = profile
                            invalidateModels(clearID: true)
                        })).autocorrectionDisabled()
                        editorNote("Use default for the main Hermes profile, or enter a named profile. The saved model default is model.default in that profile.")
                        if !ModelRules.profileIsValid(target.profile) {
                            editorNote("Use 1–40 lowercase letters, digits or hyphens, starting with a letter.")
                        }
                    }
                }
                if target.kind == "opencode" {
                    editorNote("Use provider/model from a global OpenCode 2 OpenAI-compatible provider. Default effort leaves reasoning settings to the provider.")
                }
                if target.kind == "zai" {
                    editorNote("Use zai-coding-plan/model for a Coding Plan or zai/model for the general API. Both use the model’s default reasoning settings. ZCode login is separate.")
                }
            }
            ModelPicker(kind: target.kind, model: $target.model, savedID: savedModelID,
                        state: state, loading: modelsLoading, canRefresh: modelLookup != nil && !modelsLoading,
                        refresh: refreshModels)
            if let problem = ModelRules.modelIssue(target) { editorNote(problem) }
            reasoningFields(levels: levels)
            if target.supportsProxy { proxyFields }
            if target.kind == "codex" { Text(ui("Codex needs a file-backed login. The worker shell is disabled on Mac.")) }
            if target.codex_login == true {
                Text(ui("Hermes uses a temporary profile. Agent Routes sends model requests to OpenAI using your Codex CLI login. Enable Codex workers in Projects."))
            }
        }
    }

    private var proxyFields: some View {
        Section(ui("Model connection")) {
            Picker(ui("Network"), selection: Binding(get: { target.proxyMode }, set: { mode in
                if mode != target.proxyMode { target.proxy = mode == "custom" ? "" : mode }
            })) {
                Text(ui("Default")).tag("default")
                Text(ui("Direct")).tag("direct")
                Text(ui("Proxy")).tag("custom")
            }.pickerStyle(.segmented)
            if target.proxyMode == "custom" {
                TextField(ui("Local HTTP CONNECT proxy or name"), text: $customProxy,
                          prompt: Text(ui("http://127.0.0.1:8080 or @work"))).autocorrectionDisabled()
                editorNote("Use a local proxy without credentials. A failed connection stops the request. Recheck restricted projects after changes.")
            } else if target.proxyMode == "direct" {
                editorNote("Connect to the configured API or company gateway directly, ignoring proxy variables.")
            } else if target.kind == "hermes" && !target.usesCodex {
                editorNote("OpenAI API follows HTTPS_PROXY and NO_PROXY in the launcher. Custom gateways use a direct connection.")
            } else {
                editorNote("The relay connects directly to the configured provider.")
            }
        }
    }

    private func reasoningFields(levels: [String]) -> some View {
        Section(ui("Reasoning effort")) {
            if levels.isEmpty {
                editorNote("No compatible reasoning effort is listed. Choose another model.")
            } else {
                if !levels.contains(target.effort) {
                    fallbackEffort("Implementation fallback", value: $target.effort, levels: levels)
                }
                if !levels.contains(target.deep) {
                    fallbackEffort("Investigation and review fallback", value: $target.deep, levels: levels)
                }
                ForEach(Integration.Phase.allCases, id: \.self) { phase in
                    phaseEffort(phase, levels: levels)
                }
                let invalid = ModelRules.unsupportedRouteEfforts(in: store.catalog.routes, member: original, levels: levels)
                if !invalid.isEmpty {
                    editorNote("Before saving this integration, update or clear the following effort overrides in Routes. Compatible levels: \(levels.joined(separator: ", ")).")
                    ForEach(invalid, id: \.self) { editorNote($0) }
                }
            }
        }
    }

    private func editorNote(_ text: String) -> some View {
        Text(verbatim: ui(text)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private func fallbackEffort(_ label: String, value: Binding<String>, levels: [String]) -> some View {
        Picker(ui(label), selection: value) {
            Text("\(value.wrappedValue) (" + ui("not supported") + ")").tag(value.wrappedValue)
            ForEach(levels, id: \.self) { Text(uiLabel($0)).tag($0) }
        }
    }

    private func phaseEffort(_ phase: Integration.Phase, levels: [String]) -> some View {
        let fallback = phase == .implement ? target.effort : target.deep
        let override = target.phase_effort[phase.rawValue]
        let fallbackLabel = levels.contains(fallback) ? ui("Use fallback") + " (\(uiLabel(fallback)))" : ui("Fallback") + " (\(fallback), " + ui("not supported") + ")"
        return Picker(ui(phase.label), selection: Binding(
            get: { target.phase_effort[phase.rawValue] ?? "" },
            set: { target.phase_effort[phase.rawValue] = $0.isEmpty ? nil : $0 }
        )) {
            Text(verbatim: fallbackLabel).tag("")
            if let override, !levels.contains(override) { Text("\(override) (" + ui("not supported") + ")").tag(override) }
            ForEach(levels, id: \.self) { Text(uiLabel($0)).tag($0) }
        }
    }

    private var savedModelID: String? {
        guard let original, let saved = baseline?.targets[original], saved.kind == target.kind,
              saved.profile == target.profile, saved.usesCodex == target.usesCodex,
              saved.antigravityLogin == target.antigravityLogin else { return nil }
        return saved.model
    }

    private var modelLookup: ModelLookup? {
        guard store.page == .targets, baseline != nil, let session = store.session,
              ModelRules.profileIsValid(target.profile) else { return nil }
        return ModelLookup(target: target, session: session, revision: modelRevision)
    }

    private var currentModels: ModelPickerState {
        models.lookup == modelLookup ? models : ModelPickerState()
    }

    private var modelsLoading: Bool {
        guard let lookup = modelLookup else { return false }
        return models.lookup != lookup || models.pending != nil
    }

    private func invalidateModels(clearID: Bool = false) {
        modelRevision = UUID()
        models = ModelPickerState()
        if clearID { target.model = "" }
    }

    private func resetModelForClientChange() {
        // An invalid, unfinished Hermes profile must not block a hidden field.
        if (target.kind != "hermes" || target.usesCodex) && !ModelRules.profileIsValid(target.profile) {
            target.profile = "default"
        }
        // Reset legacy client defaults without discarding explicit phase overrides.
        let overrides = target.phase_effort
        target.resetUnsupportedEffort()
        target.phase_effort = overrides
        invalidateModels(clearID: true)
    }

    private func refreshModels() {
        guard let lookup = modelLookup, !modelsLoading else { return }
        let request = models.begin(lookup, refresh: true)
        Task { await readModels(request) }
    }

    private func readModels(_ request: ModelPickerState.Request) async {
        guard models.pending == request, modelLookup == request.lookup, !Task.isCancelled else { return }
        let result: Result<ModelDiscovery, Error>
        do {
            var fields = request.args
            fields["editing"] = original
            result = .success(try await store.probe("models", fields, session: request.lookup.session))
        } catch { result = .failure(error) }
        guard modelLookup == request.lookup, !Task.isCancelled else { return }
        models.finish(request, result: result)
    }

    private var workerLimit: Int? { Route.workerLimit(from: workerLimitText) }

    private var canSave: Bool {
        guard store.loaded, !key.isEmpty else { return false }
        switch store.page {
        case .projects: return loadedRecipients
        case .routes:
            return workerLimit != nil && route.members.allSatisfy { id in
                guard let integration = store.catalog.targets[id] else { return false }
                return !invalidLevels(id, integration)
            }
        case .targets:
            let address = customProxy.trimmingCharacters(in: .whitespacesAndNewlines)
            if target.proxyMode == "custom" && ["", "direct", "default"].contains(address) { return false }
            return !modelsLoading && ModelRules.canSave(target, choice: currentModels.choice(for: target.model),
                                                        routes: store.catalog.routes, member: original)
        default: return true
        }
    }

    var projectFields: some View {
        Group {
            Section(ui("Git repository")) {
                HStack {
                    Text(key.isEmpty ? ui("Select the repository root") : key).textSelection(.enabled)
                    Spacer()
                    if original == nil {
                        Button(ui("Choose…")) {
                            let panel = NSOpenPanel()
                            panel.canChooseDirectories = true
                            panel.canChooseFiles = false
                            if panel.runModal() == .OK, let url = panel.url {
                                key = url.resolvingSymlinksInPath().path
                            }
                        }
                    }
                }
                Toggle(ui("Restrict hosts and integrations"), isOn: Binding(
                    get: { project.policy != nil },
                    set: { project.policy = $0 ? ProjectPolicy() : nil }
                ))
                editorNote("Workers can read a filtered repository snapshot, including non-ignored untracked files. Assigned paths limit the changes accepted in a patch. Investigation and review are read-only.")
            }
            if project.policy != nil {
                Section(ui("Allowed hosts · none by default")) {
                    ForEach(hostIDs, id: \.self) { id in
                        Toggle(Integration.label(id), isOn: Binding(get: {
                            project.policy?.hosts.contains(id) == true
                        }, set: { enabled in
                            project.policy?.hosts.removeAll { $0 == id }
                            if enabled { project.policy?.hosts.append(id) }
                        }))
                    }
                }
                Section(ui("Allowed integrations")) {
                    ForEach(recipients.keys.sorted(), id: \.self) { id in
                        if let entry = recipients[id] { recipient(id, entry) }
                    }
                }
            } else {
                Section(ui("Codex can coordinate and Hermes can use custom providers")) {
                    Toggle(ui("Antigravity host and worker"), isOn: $project.allow)
                }
                Section(ui("Additional hosts")) { grant("host-opencode"); grant("host-zcode") }
                Section(ui("Additional workers")) { grant("codex"); grant("opencode"); grant("zai") }
            }
            if let original { RoutePreview(store: store, project: original) }
        }
    }

    @ViewBuilder func recipient(_ id: String, _ entry: Recipient) -> some View {
        let pin = project.policy?.workers[id]
        Toggle(isOn: Binding(get: { pin == entry.fingerprint }, set: { enabled in
            project.policy?.workers[id] = enabled ? entry.fingerprint : nil
        })) {
            Text(id).font(.headline)
            Text(entry.label).fixedSize(horizontal: false, vertical: true)
        }.disabled(entry.fingerprint.isEmpty)
        if !entry.issue.isEmpty { Text(entry.issue).foregroundStyle(.secondary) }
        if let pin, pin != entry.fingerprint {
            Button(ui("Recipient changed or unavailable · Revoke previous grant")) { project.policy?.workers[id] = nil }
        }
    }

    func grant(_ id: String) -> some View {
        let label = id == "codex" ? "Codex · OpenAI (includes Hermes OpenAI API)" : Integration.label(id)
        return Toggle(label, isOn: Binding(get: { project.access.contains(id) }, set: { enabled in
            project.access.removeAll { $0 == id }
            if enabled { project.access.append(id) }
        }))
    }

    func save(remove: Bool = false) {
        guard !busy, remove || canSave else { return }
        busy = true
        Task {
            defer { busy = false }
            guard store.loaded, baseline == store.catalog,
                  store.page != .projects || draftSession == store.session else {
                issue = ui("Settings were reloaded. Reopen this editor before saving.")
                return
            }
            guard remove || canSave else { return }
            do {
                switch store.page {
                case .routes:
                    var draft = route
                    if let workerLimit { draft.limit = workerLimit }
                    try await store.save("routes", original: original, key: key, value: draft, remove: remove)
                case .targets:
                    var draft = target
                    if draft.proxyMode == "custom" {
                        draft.proxy = customProxy.trimmingCharacters(in: .whitespacesAndNewlines)
                    }
                    try await store.save("targets", original: original, key: key, value: draft, remove: remove)
                default: try await store.save("projects", original: original, key: key, value: project, remove: remove)
                }
                dismiss()
            } catch { issue = error.localizedDescription }
        }
    }
}

private struct LoginItemSettings: View {
    @State private var status = SMAppService.mainApp.status
    @State private var error: String?

    var body: some View {
        Section(ui("Login")) {
            Toggle(ui("Open Agent Routes at login"), isOn: Binding(
                get: { status == .enabled || status == .requiresApproval },
                set: { enabled in
                    error = nil
                    do {
                        if enabled { try SMAppService.mainApp.register() }
                        else { try SMAppService.mainApp.unregister() }
                    } catch let problem { error = problem.localizedDescription }
                    status = SMAppService.mainApp.status
                }
            ))
            if status == .requiresApproval {
                Text(ui("Waiting for approval in System Settings."))
                Button(ui("Open Login Items…")) { SMAppService.openSystemSettingsLoginItems() }
            }
            if let error { Text(error).foregroundStyle(.red).textSelection(.enabled) }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            status = SMAppService.mainApp.status
        }
    }
}

struct Preferences: View {
    @ObservedObject var store: Store
    @ObservedObject var updates: Updates
    @State private var settings = Catalog()
    @State private var baseline: Catalog?
    @State private var confirm = false
    var body: some View {
        Form {
            InterfacePreferences(targets: store.catalog.targets)
            Section(ui("General")) {
                TextField(ui("Application name"), text: $settings.name)
                Toggle(ui("Keep Agent Routes in the menu bar when the window closes"), isOn: $settings.tray)
                Text(ui("Quitting the app leaves running workers active.")).foregroundStyle(.secondary)
                Stepper(ui("Worker timeout") + "  ·  \(settings.timeout_minutes) " + ui("min"), value: $settings.timeout_minutes, in: 1...180)
                if baseline != store.catalog {
                    Text(ui("Settings changed elsewhere. Reload to discard your unsaved changes."))
                    Button(ui("Reload Settings")) { resetDraft(store.catalog) }
                }
                Button(ui("Save Settings")) {
                    let draft = settings, original = baseline
                    Task {
                        guard store.loaded, original == store.catalog else {
                            store.issue = ui("Settings were reloaded. Check the current values before saving.")
                            return
                        }
                        do {
                            try await store.save("preferences", original: "", key: "", value: draft)
                            store.notice = ui("Settings saved.")
                        } catch is EngineDisconnected {
                            // Keep the Store warning about the unconfirmed write.
                        } catch { store.issue = error.localizedDescription }
                    }
                }.disabled(!store.loaded || baseline != store.catalog)
            }
            LoginItemSettings()
            Section(ui("Software update")) {
                LabeledContent("Agent Routes", value: Updates.current)
                Toggle(ui("Automatically check GitHub for updates"), isOn: $updates.automatic)
                HStack {
                    Text(ui(updates.status)).foregroundStyle(.secondary)
                    Spacer()
                    Button(ui("Check Now")) { updates.check() }.disabled(updates.busy)
                    if let release = updates.available {
                        Button(ui("Install") + " \(release.version)…") { confirm = true }
                            .disabled(updates.busy || store.snapshot.active > 0)
                            .confirmationDialog(ui("Install") + " \(release.version) " + ui("and restart Agent Routes?"), isPresented: $confirm) {
                                Button(ui("Install and Restart")) { updates.install(release) }
                            }
                    }
                }
                if store.snapshot.active > 0 { Text(ui("Wait for active workers to finish before installing.")).foregroundStyle(.secondary) }
            }
        }.formStyle(.grouped)
        .onAppear { resetDraft(store.catalog) }
        .onChange(of: store.catalog) { _, latest in
            if settings == baseline || settings == latest { resetDraft(latest) }
        }
    }

    private func resetDraft(_ value: Catalog) {
        baseline = value
        settings = value
    }
}
