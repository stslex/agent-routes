import Foundation
import SwiftUI

struct ModelChoice: Decodable, Equatable {
    enum Source: String, Decodable {
        case example, saved, listing, confirmed, hint

        var label: String {
            switch self {
            case .hint: return "Local hint · unverified"
            case .example: return "Example"
            case .saved: return "Saved locally"
            case .listing: return "Listed by client or provider"
            case .confirmed: return "Confirmed by discovery"
            }
        }
    }

    let id, name: String
    let source: Source
    let levels: [String]
    var savedDefault: Bool? = nil

    func label(savedLocally: Bool) -> String {
        let title = name.utf8.elementsEqual(id.utf8) || name.isEmpty ? id : "\(name) · \(id)"
        let saved = savedLocally && source != .saved ? " · " + ui("Saved locally") : ""
        return "\(title) · \(ui(source.label))\(saved)"
    }
}

struct ModelDiscovery: Decodable, Equatable {
    let choices: [ModelChoice]
    let reason: String
    var cache: String? = nil
}

@MainActor
final class MemberListings: ObservableObject {
    @Published var rows = [String: ModelDiscovery]()
    private struct Context: Hashable {
        let session: UUID
        let kind, profile: String
        let codexLogin, googleLogin: Bool

        init(_ target: Integration, session: UUID) {
            self.session = session
            kind = target.kind
            profile = target.kind == "hermes" ? target.profile : "default"
            codexLogin = target.codex_login == true
            googleLogin = target.google_login == true
        }
    }

    @Published private var requests = [Context: Set<String>]()
    var pending: Set<String> { Set(requests.values.joined()) }

    func refresh(_ key: String, store: Store) {
        guard let session = store.session, let target = store.catalog.targets[key] else { return }
        let context = Context(target, session: session)
        if requests[context] != nil {
            requests[context]?.insert(key)
            return
        }
        let saved = store.catalog.targets
        requests[context] = Set(saved.keys.filter { id in
            saved[id].map { Context($0, session: session) == context } == true
        })
        Task {
            defer { requests[context] = nil }
            guard store.session == session else { return }
            do {
                let fresh = try await store.memberOptions(key)
                guard store.session == session else { return }
                rows.merge(fresh) { _, new in new }
                // A copy saved during discovery can join its source's request.
                for id in requests[context] ?? [] where saved[id] == nil {
                    if let copy = store.catalog.targets[id],
                       let source = fresh.keys.first(where: { saved[$0] == copy }) {
                        rows[id] = fresh[source]
                    }
                }
            } catch is CancellationError {
                return
            } catch {
                guard store.session == session else { return }
                for id in requests[context] ?? [] {
                    guard let current = store.catalog.targets[id],
                          Context(current, session: session) == context else { continue }
                    rows[id] = ModelDiscovery(choices: rows[id]?.choices ?? [], reason: "Could not refresh model choices.")
                }
            }
        }
    }
}

struct ModelLookup: Equatable {
    let kind, profile: String
    let codexLogin, googleLogin: Bool
    let session, revision: UUID

    init(target: Integration, session: UUID, revision: UUID) {
        kind = target.kind
        profile = target.profile
        codexLogin = target.codex_login == true
        googleLogin = target.google_login == true
        self.session = session
        self.revision = revision
    }
}

struct ModelPickerState {
    struct Request: Equatable {
        let id = UUID()
        let lookup: ModelLookup
        let refresh: Bool

        var args: [String: Any] {
            ["kind": lookup.kind, "profile": lookup.profile, "codex_login": lookup.codexLogin,
             "google_login": lookup.googleLogin, "refresh": refresh]
        }
    }

    private(set) var lookup: ModelLookup?
    private(set) var pending: Request?
    private(set) var reply: ModelDiscovery?
    private(set) var error: String?
    private var localChoices: [ModelChoice] = []

