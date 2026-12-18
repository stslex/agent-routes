import AppKit
import SwiftUI

struct Integration: Codable, Equatable {
    enum Phase: String, CaseIterable {
        case implement, investigate, review

        var label: String {
            switch self {
            case .implement: return "Implementation"
            case .investigate: return "Investigation"
            case .review: return "Review"
            }
        }
    }

    var name = ""
    var kind = "hermes"
    var model = ""
    var profile = "work"
    var codex_login: Bool?
    var usesCodex: Bool { kind == "codex" || (kind == "hermes" && codex_login == true) }
    var effort = "high"
    var deep = "max"
    var phase_effort: [String: String] = [:]

    static let kinds = ["hermes", "agy", "codex", "opencode", "zai"]
    static func label(_ id: String) -> String {
        ["hermes": "Hermes", "agy": "Antigravity", "codex": "Codex", "opencode": "OpenCode 2",
         "zai": "Z.ai", "host-opencode": "OpenCode 2", "host-zcode": "ZCode", "zcode": "ZCode"][id] ?? id
    }
    var levels: [String] {
        let options = ["low", "medium", "high", "xhigh"]
        if usesCodex { return options }
        switch kind {
        case "opencode": return ["default"] + options + ["max"]
        case "zai": return ["default"]
        default: return options + ["max"]
        }
    }

    func effectiveEffort(for phase: Phase) -> String {
        phase_effort[phase.rawValue] ?? (phase == .implement ? effort : deep)
    }

    mutating func resetUnsupportedEffort() {
        let options = levels
        let usesDefault = options.first == "default"
        // A provider switch must not opt OpenCode into sending reasoning_effort
        // just because the previous client's fallback happens to be supported.
        if usesDefault || !options.contains(effort) { effort = usesDefault ? "default" : "high" }
        if usesDefault || !options.contains(deep) { deep = usesDefault ? "default" : (usesCodex ? "xhigh" : "max") }
        phase_effort = phase_effort.filter { options.contains($0.value) }
    }
}

extension Integration {
    private enum CodingKeys: CodingKey { case name, kind, model, profile, codex_login, effort, deep, phase_effort }

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        name = try fields.decode(String.self, forKey: .name)
        kind = try fields.decode(String.self, forKey: .kind)
        model = try fields.decode(String.self, forKey: .model)
        profile = try fields.decode(String.self, forKey: .profile)
        codex_login = try fields.decodeIfPresent(Bool.self, forKey: .codex_login)
        effort = try fields.decode(String.self, forKey: .effort)
        deep = try fields.decode(String.self, forKey: .deep)
        phase_effort = try fields.decodeIfPresent([String: String].self, forKey: .phase_effort) ?? [:]
    }
}

struct Route: Codable, Equatable {
    var name = ""
    var members: [String] = []
    var limit = 2
    var enabled = true
    var review_policy = "always"
    var review_mode = "independent"
    var review_roles: [String: String] = [:]
    var member_effort: [String: [String: String]] = [:]
    var public_instructions = ""

    static let reviewRoleOptions = ["correctness", "architecture", "security", "testing", "performance"]

    mutating func removeMember(_ id: String) {
        members.removeAll { $0 == id }
        review_roles[id] = nil
        member_effort[id] = nil
    }
}

extension Route {
    private enum CodingKeys: CodingKey {
        case name, members, limit, enabled, review_policy, review_mode, review_roles, member_effort, public_instructions
    }

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        name = try fields.decode(String.self, forKey: .name)
        members = try fields.decode([String].self, forKey: .members)
        limit = try fields.decode(Int.self, forKey: .limit)
        enabled = try fields.decode(Bool.self, forKey: .enabled)
        review_policy = try fields.decodeIfPresent(String.self, forKey: .review_policy) ?? "always"
        review_mode = try fields.decodeIfPresent(String.self, forKey: .review_mode) ?? "independent"
        review_roles = try fields.decodeIfPresent([String: String].self, forKey: .review_roles) ?? [:]
        member_effort = try fields.decodeIfPresent([String: [String: String]].self, forKey: .member_effort) ?? [:]
        public_instructions = try fields.decodeIfPresent(String.self, forKey: .public_instructions) ?? ""
    }
}

struct ProjectPolicy: Codable, Equatable {
    var hosts = [String]()
    var workers = [String: String]()
}

struct Catalog: Codable, Equatable {
    var name = "Agent Routes"
    var targets: [String: Integration] = [:]
    var routes: [String: Route] = [:]
    var projects: [String: Bool] = [:]
    var access: [String: [String]] = [:]
    var policies: [String: ProjectPolicy] = [:]
    var timeout_minutes = 30
    var tray = true
}

struct Host: Decodable, Identifiable {
    let id, name, path, state, message: String
}

struct Step: Decodable {
    let time: Double
    let tool, file, state: String
}

