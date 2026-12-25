import AppKit
import SwiftUI

extension WorkflowView {
    func checks(_ items: [String], _ values: Binding<[String]>,
                label: @escaping (String) -> String = { $0 }) -> some View {
        ForEach(items, id: \.self) { key in
            Toggle(label(key), isOn: Binding(get: { values.wrappedValue.contains(key) }, set: { enabled in
                values.wrappedValue = enabled ? values.wrappedValue + [key] : values.wrappedValue.filter { $0 != key }
            })).toggleStyle(.checkbox)
        }
    }

    @ViewBuilder
    func effort(_ mode: Binding<String>, _ values: Binding<[String]>) -> some View {
        Picker(ui("Effort"), selection: Binding(get: { mode.wrappedValue }, set: { v in
            mode.wrappedValue = v
            values.wrappedValue = []
        })) {
            ForEach(["inherit", "fixed", "choose"], id: \.self) { Text(uiLabel($0)).tag($0) }
        }
        if mode.wrappedValue == "choose" { checks(levels, values, label: uiLabel) }
        if mode.wrappedValue == "fixed" {
            Picker(ui("Level"), selection: Binding(get: { values.wrappedValue.first ?? "" },
                                               set: { values.wrappedValue = $0.isEmpty ? [] : [$0] })) {
                Text(ui("Choose…")).tag("")
                ForEach(levels, id: \.self) { Text(uiLabel($0)).tag($0) }
            }
        }
    }

    private func binding<T>(_ path: WritableKeyPath<WorkflowRecipient, T>, _ fallback: T) -> Binding<T> {
        Binding(get: { policy.targets[recipient]?[keyPath: path] ?? fallback }, set: { v in
            guard var item = policy.targets[recipient] else { return }
            item[keyPath: path] = v
            policy.set(recipient, recipient: item)
        })
    }

    @ViewBuilder private var destination: some View {
        let candidates = anyProject ? (overview?.catalog.map(\.integration) ?? []) : targets
        let options = Array(Set(candidates + Array(policy.targets.keys))).sorted()
        let info = overview?.catalog.first { $0.integration == recipient }
        ForEach(options, id: \.self) { key in
            let member = policy.targets[key]
            VStack(alignment: .leading) {
                HStack {
                    OwnerColorPicker(owner: "target:" + key, name: key)
                    Button((member == nil ? "+  " : "✓  ") + label(key)) { recipient = key }
                        .fontWeight(recipient == key ? .bold : .regular)
                }
                if catalog.targets[key] != nil {
                    quotaLabel(key)
                    InlineModels(choices: listings[key]?.choices ?? [], selected: member?.model ?? "",
                                 inheritLabel: inheritedModel(key), included: member != nil,
                                 manualEntry: catalog.targets[key]?.model.isEmpty == true) { id in
                        recipient = key
                        let budget = overview?.catalog.first { $0.integration == key }?.budget
                        var entry = member ?? WorkflowRecipient(group: budget == "ChatGPT account" ? "chatgpt" : "shared")
                        entry.model = id.isEmpty ? nil : id
                        policy.set(key, recipient: entry)
                    }
                }
            }
        }
        if let info {
            Text(ui("Integration default") + " · \(info.budget) · \(info.freshness) · \(info.availability) · \(info.supported.map(uiLabel).joined(separator: ", "))")
            if !info.issue.isEmpty { Text(uiMessage(info.issue)).foregroundStyle(.secondary) }
        }
        if !recipient.isEmpty {
            Toggle(ui("Include in policy"), isOn: Binding(get: { policy.targets[recipient] != nil }, set: { on in
                let group = info?.budget == "ChatGPT account" ? "chatgpt" : "shared"
                policy.set(recipient, recipient: on ? WorkflowRecipient(group: group) : nil)
            }))
        }
        if let member = policy.targets[recipient] {
            if member.profile_skills == true ||
                (catalog.targets[recipient]?.kind == "hermes" && catalog.targets[recipient]?.usesCodex == false) {
                Toggle(ui("Read-only profile skills"), isOn: Binding(get: {
                    member.profile_skills == true
                }, set: { enabled in
                    var edited = member
                    edited.profile_skills = enabled ? true : nil
                    policy.set(recipient, recipient: edited)
                }))
                if member.profile_skills == true {
                    Text(ui("Only this Hermes worker can read its profile skills. Skill contents may reach its model."))
                        .foregroundStyle(.secondary)
                }
            }
            if catalog.targets[recipient]?.google_login == true {
                Button(ui("Verify Antigravity account")) {
                    request("verify-account", ["integration": recipient])
                }.disabled(busy)
                Text(ui("Checks sign-in with Google without project files. Each launch checks the same account again."))
                    .foregroundStyle(.secondary)
            }
            if let pin = member.keyring_account {
                Text(ui("Account checked before launch") + " · " + String(pin.prefix(12)))
                Button(ui("Clear account verification")) {
                    var edited = member
                    edited.keyring_account = nil
                    policy.set(recipient, recipient: edited)
                }
            }
            checks(phases, binding(\.phases, []), label: uiLabel)
            TextField(ui("Budget group"), text: binding(\.group, "shared"))
                .disabled(info?.budget == "ChatGPT account")
            TextField(ui("Shared limit"), value: Binding(get: { policy.groups[member.group] ?? 1 },
                                                    set: { policy.groups[member.group] = $0 }), format: .number)
            Stepper(ui("Preference") + " · \(member.preference)", value: binding(\.preference, 0), in: 0...100)
            effort(binding(\.mode, "inherit"), binding(\.levels, []))
        }
        if !anyProject {
            Text(ui("Create and refresh saved models under Integrations. Authorize recipients in Projects.")).foregroundStyle(.secondary)
        }
    }

