import SwiftUI

private struct Edit: Identifiable {
    let id = UUID()
    let original: String?
}

struct Library: View {
    @ObservedObject var store: Store
    @State private var edit: Edit?
    @State private var install: Host?

    var body: some View {
        Form {
            switch store.page {
            case .routes:
                Section("Explicit route commands") {
                    ForEach(store.catalog.routes.keys.sorted(), id: \.self) { key in
                        if let route = store.catalog.routes[key] {
                            card(key, route.name, "$" + key,
                                 route.members.map { store.catalog.targets[$0]?.name ?? $0 }.joined(separator: "  →  "),
                                 route.enabled ? "Up to \(route.limit)" : "Disabled")
                        }
                    }
                    Button("Sync Route Skills") { store.perform("sync") }
                }
                Text("Enabled routes create explicit commands in ~/.agents/skills. Refresh your host session after changing a command.").foregroundStyle(.secondary)
            case .targets:
                Section("Worker clients") {
                    ForEach(store.catalog.targets.keys.sorted(), id: \.self) { key in
                        if let target = store.catalog.targets[key] {
                            let label = target.codex_login == true ? "Hermes via Codex" : Integration.label(target.kind)
                            card(key, target.name, key, label + "  ·  " + target.model,
                                 target.effort + " / " + target.deep)
                        }
                    }
                }
                Text("Install the client CLI separately. Effort is shown for implementation, then for investigation and review.").foregroundStyle(.secondary)
            case .projects:
                Section("Permitted repositories") {
                    if store.catalog.projects.isEmpty {
                        ContentUnavailableView("No projects yet", systemImage: "folder.badge.plus",
                                               description: Text("Choose the exact root of a Git repository."))
                    }
                    ForEach(store.catalog.projects.keys.sorted(), id: \.self) { key in
                        let count = (store.catalog.access[key]?.count ?? 0) + (store.catalog.projects[key] == true ? 1 : 0)
                        let label = store.catalog.policies[key] == nil ? (count == 0 ? "Default" : "+\(count) grants") : "Restricted"
                        card(key, URL(fileURLWithPath: key).lastPathComponent, "", key, label)
                    }
                }
                Text("By default, Codex can coordinate and Hermes can use custom providers. Edit a project to restrict access or preview a route.").foregroundStyle(.secondary)
            case .hosts:
                Section("Local configuration") {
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
                                Button("Install MCP…") { install = host }
                            } else { Text(host.state.capitalized).foregroundStyle(.secondary) }
                        }.padding(.vertical, 6)
                    }
                }
                Text("Installation adds one server entry pointing to this app. Keep the app in its current location. Grant project access separately.").foregroundStyle(.secondary)
                Text(Engine.cli.path).font(.caption.monospaced()).textSelection(.enabled)
            default: EmptyView()
            }
        }
        .formStyle(.grouped)
        .toolbar {
            if store.page == .hosts {
                Button("Refresh", systemImage: "arrow.clockwise") { Task { await store.load() } }
            } else {
                Button("Add \(singular)", systemImage: "plus") { edit = Edit(original: nil) }.keyboardShortcut("n")
            }
        }
        .sheet(item: $edit) { entry in
            Editor(store: store, original: entry.original, label: singular)
        }
        .alert("Install Agent Routes in \(install?.name ?? "")?", isPresented: Binding(
            get: { install != nil }, set: { if !$0 { install = nil } }
        ), presenting: install) { host in
            Button("Cancel", role: .cancel) {}
            Button("Install MCP") { store.perform("install", ["host": host.id]) }
        } message: { host in Text("This will update \(host.path).") }
    }

    var singular: String {
        switch store.page {
        case .routes: return "Route"
        case .targets: return "Integration"
        default: return "Project"
        }
    }

    func card(_ key: String, _ title: String, _ caption: String, _ detail: String, _ status: String) -> some View {
        HStack(spacing: 14) {
            Image(systemName: store.page.symbol).foregroundStyle(Color.accentColor).font(.title2).frame(width: 26)
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(title).font(.headline)
                    Text(caption).font(.callout.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                }
                Text(detail).foregroundStyle(.secondary).textSelection(.enabled)
            }
            Spacer()
            Text(status).font(.callout).foregroundStyle(.secondary)
            Button("Edit…") { edit = Edit(original: key) }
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
        Section("Route preview · saved permissions") {
            Group {
                Picker("Route", selection: $route) {
                    Text("Choose a route").tag("")
                    ForEach(store.catalog.routes.keys.sorted(), id: \.self) { Text("$" + $0) }
                }
                Picker("Host", selection: $host) {
                    ForEach(hostIDs, id: \.self) { Text(Integration.label($0)) }
                }
                Picker("Phase", selection: $phase) {
                    ForEach(["implement", "investigate", "review"], id: \.self) { Text($0.capitalized) }
                }
                Button("Check Route") {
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
                Text(plan.allowed ? "Allowed" : "Blocked").font(.headline)
                Text(plan.summary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
    }
}

private struct Editor: View {
    @ObservedObject var store: Store
    let original: String?
    let label: String
    @Environment(\.dismiss) private var dismiss
    @State private var key = ""
    @State private var route = Route()
    @State private var target = Integration()
    @State private var project = Grants()
    @State private var recipients = [String: Recipient]()
    @State private var loadedRecipients = false
    @State private var issue: String?
    @State private var removing = false
    @State private var busy = false

    var body: some View {
        VStack(spacing: 0) {
            Text((original == nil ? "New " : "Edit ") + label).font(.title2.bold()).padding(.top, 22)
            Form {
                if store.page != .projects {
                    Section {
                        TextField(label + " ID", text: $key)
                        if let original, original != key {
                            Text(store.page == .routes ? "The command will change from $\(original) to $\(key)." : "All routes using this integration will be updated.").foregroundStyle(.secondary)
                        }
                    }
                }
                switch store.page {
                case .routes: routeFields
                case .targets: integrationFields
                default: projectFields
                }
            }.formStyle(.grouped)
            if let issue { Text(issue).foregroundStyle(.red).padding(.horizontal).textSelection(.enabled) }
            HStack {
                if original != nil {
                    Button("Remove…", role: .destructive) { removing = true }
                        .confirmationDialog("Remove this \(label.lowercased())?", isPresented: $removing) {
                            Button("Remove", role: .destructive) { save(remove: true) }
                        }
                }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save") { save() }.keyboardShortcut(.defaultAction)
                    .disabled(key.isEmpty || (store.page == .projects && !loadedRecipients))
            }.disabled(busy).padding(20)
        }
        .frame(width: 530, height: 565).interactiveDismissDisabled(busy)
        .onAppear {
            guard let original else { return }
            key = original
            route = store.catalog.routes[key] ?? Route()
            target = store.catalog.targets[key] ?? Integration()
            project = Grants(allow: store.catalog.projects[key] ?? false, access: store.catalog.access[key] ?? [],
                             policy: store.catalog.policies[key])
        }
        .task {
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
                TextField("Display name", text: $route.name)
                Toggle("Enabled", isOn: $route.enabled)
                Stepper("Task limit  ·  \(route.limit)", value: $route.limit, in: max(1,route.members.count)...6)
            }
            Section("Integrations in assignment order") {
                ForEach(Array(route.members.enumerated()), id: \.element) { index, id in
                    HStack {
                        Text("\(index+1).  \(store.catalog.targets[id]?.name ?? id)")
                        Spacer()
                        Button("Move Up", systemImage: "arrow.up") { route.members.swapAt(index, index-1) }.disabled(index == 0)
                        Button("Move Down", systemImage: "arrow.down") { route.members.swapAt(index, index+1) }.disabled(index+1 == route.members.count)
                        Button("Remove", systemImage: "minus.circle") { route.members.removeAll { $0 == id } }
                    }.labelStyle(.iconOnly)
                }
                Menu("Add Integration") {
                    ForEach(store.catalog.targets.keys.sorted().filter { !route.members.contains($0) }, id: \.self) { id in
                        Button("\(store.catalog.targets[id]?.name ?? id) (\(id))") {
                            route.members.append(id)
                            route.limit = max(route.limit, route.members.count)
                        }
                    }
                }.disabled(route.members.count >= min(store.catalog.targets.count, 4))
            }
        }
    }

    var integrationFields: some View {
        Group {
            Section {
                TextField("Display name", text: $target.name)
                Picker("Client", selection: $target.kind) {
                    ForEach(Integration.kinds, id: \.self) { Text(Integration.label($0)) }
                }.onChange(of: target.kind) { _, kind in
                    if let original, target == store.catalog.targets[original] { return }
                    target.codex_login = false
                    target.model = ""
                    target.effort = target.levels.first == "default" ? "default" : "high"
                    target.deep = target.effort == "default" ? "default" : target.levels.last!
                    suggest(kind)
                }
                if target.kind == "hermes" {
                    Toggle("Use Codex CLI login", isOn: Binding(get: { target.usesCodex }, set: { enabled in
                        target.codex_login = enabled
                        if !target.levels.contains(target.deep) { target.deep = "xhigh" }
                        if !target.levels.contains(target.effort) { target.effort = "high" }
                        target.model = ""
                        if enabled { suggest("hermes") }
                    }))
                    if !target.usesCodex { TextField("Hermes profile", text: $target.profile) }
                }
                HStack {
                    TextField(["opencode","zai"].contains(target.kind) ? "Provider/model" : "Model ID", text: $target.model)
                    if target.kind != "hermes" || target.usesCodex { Button("Suggest") { suggest(target.kind) } }
                }
            }
            Section("Reasoning effort") {
                Picker("Implementation", selection: $target.effort) {
                    ForEach(target.levels, id: \.self) { Text($0) }
                }
                Picker("Investigation and review", selection: $target.deep) {
                    ForEach(target.levels, id: \.self) { Text($0) }
                }
            }
            if target.kind == "agy" { Text("On Mac, agy needs GEMINI_API_KEY in the MCP server environment.") }
            if target.kind == "codex" { Text("Codex needs a file-backed login. The worker shell is disabled on Mac.") }
            if target.codex_login == true {
                Text("Hermes uses a temporary profile. Agent Routes sends model requests to OpenAI using your Codex CLI login. Enable Codex workers in Projects.")
            }
        }
    }

    func suggest(_ kind: String) {
        Task {
            let previous = target.model
            let source = target.usesCodex ? "codex" : kind
            if let model: String = try? await store.engine.call("suggest", ["kind": source]), !model.isEmpty,
               kind == target.kind, (kind != "hermes" || target.usesCodex), previous == target.model { target.model = model }
        }
    }

    var projectFields: some View {
        Group {
            Section("Git repository") {
                HStack {
                    Text(key.isEmpty ? "Select the repository root" : key).textSelection(.enabled)
                    Spacer()
                    if original == nil {
                        Button("Choose…") {
                            let panel = NSOpenPanel()
                            panel.canChooseDirectories = true
                            panel.canChooseFiles = false
                            if panel.runModal() == .OK, let url = panel.url {
                                key = url.resolvingSymlinksInPath().path
                            }
                        }
                    }
                }
                Toggle("Restrict hosts and integrations", isOn: Binding(
                    get: { project.policy != nil },
                    set: { project.policy = $0 ? ProjectPolicy() : nil }
                ))
                Text("Workers receive a filtered repository copy, including non-ignored untracked files.").foregroundStyle(.secondary)
            }
            if project.policy != nil {
                Section("Allowed hosts · none by default") {
                    ForEach(hostIDs, id: \.self) { id in
                        Toggle(Integration.label(id), isOn: Binding(get: {
                            project.policy?.hosts.contains(id) == true
                        }, set: { enabled in
                            project.policy?.hosts.removeAll { $0 == id }
                            if enabled { project.policy?.hosts.append(id) }
                        }))
                    }
                }
                Section("Allowed integrations") {
                    ForEach(recipients.keys.sorted(), id: \.self) { id in
                        if let entry = recipients[id] { recipient(id, entry) }
                    }
                }
            } else {
                Section("Codex can coordinate and Hermes can use custom providers") {
                    Toggle("Antigravity host and worker", isOn: $project.allow)
                }
                Section("Additional hosts") { grant("host-opencode"); grant("host-zcode") }
                Section("Additional workers") { grant("codex"); grant("opencode"); grant("zai") }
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
            Button("Recipient changed or unavailable · Revoke previous grant") { project.policy?.workers[id] = nil }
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
        busy = true
        Task {
            defer { busy = false }
            do {
                switch store.page {
                case .routes: try await store.save("routes", original: original, key: key, value: route, remove: remove)
                case .targets: try await store.save("targets", original: original, key: key, value: target, remove: remove)
                default: try await store.save("projects", original: original, key: key, value: project, remove: remove)
                }
                dismiss()
            } catch { issue = error.localizedDescription }
        }
    }
}

struct Preferences: View {
    @ObservedObject var store: Store
    @ObservedObject var updates: Updates
    @State private var settings = Catalog()
    @State private var confirm = false
    var body: some View {
        Form {
            Section("General") {
                TextField("Application name", text: $settings.name)
                Toggle("Show in menu bar", isOn: $settings.tray)
                Stepper("Worker timeout  ·  \(settings.timeout_minutes) min", value: $settings.timeout_minutes, in: 1...180)
                Button("Save Settings") {
                    Task {
                        do {
                            try await store.save("preferences", original: "", key: "", value: settings)
                            store.notice = "Settings saved."
                        } catch { store.issue = error.localizedDescription }
                    }
                }
            }
            Section("Software update") {
                LabeledContent("Agent Routes", value: Updates.current)
                Toggle("Automatically check GitHub for updates", isOn: $updates.automatic)
                HStack {
                    Text(updates.status).foregroundStyle(.secondary)
                    Spacer()
                    Button("Check Now") { updates.check() }.disabled(updates.busy)
                    if let release = updates.available {
                        Button("Install \(release.version)…") { confirm = true }
                            .disabled(updates.busy || store.snapshot.active > 0)
                            .confirmationDialog("Install \(release.version) and restart Agent Routes?", isPresented: $confirm) {
                                Button("Install and Restart") { updates.install(release) }
                            }
                    }
                }
                if store.snapshot.active > 0 { Text("Wait for active workers to finish before installing.").foregroundStyle(.secondary) }
            }
        }.formStyle(.grouped).onAppear { settings = store.catalog }.onChange(of: store.catalog) { _, value in settings = value }
    }
}