    var choices: [ModelChoice] {
        // Keep local choices if a refresh only lists a subset or returns no models.
        var seen = Set<Data>()
        return ((reply?.choices ?? []) + localChoices).filter { seen.insert(Data($0.id.utf8)).inserted }
    }

    func isSavedLocally(_ id: String) -> Bool {
        localChoices.contains { ($0.source == .saved || $0.savedDefault == true) && $0.id.utf8.elementsEqual(id.utf8) }
    }

    func choice(for id: String) -> ModelChoice? {
        choices.first { $0.id.utf8.elementsEqual(id.utf8) }
    }

    mutating func begin(_ lookup: ModelLookup, refresh: Bool) -> Request {
        if self.lookup != lookup { self = Self() }
        self.lookup = lookup
        let request = Request(lookup: lookup, refresh: refresh)
        pending = request
        error = nil
        return request
    }

    mutating func finish(_ request: Request, result: Result<ModelDiscovery, Error>) {
        guard pending == request else { return }
        pending = nil
        switch result {
        case .success(let discovery):
            if !request.refresh || discovery.cache != nil { localChoices = discovery.choices }
            reply = discovery
        case .failure(let failure): error = failure.localizedDescription
        }
    }
}

enum ModelRules {
    static func profileIsValid(_ profile: String) -> Bool {
        profile.range(of: #"\A[a-z][a-z0-9-]{0,39}\z"#, options: .regularExpression) != nil
    }

    static func modelIssue(_ target: Integration) -> String? {
        if target.model.isEmpty { return nil }
        // Validate the literal ID, not a trimmed or case-normalized spelling.
        guard target.model.range(of: #"\A[\w./:+-]{1,100}\z"#, options: .regularExpression) != nil else {
            return "Use an exact model ID (up to 100 characters, no spaces)."
        }
        if target.kind == "opencode" || target.kind == "zai" {
            guard target.model.range(of: #"\A[\p{L}\p{N}_][\p{L}\p{N}_.-]*(?:/[\p{L}\p{N}_.+:-]+)+\z"#,
                                     options: .regularExpression) != nil else {
                return "Choose provider/model, including the provider ID."
            }
            let provider = target.model.split(separator: "/").first
            let isZai = provider == "zai" || provider == "zai-coding-plan"
            if target.kind == "zai" && !isZai { return "Use zai/model or zai-coding-plan/model." }
            if target.kind == "opencode" && isZai { return "Choose the Z.ai client for zai/model or zai-coding-plan/model." }
        }
        return nil
    }

    static func allowedLevels(for target: Integration, choice: ModelChoice?) -> [String] {
        guard let choice, choice.id.utf8.elementsEqual(target.model.utf8), !choice.levels.isEmpty else {
            return target.levels // An empty list means unknown, not that every effort is rejected.
        }
        // OpenCode's default omits reasoning_effort; Z.ai never sends it.
        return target.levels.filter { $0 == "default" || choice.levels.contains($0) }
    }

    static func routeLevels(_ route: Route, member: String, integration: Integration,
                            choices: [ModelChoice]) -> [String] {
        var scoped = integration
        scoped.model = route.member_models[member] ?? integration.model
        let choice = choices.first { $0.id.utf8.elementsEqual(scoped.model.utf8) }
        return allowedLevels(for: scoped, choice: choice)
    }

    static func routeIssue(_ route: Route, member: String, integration: Integration,
                           choices: [ModelChoice]) -> String? {
        var scoped = integration
        if let model = route.member_models[member] {
            scoped.model = model
            if let issue = modelIssue(scoped) { return issue }
        }
        guard !route.delegates(member, to: integration) else { return nil }
        let levels = routeLevels(route, member: member, integration: integration, choices: choices)
        for phase in Integration.Phase.allCases {
            let override = route.member_effort[member]?[phase.rawValue]
            if (override != nil || route.member_models[member] != nil)
                && !levels.contains(override ?? integration.effectiveEffort(for: phase)) {
                return "Check phase efforts for this model."
            }
        }
        return nil
    }

    static func unsupportedPhases(for target: Integration, levels: [String]) -> [Integration.Phase] {
        Integration.Phase.allCases.filter { !levels.contains(target.effectiveEffort(for: $0)) }
    }

    static func unsupportedRouteEfforts(in routes: [String: Route], member: String?, levels: [String]) -> [String] {
        guard let member else { return [] }
        return routes.keys.sorted().flatMap { id -> [String] in
            guard let route = routes[id], !route.host_choice, route.members.contains(member), route.member_models[member] == nil,
                  let overrides = route.member_effort[member] else {
                return []
            }
            return Integration.Phase.allCases.compactMap { phase in
                guard let effort = overrides[phase.rawValue], !levels.contains(effort) else { return nil }
                return "$\(id) · \(phase.label): \(effort)"
            }
        }
    }

    static func canSave(_ target: Integration, choice: ModelChoice?, routes: [String: Route], member: String?) -> Bool {
        let levels = target.host_choice ? target.levels : allowedLevels(for: target, choice: choice)
        // The engine also validates both stored fallbacks, even when every phase overrides them.
        return profileIsValid(target.profile) && modelIssue(target) == nil
            && (target.codex_login != true || target.kind == "hermes")
            && (target.google_login != true || target.kind == "agy")
            && levels.contains(target.effort) && levels.contains(target.deep)
            && unsupportedPhases(for: target, levels: levels).isEmpty
            && unsupportedRouteEfforts(in: routes, member: member, levels: levels).isEmpty
    }
}

@MainActor
struct ModelPicker: View {
    let kind: String
    @Binding var model: String
    let savedID: String?
    let state: ModelPickerState
    let loading, canRefresh: Bool
    let refresh: () -> Void
    var hostChoice = false