    private func describe(_ value: WorkflowPolicy?) -> String {
        guard let value else { return ui("Off") }
        let scope: String
        if anyProject {
            scope = ui("Any project") + " · " + (readyWorkflow?.command ?? "")
        } else if value.mode == "commands" {
            scope = ui("Installed commands only, including future installations. Project limits still apply.")
        } else if let graph = value.graph {
            scope = value.library != nil ? ui("Library") + " · $workflow-" + graph : ui("Project template") + " · " + graph
        } else {
            scope = ui("Any valid plan")
        }
        var rows = [
            ui("Host") + " · " + (value.host.isEmpty ? ui("None") : hostName(value.host)),
            [uiLabel(value.mode), value.workflow, uiLabel(value.native)].compactMap { $0 }.joined(separator: " · "),
            ui("Simultaneous workers") + " · \(value.parallel)     " + ui("Calls per workflow") + " · \(value.calls)",
            scope,
            ui("Routes") + " · " + (value.routes.isEmpty ? ui("None") : value.routes.joined(separator: ", ")),
            ui("Recipes") + " · " + (value.recipes.isEmpty ? ui("None") : value.recipes.joined(separator: ", "))
        ]
        for key in value.targets.keys.sorted() {
            guard let entry = value.targets[key] else { continue }
            let phases = entry.phases.map(uiLabel).joined(separator: ", ")
            let effort = ([uiLabel(entry.mode)] + entry.levels.map(uiLabel)).joined(separator: " / ")
            let group = entry.group + " × \(value.groups[entry.group] ?? 0)"
            rows.append([key, entry.model ?? ui("route default"), phases, effort, group,
                         ui("Preference") + " \(entry.preference)"].joined(separator: " · "))
            if entry.profile_skills == true { rows.append(ui("Read-only profile skills")) }
            if let pin = entry.keyring_account {
                rows.append(ui("Account checked before launch") + " · " + String(pin.prefix(12)))
            }
        }
        return rows.joined(separator: "\n")
    }

