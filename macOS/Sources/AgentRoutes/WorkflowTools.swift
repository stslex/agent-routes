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
        Picker("Effort", selection: Binding(get: { mode.wrappedValue }, set: { v in
            mode.wrappedValue = v
            values.wrappedValue = []
        })) {
            ForEach(["inherit", "fixed", "choose"], id: \.self) { Text($0) }
        }
        if mode.wrappedValue == "choose" { checks(levels, values) }
        if mode.wrappedValue == "fixed" {
            Picker("Level", selection: Binding(get: { values.wrappedValue.first ?? "" },
                                               set: { values.wrappedValue = $0.isEmpty ? [] : [$0] })) {
                Text("Choose…").tag("")
                ForEach(levels, id: \.self) { Text($0) }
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
        let options = Array(Set(targets + Array(policy.targets.keys))).sorted()
        let info = overview?.catalog.first { $0.integration == recipient }
        ForEach(options, id: \.self) { key in
            let member = policy.targets[key]
            VStack(alignment: .leading) {
                Button((member == nil ? "+  " : "✓  ") + label(key)) { recipient = key }
                    .fontWeight(recipient == key ? .bold : .regular)
                if store.catalog.targets[key] != nil {
                    quotaLabel(key)
                    InlineModels(choices: listings[key]?.choices ?? [], selected: member?.model ?? "",
                                 inheritLabel: "Use route · " + routeModel(key), included: member != nil) { id in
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
            Text("Integration default · \(info.budget) · \(info.freshness) · \(info.availability) · \(info.supported.joined(separator: ", "))")
            if !info.issue.isEmpty { Text(info.issue).foregroundStyle(.secondary) }
        }
        if !recipient.isEmpty {
            Toggle("Include in policy", isOn: Binding(get: { policy.targets[recipient] != nil }, set: { on in
                let group = info?.budget == "ChatGPT account" ? "chatgpt" : "shared"
                policy.set(recipient, recipient: on ? WorkflowRecipient(group: group) : nil)
            }))
        }
        if let member = policy.targets[recipient] {
            checks(phases, binding(\.phases, []))
            TextField("Budget group", text: binding(\.group, "shared"))
                .disabled(info?.budget == "ChatGPT account")
            TextField("Shared limit", value: Binding(get: { policy.groups[member.group] ?? 1 },
                                                    set: { policy.groups[member.group] = $0 }), format: .number)
            Stepper("Preference · \(member.preference)", value: binding(\.preference, 0), in: 0...100)
            effort(binding(\.mode, "inherit"), binding(\.levels, []))
        }
        Text("Create and refresh saved models under Integrations. Authorize recipients in Projects.").foregroundStyle(.secondary)
    }

    @ViewBuilder private var policyEditor: some View {
        if let inspection {
            Text(inspection.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Edit") { self.inspection = nil }
                Button("Approve locally") { request("confirm-policy") }.buttonStyle(.borderedProminent)
            }
        } else {
            Section("Project consent · \(overview?.status ?? "off")") {
                Picker("Mode", selection: Binding(get: { policy.mode }, set: { mode in
                    policy.mode = mode
                    policy.workflow = mode == "manual" ? document.value.graph.id : nil
                })) {
                    Text("Manual").tag("manual")
                    Text("Automatic for future tasks").tag("auto")
                }
                if policy.mode == "manual" {
                    TextField("Workflow ID", text: Binding(get: { policy.workflow ?? "" }, set: { policy.workflow = $0 }))
                }
                Picker("Native agents", selection: $policy.native) {
                    Text("Managed only").tag("managed")
                    Text("Hybrid · register first").tag("hybrid")
                }
                Toggle("Bind saved template · \(policy.graph ?? document.value.graph.id)",
                       isOn: Binding(get: { policy.graph != nil },
                                     set: { policy.graph = $0 ? document.value.graph.id : nil }))
                if policy.graph == nil && nodes.contains(where: { $0.models != nil }) {
                    Text("Bind the saved template to use its node models. Any plan uses policy and route defaults.")
                        .foregroundStyle(.secondary)
                }
                TextField("Concurrent workers", value: $policy.parallel, format: .number)
                TextField("Calls per workflow", value: $policy.calls, format: .number)
                HStack {
                    Button("Pause") { request("pause") }
                    Button("Resume") { request("resume") }
                    Button("Revoke", role: .destructive) { request("revoke") }
                }
            }
            Section("Allowed routes") {
                checks(Array(Set(store.catalog.routes.keys).union(policy.routes)).sorted(), $policy.routes) { k in
                    k + " · " + (store.catalog.routes[k]?.review_policy ?? "missing")
                }
            }
            Section("Recipients and limits") { destination }
            Section("Approved recipes") {
                checks(Array(Set(overview?.proposals.filter { $0.active == true }.map(\.scope) ?? []).union(policy.recipes)).sorted(), $policy.recipes)
            }
            HStack {
                Button("Reload") { request("overview") }
                Button("Review changes") { request("review-policy") }
            }
        }
    }

    private var simulationEditor: some View {
        Group {
            Text("Mark hypothetical accepted results and choose one candidate per node. This simulation never runs a model.")
            HStack {
                Button("Check structure") { request("structure", ["accepted": accepted, "choices": choices]) }
                Button("Check project plan") { request("check", ["accepted": accepted, "choices": choices]) }
                    .disabled(project.isEmpty)
                Button("Clear") { accepted = []; choices = [:]; simulation = nil }
            }
            ForEach(nodes) { node in
                Section(node.id) {
                    checks([node.id], $accepted) { _ in "Accepted" }
                    Picker("Candidate", selection: Binding(get: { choices[node.id] ?? "" }, set: { id in
                        choices[node.id] = id.isEmpty ? nil : id
                    })) {
                        Text("Unspecified").tag("")
                        ForEach(node.owners.filter { $0 != "route" }, id: \.self) { Text($0) }
                        ForEach(node.alternatives, id: \.self) { Text(label($0, node: node)).tag($0) }
                    }
                    if let row = simulation?.nodes.first(where: { $0.task == node.id }) {
                        Text(row.state + "  " + row.missing.joined(separator: ", "))
                        if let quota = row.quota { Text(quota.label).foregroundStyle(.secondary) }
                        if let members = row.members {
                            Text(members.map { $0 + " · " + (row.models?[$0] ?? "unknown") }.joined(separator: ", "))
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
        Text("Check local history before releasing a reservation. Allow retry only authorizes a fresh preview.")
        Button("Compare accepted results") { request("compare", ["first": first, "second": second]) }
            .disabled(first.isEmpty || second.isEmpty)
        ForEach(Array((overview?.runs ?? []).enumerated()), id: \.offset) { _, row in
            Section(row.title) {
                Text(row.detail).textSelection(.enabled)
                if let handle = row.handle, let generation = row.generation, let state = row.state {
                    if state == "accepted" {
                        HStack {
                            Button(first == handle ? "✓ First" : "First") { first = handle }
                            Button(second == handle ? "✓ Second" : "Second") { second = handle }
                        }
                    } else if ["ready", "reserved", "unknown", "cancelled", "stale", "failed", "rejected"].contains(state) {
                        let release = ["ready", "reserved", "unknown"].contains(state)
                        Button((confirm == handle ? "Confirm · " : "") + (release ? "Release reservation" : "Allow retry")) {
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
        if overview?.proposals.isEmpty == true { Text("No drafts or approved recipes for this project.") }
        ForEach(Array((overview?.proposals ?? []).enumerated()), id: \.offset) { _, row in
            Button(row.scope + (row.draft == nil ? " · v\(row.version ?? 0)" : " · Draft") + (row.active == true ? " · active" : "")) {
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
                    TextField(key.capitalized, text: Binding(get: { prose[key] ?? "" }, set: { prose[key] = $0 }), axis: .vertical)
                        .disabled(proposal.draft == nil)
                }
                if let draft = proposal.draft {
                    checks(["hermes", "codex", "agy", "opencode", "zai"], $clients)
                    checks(phases, $enabledPhases)
                    HStack {
                        Button("Reject") {
                            request("recipe", ["scope": proposal.scope, "draft": draft, "action": "reject"])
                        }
                        Button("Approve this text") {
                            request("recipe", ["scope": proposal.scope, "draft": draft, "action": "approve",
                                               "body": prose, "enable": ["clients": clients, "phases": enabledPhases]])
                        }.disabled(clients.isEmpty || enabledPhases.isEmpty)
                    }
                } else if let version = proposal.version {
                    Button(proposal.active == true ? "Disable" : "Restore version") {
                        request("recipe", ["scope": proposal.scope, "version": version,
                                           "action": proposal.active == true ? "disable" : "rollback"])
                    }
                }
            }
        }
    }

    @ViewBuilder private var transfer: some View {
        Text("Only structure, owner roles, effort rules and anonymous slots travel. Bind integrations and fill in private fields here.")
        Button("Copy template") { request("export") }
        Button("Read from clipboard") {
            template = ""
            request("transfer", ["text": NSPasteboard.general.string(forType: .string) ?? ""])
        }
        if !template.isEmpty {
            ForEach(slots.indices, id: \.self) { i in
                Picker(slots[i], selection: $bindings[i]) {
                    Text("Choose…").tag("")
                    ForEach(targets, id: \.self) { key in Text(label(key)).tag(key) }
                }
            }
            Button("Open as draft") { request("transfer", ["text": template, "bindings": bindings]) }
                .disabled(bindings.contains(""))
        }
    }

    var tools: some View {
        Form {
            if tab == "Check plan" { simulationEditor }
            else if tab == "Transfer" { transfer }
            else if tab == "Host" {
                Text("These actions affect the local Codex home across projects. No project access is granted.")
                Button("Preview instructions") { request("instructions") }
                if !instructions.isEmpty {
                    Text(instructions).textSelection(.enabled).font(.system(.body, design: .monospaced))
                    HStack {
                        Button("Install skill") { request("install") }
                        Button("Remove skill") { request("uninstall") }
                        Button("Attach auto instruction") { request("attach") }
                        Button("Detach auto instruction") { request("detach") }
                    }
                }
            }
            else if overview == nil { Text("Choose a registered project first.") }
            else if tab == "Policy" { policyEditor }
            else {
                Button("Reload") { request("overview") }
                if tab == "Runs" { runs } else { recipes }
            }
        }.formStyle(.grouped)
    }
}