    var body: some View {
        let selected = state.choice(for: model)
        Section(ui("Model")) {
            if hostChoice {
                note(ui("The host chooses from available models for each task."))
            } else {
                if !state.choices.isEmpty {
                    InlineModels(choices: state.choices, selected: model) { model = $0 }
                }
                TextField(ui(["opencode", "zai"].contains(kind) ? "Provider/model" : "Model ID"), text: $model,
                          prompt: Text(ui("Enter ID manually")))
                    .autocorrectionDisabled()
                    .help(ui("Enter an exact model ID manually or choose one from the list."))
                if model.isEmpty {
                    note(ui("Leave the model blank to set it later in a route or workflow."))
                } else {
                    Button(ui("Clear model")) { model = "" }
                    let origin = savedID?.utf8.elementsEqual(model.utf8) == true ? ui("Saved integration ID") : nil
                    let provenance = selected?.label(savedLocally: state.isSavedLocally(model)) ?? ui("Entered ID")
                    note([origin, provenance].compactMap { $0 }.joined(separator: " · "))
                    if savedID != model {
                        let origin = savedID.flatMap { $0.isEmpty ? nil : $0 }.map { $0 + " → " } ?? ui("New integration") + " · "
                        note(origin + model + ". " + ui("Review grants in Projects and renew any workflow policy after saving."))
                    }
                    if selected?.levels.isEmpty != false { note(ui("Model-specific reasoning levels are unknown.")) }
                }
            }
            if loading {
                ProgressView(ui(state.pending?.refresh == true ? "Refreshing models…" : "Reading local model choices…"))
                    .controlSize(.small)
            } else if let error = state.error {
                note(ui("Could not load models.") + " " + error + " " + ui("You can enter an ID manually."))
            } else if let reply = state.reply {
                if reply.cache == "expired" {
                    note(ui("Cached IDs only · levels expired. Refresh to verify."))
                } else if reply.cache != nil && reply.reason.isEmpty {
                    note(ui("Listing cached for one hour."))
                }
                if !reply.reason.isEmpty { note(ui(reply.reason)) }
                if state.choices.isEmpty { note(ui("No model choices available.")) }
            }
            note(ui("Opening this editor or changing client settings reads local choices only. Refresh may contact your client or provider and use quota. No project files or prompts are sent."))
            Button(ui("Refresh models"), action: refresh).disabled(!canRefresh)
                .help(ui("May contact your client or provider and use quota. No project files or prompts are sent."))
            note(ui("Choices do not verify that you are signed in, that a model will run, or how much quota remains."))
        }
    }