    @ViewBuilder private var policyEditor: some View {
        if let inspection {
            VStack(alignment: .leading, spacing: 9) {
                Text(verbatim: inspection.project).font(.headline)
                Text(ui("Currently saved")).font(.headline)
                Text(verbatim: describe(inspection.current))
                if let rows = inspection.host_change?.active_reservations, !rows.isEmpty {
                    Text(ui("Active reservations will remain after the host change.")).font(.headline)
                    ForEach(rows, id: \.handle) { row in
                        Text(verbatim: [hostName(row.host), row.handle, ui("Attempt") + " " + String(row.generation),
                                        uiLabel(row.state)].joined(separator: " · "))
                    }
                }
                Text(ui("Proposed")).font(.headline)
                Text(verbatim: describe(inspection.proposed))
                if let revision = inspection.revision {
                    Text(verbatim: ui("Graph revision") + " · " + revision.prefix(12))
                }
                if !inspection.recipients.isEmpty {
                    Text(ui("Recipients")).font(.headline)
                    ForEach(inspection.recipients.keys.sorted(), id: \.self) { key in
                        Text(verbatim: key + " · " + (inspection.recipients[key] ?? ""))
                    }
                }
                Text(ui("Data access")).font(.headline)
                Text(ui(inspection.scope))
            }.textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(ui("Edit")) { self.inspection = nil }
                Button(ui("Approve locally")) { request("confirm-policy") }.buttonStyle(.borderedProminent)
            }
        } else {
            Section((overview?.host.flatMap { $0.isEmpty ? nil : hostName($0) } ?? ui("Coordination")) + " · " + uiMessage(uiLabel(overview?.status ?? "off"))) {
                Picker(ui("Coordinating host"), selection: Binding(get: { policy.host }, set: { next in
                    policy.host = next
                    if next != "codex" && policy.native == "hybrid" { policy.native = "managed" }
                    if !next.isEmpty { syncInstructionHost(next) }
                })) {
                    if policy.host.isEmpty { Text(ui("Choose…")).tag("") }
                    ForEach(["codex", "agy", "opencode", "zcode"], id: \.self) { id in
                        let option = overview?.hosts?.first { $0.id == id }
                        let name = option?.name ?? hostName(id)
                        Text(option?.allowed == false ? name + " · " + ui("not granted") : name).tag(id)
                    }
                }
                if policy.host.isEmpty {
                    Text(ui(anyProject ? "Choose one coordinating host." :
                        "Choose one approved host for this project before reviewing changes."))
                        .foregroundStyle(.secondary)
                } else if overview?.hosts?.first(where: { $0.id == policy.host })?.allowed == false {
                    Text(ui("Grant this host access in Projects before approving."))
                        .foregroundStyle(.secondary)
                }
                if !anyProject {
                    Picker(ui("Mode"), selection: Binding(get: { policy.mode }, set: { mode in
                        policy.mode = mode
                        policy.workflow = mode == "manual" ? "workflow" : nil
                        if mode == "commands" { policy.graph = nil; policy.library = nil }
                    })) {
                        Text(ui("Installed commands")).tag("commands")
                        Text(ui("Manual")).tag("manual")
                        Text(ui("Automatic for future tasks")).tag("auto")
                    }
                }
                if anyProject {
                    Text(verbatim: readyWorkflow?.command ?? "").font(.headline)
                    Text(ui(overview?.commandScope ?? ""))
                        .foregroundStyle(.secondary)
                } else if policy.mode == "commands" {
                    Text(ui("Installed commands only, including future installations. Project limits still apply."))
                        .foregroundStyle(.secondary)
                }
                if policy.mode == "manual" {
                    TextField(ui("Run ID"), text: Binding(get: { policy.workflow ?? "" }, set: { policy.workflow = $0 }))
                    Text(ui("Use a new run ID for a different task. The workflow command stays the same."))
                        .foregroundStyle(.secondary)
                }
                if policy.mode == "auto" {
                    Text(ui("Future tasks for this root and the selected host until paused or revoked."))
                        .foregroundStyle(.secondary)
                }
                Picker(ui("Native agents"), selection: $policy.native) {
                    Text(ui("Managed only")).tag("managed")
                    if policy.host.isEmpty || policy.host == "codex" {
                        Text(ui("Hybrid · register first")).tag("hybrid")
                    }
                }
                if !policy.host.isEmpty && policy.host != "codex" {
                    Text(ui("Native subagent registration is currently supported only for Codex."))
                        .foregroundStyle(.secondary)
                }
                if let graph = policy.graph {
                    Text(ui(policy.library != nil ? "Library" : "Project template") + " · " + graph)
                        .foregroundStyle(.secondary)
                }
                TextField(ui("Concurrent workers"), value: $policy.parallel, format: .number)
                TextField(ui("Calls per workflow"), value: $policy.calls, format: .number)
                if overview?.status != "off" {
                    HStack {
                        Button(ui("Pause")) { request("pause") }
                        Button(ui("Resume")) { request("resume") }
                        Button(ui("Revoke"), role: .destructive) { request("revoke") }
                    }
                } else if !anyProject {
                    if overview?.commandsBlocked == true {
                        Button(ui("Allow any-project commands again")) { request("inherit-commands") }
                    } else {
                        Button(ui("Block any-project commands")) { request("revoke") }
                    }
                }
            }
            Section(ui("Allowed routes")) {
                checks(Array(Set(catalog.routes.keys).union(policy.routes)).sorted(), $policy.routes) { k in
                    k + " · " + (catalog.routes[k]?.enabled == false ? ui("Disabled") :
                        uiLabel(catalog.routes[k]?.review_policy ?? "missing"))
                }
            }
            Section(ui("Recipients and limits")) { destination }
            if !anyProject {
                Section(ui("Approved recipes")) {
                    checks(Array(Set(overview?.proposals.filter { $0.active == true }.map(\.scope) ?? []).union(policy.recipes)).sorted(), $policy.recipes)
                }
            }
            HStack {
                Button(ui("Reload")) { request("overview") }
                Button(ui("Review changes")) { request("review-policy") }
            }
        }
    }

    private var simulationEditor: some View {
        Group {
            Text(ui("Mark hypothetical accepted results and choose one candidate per node. This simulation never runs a model."))
            HStack {
                Button(ui("Check structure")) { request("structure", ["accepted": accepted, "choices": choices]) }
                if !project.isEmpty {
                    Button(ui("Check project plan")) { request("check", ["accepted": accepted, "choices": choices]) }
                    Text(project).foregroundStyle(.secondary)
                }
                Button(ui("Clear")) { accepted = []; choices = [:]; simulation = nil }
            }
            ForEach(nodes) { node in
                Section(node.id) {
                    checks([node.id], $accepted) { _ in ui("Accepted") }
                    Picker(ui("Candidate"), selection: Binding(get: { choices[node.id] ?? "" }, set: { id in
                        choices[node.id] = id.isEmpty ? nil : id
                    })) {
                        Text(ui("Unspecified")).tag("")
                        ForEach(node.owners.filter { $0 != "route" }, id: \.self) { Text(uiLabel($0)).tag($0) }
                        ForEach(node.alternatives, id: \.self) { Text(label($0, node: node)).tag($0) }
                    }
                    if let row = simulation?.nodes.first(where: { $0.task == node.id }) {
                        Text(uiLabel(row.state) + "  " + row.missing.joined(separator: ", "))
                        if let quota = row.quota { Text(ui(quota.label)).foregroundStyle(.secondary) }
                        if let members = row.members {
                            Text(members.map { $0 + " · " + row.modelLabel($0) }.joined(separator: "\n"))
                        }
                    }
                }
            }
        }
        .onChange(of: accepted) { _, _ in simulation = nil }
        .onChange(of: choices) { _, _ in simulation = nil }
    }

    @ViewBuilder private var runs: some View {
        DeliverySection(summary: $delivery, workflows: overview?.workflows ?? [], initial: policy.workflow) {
            request("delivery-panel", $0)
        }.id(project)
        Text(ui("Check local history before releasing a reservation. Allow retry only authorizes a fresh preview."))
        Button(ui("Compare accepted results")) { request("compare", ["first": first, "second": second]) }
            .disabled(first.isEmpty || second.isEmpty)
        ForEach(Array((overview?.runs ?? []).enumerated()), id: \.offset) { _, row in
            Section(row.title) {
                Text(verbatim: uiMessage(row.detail)).textSelection(.enabled)
                if let handle = row.handle, let generation = row.generation, let state = row.state {
                    if state == "accepted" {
                        HStack {
                            Button((first == handle ? "✓ " : "") + ui("First")) { first = handle }
                            Button((second == handle ? "✓ " : "") + ui("Second")) { second = handle }
                        }
                    } else if ["ready", "reserved", "unknown", "cancelled", "stale", "failed", "rejected"].contains(state) {
                        let release = ["ready", "reserved", "unknown"].contains(state)
                        Button((confirm == handle ? ui("Confirm") + " · " : "") + ui(release ? "Release reservation" : "Allow retry")) {
                            if confirm == handle {
                                request(release ? "release" : "retry", ["handle": handle, "generation": generation])
                                confirm = ""
                            } else { confirm = handle }
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder private var recipes: some View {
        if overview?.proposals.isEmpty == true { Text(ui("No drafts or approved recipes for this project.")) }
        ForEach(Array((overview?.proposals ?? []).enumerated()), id: \.offset) { _, row in
            Button(row.scope + (row.draft == nil ? " · v\(row.version ?? 0)" : " · " + ui("Draft")) + (row.active == true ? " · " + ui("active") : "")) {
                proposal = row
                prose = row.body
                clients = []
                enabledPhases = []
            }
        }
        if let proposal {
            Section(proposal.scope) {
                Text(proposal.detail).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                ForEach(["when", "steps", "verify"], id: \.self) { key in
                    TextField(ui(key.capitalized), text: Binding(get: { prose[key] ?? "" }, set: { prose[key] = $0 }), axis: .vertical)
                        .disabled(proposal.draft == nil)
                }
                if let draft = proposal.draft {
                    checks(["hermes", "codex", "agy", "opencode", "zai"], $clients)
                    checks(phases, $enabledPhases, label: uiLabel)
                    HStack {
                        Button(ui("Reject")) {
                            request("recipe", ["scope": proposal.scope, "draft": draft, "action": "reject"])
                        }
                        Button(ui("Approve this text")) {
                            request("recipe", ["scope": proposal.scope, "draft": draft, "action": "approve",
                                               "body": prose, "enable": ["clients": clients, "phases": enabledPhases]])
                        }.disabled(clients.isEmpty || enabledPhases.isEmpty)
                    }
                } else if let version = proposal.version {
                    Button(ui(proposal.active == true ? "Disable" : "Restore version")) {
                        request("recipe", ["scope": proposal.scope, "version": version,
                                           "action": proposal.active == true ? "disable" : "rollback"])
                    }
                }
            }
        }
    }

    @ViewBuilder private var transfer: some View {
        Text(ui("Only structure, owner roles, effort rules and anonymous slots travel. Bind integrations and fill in private fields here."))
        Button(ui("Copy template")) { request("export") }
        Button(ui("Read from clipboard")) {
            template = ""
            request("transfer", ["text": NSPasteboard.general.string(forType: .string) ?? ""])
        }
        if !template.isEmpty {
            ForEach(slots.indices, id: \.self) { i in
                Picker(slots[i], selection: $bindings[i]) {
                    Text(ui("Choose…")).tag("")
                    ForEach(targets, id: \.self) { key in Text(label(key)).tag(key) }
                }
            }
            Button(ui("Open as draft")) { request("transfer", ["text": template, "bindings": bindings]) }
                .disabled(bindings.contains(""))
        }
    }

    var tools: some View {
        Form {
            if tab == "Check plan" { simulationEditor }
            else if tab == "Transfer" { transfer }
            else if tab == "Host" {
                Picker(ui("Coordinating host"), selection: Binding(get: { instructionHost }, set: { next in
                    syncInstructionHost(next)
                })) {
                    ForEach(["codex", "agy", "opencode", "zcode"], id: \.self) { id in
                        Text(hostName(id)).tag(id)
                    }
                }
                Text(ui(instructionHost == "codex"
                        ? "These actions affect the local Codex home and ~/.agents/skills across projects. Installing the skill or attaching the automatic instruction grants no project access. Restart Codex after changes."
                        : "Automatic AGENTS.md instructions and observation hooks are Codex-only and are not written for this host. You can install the shared skill in ~/.agents/skills or invoke MCP tools manually after registering the host."))
                    .foregroundStyle(.secondary)
                Button(ui("Preview instructions")) { request("instructions", ["host": instructionHost]) }
                if !instructions.isEmpty {
                    Text(instructions).textSelection(.enabled).font(.system(.body, design: .monospaced))
                    HStack {
                        Button(ui("Install skill")) { request("install", ["host": instructionHost]) }
                        Button(ui("Remove skill")) { request("uninstall", ["host": instructionHost]) }
                        if instructionsSupportsAttach {
                            Button(ui("Attach auto instruction")) { request("attach", ["host": instructionHost]) }
                            Button(ui("Detach auto instruction")) { request("detach", ["host": instructionHost]) }
                        }
                    }
                }
            }
            else if overview == nil {
                Text(ui(tab != "Policy" ? "Choose a registered project first." :
                        readyWorkflow?.installed == true ? "Choose Any project or a registered root." :
                        "Choose a registered root or install this workflow command to use Any project."))
            }
            else if tab == "Policy" { policyEditor }
            else {
                Button(ui("Reload")) { request("overview") }
                if tab == "Runs" { runs } else { recipes }
            }
        }.formStyle(.grouped)
    }
}
