import Foundation
import SwiftUI

struct ModelChoice: Decodable, Equatable {
    enum Source: String, Decodable {
        case example, saved, listing, confirmed

        var label: String {
            switch self {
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

    func label(savedLocally: Bool) -> String {
        let title = name.utf8.elementsEqual(id.utf8) || name.isEmpty ? id : "\(name) · \(id)"
        let saved = savedLocally && source != .saved ? " · Saved locally" : ""
        return "\(title) · \(source.label)\(saved)"
    }
}

struct ModelDiscovery: Decodable, Equatable {
    let choices: [ModelChoice]
    let reason: String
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
        localChoices.contains { $0.source == .saved && $0.id.utf8.elementsEqual(id.utf8) }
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
            if !request.refresh { localChoices = discovery.choices }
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
        if target.model.isEmpty { return "Choose a model or enter its exact ID." }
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

    static func unsupportedPhases(for target: Integration, levels: [String]) -> [Integration.Phase] {
        Integration.Phase.allCases.filter { !levels.contains(target.effectiveEffort(for: $0)) }
    }

    static func unsupportedRouteEfforts(in routes: [String: Route], member: String?, levels: [String]) -> [String] {
        guard let member else { return [] }
        return routes.keys.sorted().flatMap { id -> [String] in
            guard let route = routes[id], route.members.contains(member), let overrides = route.member_effort[member] else {
                return []
            }
            return Integration.Phase.allCases.compactMap { phase in
                guard let effort = overrides[phase.rawValue], !levels.contains(effort) else { return nil }
                return "$\(id) · \(phase.label): \(effort)"
            }
        }
    }

    static func canSave(_ target: Integration, choice: ModelChoice?, routes: [String: Route], member: String?) -> Bool {
        let levels = allowedLevels(for: target, choice: choice)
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

    var body: some View {
        let selected = state.choice(for: model)
        Section("Model") {
            if !state.choices.isEmpty {
                Menu("Choose model") {
                    ForEach(Array(state.choices.enumerated()), id: \.offset) { _, choice in
                        Button {
                            model = choice.id
                        } label: {
                            Text(verbatim: choice.label(savedLocally: state.isSavedLocally(choice.id)))
                        }
                    }
                }
            }
            TextField(["opencode", "zai"].contains(kind) ? "Provider/model" : "Model ID", text: $model,
                      prompt: Text("Enter ID manually"))
                .autocorrectionDisabled()
                .help("Enter an exact model ID manually or choose one from the list.")
            if !model.isEmpty {
                let origin = savedID?.utf8.elementsEqual(model.utf8) == true ? "Saved integration ID" : nil
                let provenance = selected?.label(savedLocally: state.isSavedLocally(model)) ?? "Entered ID"
                note([origin, provenance].compactMap { $0 }.joined(separator: " · "))
                if selected?.levels.isEmpty != false { note("Model-specific reasoning levels are unknown.") }
            }
            if loading {
                ProgressView(state.pending?.refresh == true ? "Refreshing models…" : "Reading local model choices…")
                    .controlSize(.small)
            } else if let error = state.error {
                note("Could not load models: \(error) You can enter an ID manually.")
            } else if let reply = state.reply {
                if !reply.reason.isEmpty { note(reply.reason) }
                if state.choices.isEmpty { note("No model choices found. Enter an exact ID manually.") }
            }
            note("Opening this editor or changing client settings reads local choices only. Refresh may contact your client or provider and use quota. No project files or prompts are sent.")
            Button("Refresh models", action: refresh).disabled(!canRefresh)
                .help("May contact your client or provider and use quota. No project files or prompts are sent.")
            note("Choices do not verify that you are signed in, that a model will run, or how much quota remains.")
        }
    }

    private func note(_ text: String) -> some View {
        Text(verbatim: text).font(.callout).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }
}
