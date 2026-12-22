import SwiftUI

extension Integration {
    var modelLabel: String {
        if host_choice { return ui("Host choice") }
        return model.isEmpty ? ui("Unbound model") : model
    }
}

extension Route {
    func modelLabel(_ id: String, target: Integration?) -> String {
        if host_choice { return ui("Host choice") }
        return member_models[id] ?? target?.modelLabel ?? ui("Unbound")
    }
}

@MainActor
struct RouteMembers: View {
    @Binding var route: Route
    let targets: [String: Integration]
    @ObservedObject var listings: MemberListings
    let refresh: (String) -> Void
    @State private var active: String?
    @State private var query = ""

    private var available: [String] {
        let added = Set(route.members)
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return targets.keys.filter { id in
            guard !added.contains(id), let target = targets[id] else { return false }
            if term.isEmpty { return true }
            let labels = [id, target.name, target.model, target.clientDescription]
            return labels.contains { $0.localizedCaseInsensitiveContains(term) }
                || listings.rows[route.source(id)]?.choices.contains {
                    $0.name.localizedCaseInsensitiveContains(term) || $0.id.localizedCaseInsensitiveContains(term)
                } == true
        }.sorted()
    }

    var body: some View {
        Section(ui("Integration order") + " · \(route.members.count)") {
            Toggle(ui("Let the host choose agents, models and effort"), isOn: $route.host_choice)
                .toggleStyle(.checkbox)
            if route.host_choice {
                Text(ui("Only these members are available. Required reviews still include everyone."))
                    .font(.callout).foregroundStyle(.secondary)
            }
            if route.members.isEmpty { Text(ui("No integrations selected.")).foregroundStyle(.secondary) }
            ForEach(Array(route.members.enumerated()), id: \.element) { index, id in
                if let target = targets[route.source(id)] {
                    row(id, target, at: index)
                }
            }
            if route.copies != nil {
                Text(ui("Copies will be saved as separate integrations without copying project grants."))
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
        Section(ui("Add integrations")) {
            if targets.keys.contains(where: { !route.members.contains($0) }) {
                TextField(ui("Filter integrations"), text: $query, prompt: Text(ui("Search by name, ID or model")))
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { if available.count == 1, let id = available.first { add(id) } }
                if available.isEmpty { Text(ui("No matching integrations.")).foregroundStyle(.secondary) }
                ForEach(available, id: \.self) { id in
                    if let target = targets[id] {
                        Button { add(id) } label: {
                            HStack {
                                Image(systemName: "plus.circle.fill").foregroundStyle(Color.accentColor)
                                Text(target.name).fontWeight(.medium)
                                if id != target.name { Text(id).foregroundStyle(.secondary) }
                                Spacer()
                                Text(route.modelLabel(id, target: target)).foregroundStyle(.secondary)
                            }.contentShape(Rectangle()).lineLimit(1)
                        }.buttonStyle(.plain)
                            .accessibilityLabel(ui("Add to route") + " · " + target.name + " · " + id)
                    }
                }
            } else {
                Text(ui(targets.isEmpty ? "No integrations configured." : "All integrations are in this route."))
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func add(_ id: String) {
        route.addMember(id)
        refresh(id)
        active = id
        query = ""
    }

    private func row(_ id: String, _ target: Integration, at index: Int) -> some View {
        let expanded = active == id
        let choices = listings.rows[route.source(id)]?.choices ?? []
        let problem = ModelRules.routeIssue(route, member: id, integration: target, choices: choices)
        let role = route.review_mode == "specialized" ? route.review_roles[id].map { ui($0.capitalized) } : nil
        let detail = [route.modelLabel(id, target: target), role].compactMap { $0 }.joined(separator: " · ")
        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Button { active = expanded ? nil : id } label: {
                    HStack(spacing: 9) {
                        Image(systemName: expanded ? "chevron.down" : "chevron.right")
                            .font(.caption.bold()).frame(width: 10).foregroundStyle(Color.accentColor)
                        Text("\(index + 1)").monospacedDigit().foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack {
                                Text(target.name).fontWeight(.semibold)
                                if id != target.name { Text(id).foregroundStyle(.secondary) }
                            }
                            Text(detail).font(.callout).foregroundStyle(.secondary)
                        }.lineLimit(1)
                        Spacer(minLength: 2)
                        if problem != nil { Image(systemName: "exclamationmark.triangle").foregroundStyle(.orange) }
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain).help(ui("Inspect integration") + " · " + detail)
                Group {
                    Button(ui("Add another copy for a different model"), systemImage: "plus.circle") {
                        active = route.duplicate(id, targets: targets)
                        refresh(route.source(id))
                    }.help(ui("Add another copy for a different model"))
                    Button(ui("Move Up"), systemImage: "arrow.up") { route.members.swapAt(index, index - 1) }
                        .disabled(index == 0).help(ui("Move Up") + " · " + id)
                    Button(ui("Move Down"), systemImage: "arrow.down") { route.members.swapAt(index, index + 1) }
                        .disabled(index + 1 == route.members.count).help(ui("Move Down") + " · " + id)
                    Button(ui("Remove"), systemImage: "minus.circle") {
                        if expanded { active = nil }
                        route.removeMember(id)
                    }.help(ui("Remove from route") + " · " + id)
                }.labelStyle(.iconOnly).buttonStyle(.borderless)
            }
            if expanded {
                if listings.pending.contains(route.source(id)) {
                    Text(ui("Refreshing models…")).font(.callout).foregroundStyle(.secondary)
                } else if let reason = listings.rows[route.source(id)]?.reason, !reason.isEmpty {
                    Text(ui(reason)).font(.callout).foregroundStyle(.secondary)
                }
                RouteInspector(route: $route, id: id, target: target, choices: choices).id(id)
            }
            if let problem { Text(ui(problem)).font(.callout).foregroundStyle(.red) }
        }.padding(.vertical, 3)
    }
}

private struct RouteInspector: View {
    @Binding var route: Route
    let id: String
    let target: Integration
    let choices: [ModelChoice]
    @State private var manual = false

    private var selection: Binding<String> {
        Binding(get: { route.member_models[id] ?? "" }, set: { route.member_models[id] = $0.isEmpty ? nil : $0 })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if route.host_choice {
                Text(ui("The host chooses from available models for each task.")).foregroundStyle(.secondary)
            } else {
                model
                if !route.delegates(id, to: target) {
                    if target.kind == "zai" {
                        LabeledContent(ui("Reasoning effort"), value: ui("Model default"))
                    } else {
                        effort
                    }
                }
            }
            if route.review_mode == "specialized" {
                Picker(ui("Review focus"), selection: Binding(
                    get: { route.review_roles[id] ?? "" },
                    set: { route.review_roles[id] = $0.isEmpty ? nil : $0 }
                )) {
                    Text(ui("General review")).tag("")
                    ForEach(Route.reviewRoleOptions, id: \.self) { Text(ui($0.capitalized)).tag($0) }
                }
            }
        }.padding(12).background(.quaternary.opacity(0.55), in: RoundedRectangle(cornerRadius: 9))
    }

    @ViewBuilder private var model: some View {
        let inherit = ui("From integration") + " · " + target.modelLabel
        if !choices.isEmpty {
            Picker(ui("Model"), selection: selection) {
                Text(inherit).tag("")
                if let pin = route.member_models[id], !choices.contains(where: { $0.id == pin }) {
                    Text(verbatim: pin).tag(pin)
                }
                ForEach(choices, id: \.id) { choice in
                    Text(verbatim: choice.id).tag(choice.id)
                }
            }
            Button(ui(manual ? "Models" : "Enter an ID manually")) { manual.toggle() }
                .buttonStyle(.link).font(.callout)
        }
        if choices.isEmpty || manual {
            HStack {
                TextField(ui("Model ID"), text: selection, prompt: Text(inherit))
                    .textFieldStyle(.roundedBorder).autocorrectionDisabled()
                    .onChange(of: selection.wrappedValue) { _, _ in
                        if choices.isEmpty { manual = true }
                    }
                if route.member_models[id] != nil {
                    Button(ui("Use integration")) { selection.wrappedValue = "" }
                }
            }
        }
    }

    private var effort: some View {
        let levels = ModelRules.routeLevels(route, member: id, integration: target, choices: choices)
        return VStack(alignment: .leading, spacing: 5) {
            Text(ui("Reasoning effort")).font(.callout.weight(.medium))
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
                    Text(ui("From integration") + " · " + uiLabel(target.effectiveEffort(for: phase))).tag("")
                    if let current, !levels.contains(current) { Text(verbatim: current).tag(current) }
                    ForEach(levels, id: \.self) { Text(uiLabel($0)).tag($0) }
                }
            }
        }
    }
}
