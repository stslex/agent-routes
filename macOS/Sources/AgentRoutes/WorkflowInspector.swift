import SwiftUI

extension WorkflowView {
    private func change(_ update: (inout WorkflowStep) -> Void) {
        guard var node = step else { return }
        update(&node)
        node.reconcileAlternatives()
        if node.phase != "implement" { node.host_paths = nil }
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

    private func renameStep() {
        guard !nodes.contains(where: { $0.id == rename }),
              rename.range(of: "^[a-z][a-z0-9-]{0,39}$", options: .regularExpression) != nil
        else {
            failed = true
            output = ui("Choose a unique lowercase ID, up to 40 letters, digits or hyphens.")
            return
        }
        change { $0.id = rename }
        select(rename)
        failed = false
        output = ""
    }

    private func title(_ text: String) -> some View {
        Text(ui(text)).font(.headline).padding(.top, 4)
    }

    private func hint(_ text: String) -> some View {
        Text(ui(text)).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private func task(_ node: WorkflowStep) -> some View {
        title("Node ID")
        HStack {
            TextField(ui("Unique ID"), text: $rename)
            Button(ui("Rename"), action: renameStep).disabled(rename == selected)
        }
        Picker(ui("Phase"), selection: field(\.phase, "investigate")) {
            ForEach(phases, id: \.self) { Text(uiLabel($0)).tag($0) }
        }
        Toggle(ui("Optional step"), isOn: field(\.optional, false))
        title("Expected result")
        TextField(ui("What should this node deliver?"), text: field(\.outcome, ""), axis: .vertical)
            .lineLimit(2...5)
        title("Acceptance criteria")
        TextField(ui("What evidence is required?"), text: field(\.acceptance, ""), axis: .vertical)
            .lineLimit(2...6)
        Divider()
        title("File access")
        hint("Relative paths separated by commas. Read hints do not limit visibility.")
        Text(ui("Read hints")).font(.callout)
        TextField(ui("Read hints"), text: paths(\.reads))
        if node.phase == "implement" || !node.writes.isEmpty {
            Text(ui("Patch paths")).font(.callout)
            if node.phase == "implement" {
                Toggle(ui("Host chooses paths"), isOn: Binding(
                    get: { step?.host_paths == true },
                    set: { enabled in change { $0.chooseHostPaths(enabled) } }
                ))
                if node.host_paths == true {
                    hint("The host selects files or folders for each task before preview. Parallel edits must use different paths.")
                }
            }
            if node.host_paths != true || !node.writes.isEmpty {
                TextField(ui("Patch paths"), text: paths(\.writes))
            }
            if node.phase != "implement" { hint("Clear patch paths or choose Implementation.") }
        }
        if node.phase == "review" && node.reviews == nil {
            Button(ui("Select the reviewed step in Links")) { section = 2 }
        }
    }

    private func duplicateCandidate(_ key: String) {
        guard !busy, let session, let target = catalog.targets[key], catalog == store.catalog else { return }
        let nodeID = selected
        let reserved = Set(targets).union(nodes.flatMap(\.alternatives))
        let copy = Integration.copyID(key, reserved: reserved)
        busy = true
        Task {
            defer { busy = false }
            do {
                try await store.save("targets", original: nil, key: copy, value: target)
                guard session == store.session, selected == nodeID else { return }
                memberListings.rows[copy] = listings[key]
                change { $0.chooseModel("", for: copy) }
                memberListings.refresh(copy, store: store)
                try await loadOverview(reset: false, project: project, session: session)
                failed = false
                output = ui("Add the new integration to a route and check project permissions.")
            } catch {
                failed = true
                output = uiMessage(error.localizedDescription)
            }
        }
    }

    private func inclusion(_ key: String, _ included: Bool) -> Binding<Bool> {
        Binding(get: { included }, set: { on in
            if on { memberListings.refresh(key, store: store) }
            change { n in
                if on { n.chooseModel("", for: key) }
                else { n.alternatives.removeAll { $0 == key } }
            }
        })
    }

    private func owner(_ key: String, _ help: String) -> some View {
        let active = step?.owners.contains(key) == true
        return HStack(alignment: .top, spacing: 6) {
            OwnerColorPicker(owner: key, name: uiLabel(key))
            Toggle(isOn: Binding(get: { active }, set: { on in
                change { n in
                    if on { n.owners.append(key) }
                    else { n.owners.removeAll { $0 == key } }
                }
            })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(uiLabel(key)).fontWeight(.medium)
                    hint(help)
                }
            }.toggleStyle(.checkbox)
        }
    }

    private func integration(_ key: String, _ node: WorkflowStep) -> some View {
        let included = node.alternatives.contains(key)
        let fallback = policy.targets[key]?.model.map { ui("From policy") + " · " + $0 }
            ?? inheritedModel(key)
        let name = catalog.targets[key]?.name ?? ui("Unbound")
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                OwnerColorPicker(owner: "target:" + key, name: name)
                Toggle(name + " · " + key, isOn: inclusion(key, included)).toggleStyle(.checkbox)
            }
            if catalog.targets[key] != nil {
                quotaLabel(key)
                if included {
                    Button(ui("Save a copy and add it to this step")) { duplicateCandidate(key) }
                        .buttonStyle(.link)
                    if memberListings.pending.contains(key) {
                        hint("Refreshing models…")
                    } else if let reason = listings[key]?.reason, !reason.isEmpty {
                        hint(reason)
                    }
                }
                InlineModels(choices: listings[key]?.choices ?? [], selected: node.models?[key] ?? "",
                             inheritLabel: fallback, included: included,
                             manualEntry: included || catalog.targets[key]?.model.isEmpty == true) { id in
                    if !included { memberListings.refresh(key, store: store) }
                    change { $0.chooseModel(id, for: key) }
                }
            }
        }.padding(9).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 9))
    }

    @ViewBuilder private func agents(_ node: WorkflowStep) -> some View {
        title("Who can run this step?")
        owner("self", "The host handles the task directly.")
        owner("native", "The host delegates read-only work to a subagent.")
        owner("route", "Use an integration from an approved route.")
        if node.owners.isEmpty { hint("Choose at least one executor.") }
        if node.owners.contains("native") && node.phase == "implement" { hint("Subagents cannot write files.") }
        Divider()
        HStack {
            title("Route candidates")
            Spacer()
            Text(node.alternatives.count.formatted()).monospacedDigit()
        }
        hint(node.phase == "review" ? "Choose reviewers for manual review. Mandatory review requires the full route." :
            "Choose a model to add an alternative. One agent runs this step.")
        if node.owners.contains("route") && node.alternatives.isEmpty { hint("Select at least one integration.") }
        ForEach(Array(Set(targets + node.alternatives)).sorted(), id: \.self) { key in integration(key, node) }
        if node.owners.contains("route") {
            Divider()
            effort(field(\.effort, "inherit"), field(\.levels, []))
        }
    }

    @ViewBuilder private func links(_ node: WorkflowStep) -> some View {
        if node.phase == "review" {
            title("Review of")
            Picker(ui("Review of"), selection: Binding(get: { step?.reviews ?? "" }, set: { id in
                change { n in
                    n.reviews = id.isEmpty ? nil : id
                    if !id.isEmpty && !n.requires.contains(id) { n.requires.append(id) }
                }
            })) {
                Text(ui("Choose…")).tag("")
                ForEach(nodes.filter { $0.id != selected }) { Text($0.id).tag($0.id) }
            }.labelsHidden()
        }
        title("Prerequisites")
        hint("This step waits for accepted results from the selected nodes.")
        if nodes.count == 1 { hint("Add another node to connect it.") }
        ForEach(nodes.filter { $0.id != selected }) { other in
            let linked = node.requires.contains(other.id)
            HStack {
                Toggle(other.id, isOn: Binding(get: { linked }, set: { on in
                    change { $0.setPrerequisite(other.id, enabled: on) }
                    source = ""; replacing = nil
                })).toggleStyle(.checkbox)
                Spacer()
                if linked {
                    Button(ui("Reconnect")) { source = other.id; replacing = selected }
                }
            }
        }
        Divider()
        title("Next steps")
        let children = nodes.filter { $0.requires.contains(node.id) }
        if children.isEmpty { hint("No outgoing links") }
        ForEach(children) { child in Button(child.id) { select(child.id) } }
    }

    var inspector: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(ui("Node settings")).font(.headline)
                Spacer()
                if let node = step {
                    Button(ui("Remove"), role: .destructive) {
                        document.edit { $0.replace(node.id, with: nil) }
                        select(nodes.first?.id ?? "")
                    }
                }
            }
            Picker(ui("Node"), selection: Binding(get: { selected }, set: { select($0) })) {
                Text(ui("Select a node")).tag("")
                ForEach(nodes) { Text($0.id).tag($0.id) }
            }.labelsHidden().frame(maxWidth: .infinity)
            if let node = step {
                Picker(ui("Node settings"), selection: $section) {
                    Text(ui("Task")).tag(0)
                    Text(ui("Agents")).tag(1)
                    Text(ui("Links")).tag(2)
                }.pickerStyle(.segmented).labelsHidden()
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        switch section {
                        case 1: agents(node)
                        case 2: links(node)
                        default: task(node)
                        }
                    }.padding(.trailing, 10).padding(.vertical, 4)
                }.id(node.id + "-\(section)")
            } else {
                hint("Select a card to edit its task, agents and links.")
                Spacer()
            }
        }.frame(width: 350)
    }
}