    private func note(_ text: String) -> some View {
        Text(verbatim: text).font(.callout).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }
}

@MainActor
struct InlineModels: View {
    let choices: [ModelChoice]
    let selected: String
    var inheritLabel: String? = nil
    var included = true
    var manualEntry = false
    let pick: (String) -> Void
    @State private var draft = ""

    private var canPin: Bool {
        draft.range(of: #"\A[\w./:+-]{1,100}\z"#, options: .regularExpression) != nil
    }

    private func pinDraft() {
        guard canPin else { return }
        pick(draft)
        draft = ""
    }

    private var ids: [String] {
        var values = choices.map(\.id)
        if inheritLabel != nil {
            if !selected.isEmpty && !values.contains(where: { $0.utf8.elementsEqual(selected.utf8) }) {
                values.insert(selected, at: 0)
            }
            values.insert("", at: 0)
        }
        return values
    }

    private func title(_ id: String) -> String {
        if id.isEmpty { return ui("Auto") + " · " + (inheritLabel ?? "") }
        let prefix = inheritLabel == nil ? "" : ui(included && selected.utf8.elementsEqual(id.utf8) ? "Pinned" : "Pin") + " · "
        guard let item = choices.first(where: { $0.id.utf8.elementsEqual(id.utf8) }) else { return prefix + id }
        if inheritLabel == nil { return item.label(savedLocally: item.savedDefault == true) }
        return prefix + (item.name == id ? id : id + " · " + item.name) + (item.source == .hint ? " · " + ui("unverified") : "")
    }

    private func row(_ id: String) -> some View {
        let active = included && selected.utf8.elementsEqual(id.utf8)
        let inherited = inheritLabel != nil && id.isEmpty
        let hint = inheritLabel == nil ? "" : ui(inherited ? "Follows the source as it changes." : "Pins this exact model ID.")
        return Button { pick(id) } label: {
            HStack {
                Image(systemName: active ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(active ? Color.accentColor : Color.secondary)
                if inherited {
                    Image(systemName: "arrow.turn.down.right").accessibilityHidden(true)
                }
                Text(verbatim: title(id)).fontWeight(inherited ? .semibold : nil)
                    .lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 7).frame(height: 27)
            .background(active ? Color.accentColor.opacity(0.14) : Color.clear,
                        in: RoundedRectangle(cornerRadius: 5))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help(title(id)).accessibilityValue(active ? "Selected" : "")
        .accessibilityHint(Text(verbatim: hint))
    }

    private var modelList: some View {
        let values = ids
        return ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    ForEach(Array(values.enumerated()), id: \.offset) { index, id in
                        row(id).id(index)
                    }
                }
            }
            .frame(height: CGFloat(min(values.count, 5) * 28))
            .onChange(of: values, initial: true) { _, rows in
                if included, let index = rows.firstIndex(where: { $0.utf8.elementsEqual(selected.utf8) }) {
                    reader.scrollTo(index)
                }
            }
        }
    }

    var body: some View {
        if inheritLabel != nil {
            VStack(alignment: .leading, spacing: 4) {
                Text(verbatim: ui("Automatic follows settings. Pin a model to keep using its ID."))
                    .font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                modelList
                if manualEntry {
                    HStack {
                        TextField(ui("Exact model ID"), text: $draft)
                            .textFieldStyle(.roundedBorder).autocorrectionDisabled()
                            .onSubmit { pinDraft() }
                        Button(ui("Pin")) { pinDraft() }.disabled(!canPin)
                    }
                }
            }
        } else {
            modelList
        }
    }
}