enum FindingDecision: String, CaseIterable {
    case unchecked, confirmed, duplicate
    case falsePositive = "false_positive"

    var label: String {
        switch self {
        case .unchecked: return "Unchecked"
        case .confirmed: return "Confirmed"
        case .duplicate: return "Duplicate"
        case .falsePositive: return "False positive"
        }
    }
}

struct Finding: Decodable, Identifiable {
    let id, label: String
    let decision: String?
    var savedDecision: FindingDecision? { decision.flatMap(FindingDecision.init(rawValue:)) }
}

struct Details: Decodable {
    let locked, review_incomplete: Bool?
    let completed, count: Int?
    let reviewSummary: String?
    let root, report, draft, patch, sha256, issue, tokenSummary: String?
    let steps: [Step]?
    let changed: [String]?
    let total: Int?
    let findings: [Finding]?

    func editableFindings(for worker: Worker) -> [Finding]? {
        guard worker.phase == "review", worker.state == "done",
              !worker.locked, locked != true, report != nil else { return nil }
        return findings
    }
}

struct Worker: Decodable, Identifiable {
    let key, run, name, host, project, route, task, phase, state, effort: String
    let model, tool, error, proposal, tokenSummary, review_role: String?
    let worker, count, completed, used, size, duration: Int
    let diff_bytes: Int?
    let live, locked: Bool
    let review_incomplete: Bool?
    let started: Double
    let steps: [Step]
    var id: String { key }
    var origin: String { "\(host)  →  \(project)  ·  \(route)" }
    var color: Color {
        switch state {
        case "done": return .green
        case "failed", "interrupted": return .red
        case "cancelled": return .secondary
        default: return .accentColor
        }
    }
    var symbol: String {
        switch state {
        case "done": return "checkmark.circle.fill"
        case "failed", "interrupted": return "exclamationmark.triangle.fill"
        case "cancelled": return "stop.circle"
        default: return "waveform.circle.fill"
        }
    }
    var elapsed: String {
        let seconds = live ? max(0, Int(Date().timeIntervalSince1970 - started)) : duration
        return seconds >= 3600 ? String(format: "%d:%02d:%02d", seconds/3600, seconds/60%60, seconds%60)
                               : String(format: "%d:%02d", seconds/60, seconds%60)
    }
}

struct Snapshot: Decodable {
    var workers: [Worker] = []
    var failed = false
    var active: Int { workers.filter(\.live).count }
    var menu: [Worker] { Array(workers.prefix(max(6, active))) }
}

struct Problem: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

private struct Reply<T: Decodable>: Decodable {
    let value: T?
    let error: String?
}

// One serialized request at a time. Never retry a write when a reply is lost.
actor Engine {
    private var process: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var buffer = Data()
    static let cli = Bundle.main.resourceURL!.appendingPathComponent("engine/agent-routes")
    let executable: URL
    let environment: [String: String]?
    init(executable: URL = Engine.cli, environment: [String: String]? = nil) {
        self.executable = executable
        self.environment = environment
    }

    private func start() throws {
        let child = Process(), requests = Pipe(), replies = Pipe()
        child.executableURL = executable
        child.environment = environment ?? ProcessInfo.processInfo.environment
        child.arguments = ["_panel"]
        child.currentDirectoryURL = URL(fileURLWithPath: "/")
        child.standardInput = requests
        child.standardOutput = replies
        child.standardError = FileHandle.nullDevice
        try child.run()
        process = child
        input = requests.fileHandleForWriting
        output = replies.fileHandleForReading
        buffer.removeAll()
    }

    func call<T: Decodable>(_ action: String, _ args: [String: Any] = [:]) throws -> T {
        if process?.isRunning != true { try start() }
        var body = args
        body["action"] = action
        let request = try JSONSerialization.data(withJSONObject: body)
        try input?.write(contentsOf: request + Data([10]))
        while !buffer.contains(10) {
            guard let output else { throw Problem("Missing engine output.") }
            var descriptor = pollfd(fd: output.fileDescriptor, events: Int16(POLLIN), revents: 0)
            guard poll(&descriptor, 1, 15000) > 0 else {
                process?.terminate()
                process = nil
                throw Problem("The local engine timed out. Reload to reconnect.")
            }
            let part = output.availableData
            guard !part.isEmpty else {
                process = nil
                throw Problem("The local engine stopped. Reload and check the settings.")
            }
            buffer.append(part)
        }
        let end = buffer.firstIndex(of: 10)!
        let line = buffer[..<end]
        buffer.removeSubrange(...end)
        let reply = try JSONDecoder().decode(Reply<T>.self, from: line)
        guard let value = reply.value else { throw Problem(reply.error ?? "Missing reply.") }
        return value
    }
}

enum Page: String, CaseIterable, Identifiable {
    case activity = "Activity", routes = "Routes", targets = "Integrations"
    case projects = "Projects", hosts = "MCP Hosts", preferences = "Settings"
    var id: Self { self }
    var symbol: String {
        switch self {
        case .activity: return "waveform.path.ecg"
        case .routes: return "point.3.connected.trianglepath.dotted"
        case .targets: return "cpu"
        case .projects: return "folder"
        case .hosts: return "cable.connector"
        case .preferences: return "gearshape"
        }
    }
}

@MainActor
final class Store: ObservableObject {
    let engine = Engine()
    @Published var catalog = Catalog()
    @Published var loaded = false
    @Published var hosts: [Host] = []
    @Published var snapshot = Snapshot()
    @Published private(set) var selection: String?
    @Published private(set) var details: Details?
    @Published private(set) var findingSaves: Set<String> = []
    @Published var page: Page = .activity
    @Published var issue: String?
    @Published var notice: String?
    var selected: Worker? { snapshot.workers.first { $0.key == selection } }
    var reveal: (Page) -> Void = { _ in }

    func load() async {
        do {
            catalog = try await engine.call("load")
            loaded = true
            hosts = try await engine.call("hosts")
            issue = nil
        } catch { issue = error.localizedDescription }
    }

    func refresh(reloadDetails: Bool = false) async {
        do {
            snapshot = try await engine.call("activity")
            if selected == nil, selection != snapshot.workers.first?.id {
                setSelection(snapshot.workers.first?.id)
            }
            if page == .activity, let worker = selected,
               reloadDetails || worker.live || details == nil || worker.state != lastState ||
                worker.locked != lastLocked || worker.proposal != lastProposal ||
                worker.tokenSummary != lastTokenSummary {
                await inspect(worker)
            }
        } catch { issue = error.localizedDescription }
    }

    private var lastState = ""
    private var lastLocked = false
    private var lastProposal: String?
    private var lastTokenSummary: String?
    private var inspectionID: UUID?

    private func inspect(_ worker: Worker, afterFindingSave: Bool = false) async {
        guard worker.id == selection, afterFindingSave || !findingSaves.contains(worker.id) else { return }
        let request = UUID()
        inspectionID = request
        do {
            let info: Details = try await engine.call("inspect", worker.args)
            guard inspectionID == request, worker.id == selection else { return }
            details = info
            lastState = worker.state
            lastLocked = worker.locked
            lastProposal = worker.proposal
            lastTokenSummary = worker.tokenSummary
        } catch {
            guard inspectionID == request, worker.id == selection else { return }
            if afterFindingSave { details = nil } // Don't re-enable controls with pre-save decisions.
            issue = error.localizedDescription
        }
    }

    private func setSelection(_ id: String?) {
        inspectionID = nil
        selection = id
        details = nil
    }

    func select(_ worker: Worker) {
        setSelection(worker.id)
        Task { await inspect(worker) }
    }

    func setFinding(_ decision: FindingDecision, for finding: Finding, on worker: Worker) {
        guard let current = selected, current.id == worker.id, !findingSaves.contains(current.id),
              let saved = details?.editableFindings(for: current)?.first(where: { $0.id == finding.id })?.savedDecision,
              saved == finding.savedDecision, saved != decision else { return }
        findingSaves.insert(current.id)
        inspectionID = nil // Ignore any inspection that started before the write.
        var args = current.args
        args["id"] = finding.id
        args["decision"] = decision.rawValue
        Task {
            defer { findingSaves.remove(current.id) }
            var saveIssue: String?
            do {
                let saved: Bool = try await engine.call("setFinding", args)
                if !saved { throw Problem("The local engine did not save the decision.") }
            } catch {
                saveIssue = "Could not save finding decision: \(error.localizedDescription)"
            }
            // Even a lost reply might have committed the decision. Re-read, but never retry the write.
            if let selected, selected.id == current.id { await inspect(selected, afterFindingSave: true) }
            if let saveIssue { issue = saveIssue }
        }
    }

    func perform(_ action: String, _ args: [String: Any] = [:]) {
        Task {
            do {
                if action == "install" {
                    hosts = try await engine.call(action, args)
                    notice = "MCP installed. Start a new session in the host."
                } else {
                    let _: Bool = try await engine.call(action, args)
                    if action == "sync" { notice = "Route skills are up to date." }
                    details = nil
                    await refresh()
                }
            } catch { issue = error.localizedDescription }
        }
    }

    func save<T: Encodable>(_ group: String, original: String?, key: String, value: T, remove: Bool = false) async throws {
        let object = try JSONSerialization.jsonObject(with: JSONEncoder().encode(value))
        let edit: [String: Any] = ["group": group, "operation": remove ? "remove" : original == nil ? "add" : "edit",
                                   "original": original ?? key, "key": key, "data": object]
        catalog = try await engine.call("save", ["edit": edit])
    }
}

extension Worker {
    var args: [String: Any] { ["run": run, "worker": worker] }
}
