import AppKit
import Darwin
import Dispatch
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
    var host_choice = false
    var profile = "work"
    var codex_login: Bool?
    var google_login: Bool?
    var proxy = "default"
    var supportsProxy: Bool { ["hermes", "opencode", "zai"].contains(kind) }
    var proxyMode: String { ["default", "direct"].contains(proxy) ? proxy : "custom" }
    var networkLabel: String {
        switch proxy {
        case "default": return ""
        case "direct": return " · Direct"
        default: return proxy.hasPrefix("@") ? " · " + proxy : " · Local proxy"
        }
    }
    var usesCodex: Bool { kind == "codex" || (kind == "hermes" && codex_login == true) }
    var effort = "high"
    var deep = "max"
    var phase_effort: [String: String] = [:]

    static func copyID(_ key: String, reserved: Set<String>) -> String {
        var index = 2
        while true {
            let suffix = "-\(index)"
            let id = String(key.prefix(40 - suffix.count)) + suffix
            if !reserved.contains(id) { return id }
            index += 1
        }
    }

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
    private enum CodingKeys: CodingKey { case name, kind, model, host_choice, profile, codex_login, google_login, proxy, effort, deep, phase_effort }

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        name = try fields.decode(String.self, forKey: .name)
        kind = try fields.decode(String.self, forKey: .kind)
        model = try fields.decodeIfPresent(String.self, forKey: .model) ?? ""
        host_choice = try fields.decodeIfPresent(Bool.self, forKey: .host_choice) ?? false
        profile = try fields.decode(String.self, forKey: .profile)
        codex_login = try fields.decodeIfPresent(Bool.self, forKey: .codex_login)
        google_login = try fields.decodeIfPresent(Bool.self, forKey: .google_login)
        proxy = try fields.decodeIfPresent(String.self, forKey: .proxy) ?? "default"
        effort = try fields.decode(String.self, forKey: .effort)
        deep = try fields.decode(String.self, forKey: .deep)
        phase_effort = try fields.decodeIfPresent([String: String].self, forKey: .phase_effort) ?? [:]
    }
}

struct Route: Codable, Equatable {
    var name = ""
    var members: [String] = []
    // Draft only. The engine materializes these IDs atomically with the route.
    var copies: [String: String]?
    func source(_ id: String) -> String { copies?[id] ?? id }

    mutating func duplicate(_ id: String, targets: [String: Integration]) -> String {
        let original = source(id)
        let copy = Integration.copyID(original, reserved: Set(targets.keys).union(members))
        if copies == nil { copies = [:] }
        copies?[copy] = original
        addMember(copy)
        return copy
    }
    var limit = Route.defaultWorkerLimit
    var enabled = true
    var host_choice = false
    var review_policy = "always"
    var review_mode = "independent"
    var review_roles: [String: String] = [:]
    var member_models: [String: String] = [:]
    var member_effort: [String: [String: String]] = [:]
    var public_instructions = ""

    static let defaultWorkerLimit = 2
    static let workerLimitRange = 1...Int(Int32.max)
    static let reviewRoleOptions = ["correctness", "architecture", "security", "testing", "performance"]

    static func workerLimit(from text: String) -> Int? {
        guard let limit = Int(text.trimmingCharacters(in: .whitespacesAndNewlines)),
              workerLimitRange.contains(limit) else { return nil }
        return limit
    }

    func delegates(_ id: String, to target: Integration) -> Bool {
        host_choice || (target.host_choice && member_models[id] == nil)
    }

    mutating func addMember(_ id: String) {
        guard !members.contains(id) else { return }
        members.append(id)
    }

    mutating func removeMember(_ id: String) {
        members.removeAll { $0 == id }
        copies?[id] = nil
        if copies?.isEmpty == true { copies = nil }
        review_roles[id] = nil
        member_models[id] = nil
        member_effort[id] = nil
    }
}

extension Route {
    private enum CodingKeys: CodingKey {
        case name, members, copies, limit, enabled, host_choice, review_policy, review_mode, review_roles, member_models, member_effort, public_instructions
    }

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        name = try fields.decode(String.self, forKey: .name)
        members = try fields.decode([String].self, forKey: .members)
        limit = try fields.decode(Int.self, forKey: .limit)
        enabled = try fields.decode(Bool.self, forKey: .enabled)
        host_choice = try fields.decodeIfPresent(Bool.self, forKey: .host_choice) ?? false
        review_policy = try fields.decodeIfPresent(String.self, forKey: .review_policy) ?? "always"
        review_mode = try fields.decodeIfPresent(String.self, forKey: .review_mode) ?? "independent"
        review_roles = try fields.decodeIfPresent([String: String].self, forKey: .review_roles) ?? [:]
        member_models = try fields.decodeIfPresent([String: String].self, forKey: .member_models) ?? [:]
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
    var grant_groups: [String: ProjectPolicy]?
    var allow_all: Bool?
    var allowAll: Bool {
        get { allow_all == true }
        set { allow_all = newValue }
    }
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
    let missingReviewers, retrySummary, attemptSummary: String?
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
    let never_started: Bool?
    let started: Double
    let steps: [Step]
    let blocked_requests: Int?
    let guidance: WorkerErrorGuidance?
    var id: String { key }
    var isQueued: Bool { state == "queued" }
    var blockedRequestsCount: Int { max(0, blocked_requests ?? 0) }
    var stopActionTitle: String? {
        guard live else { return nil }
        return isQueued ? "Cancel queued task" : "Stop worker"
    }
    var origin: String { "\(host)  →  \(project)  ·  \(route)" }
    var assignment: String { "#\(worker) · \(run.prefix(6))" }
    func errorContext(phaseLabel: String) -> String {
        var parts = ["\(name) #\(worker)"]
        if let model, !model.isEmpty { parts.append(model) }
        if !phaseLabel.isEmpty { parts.append(phaseLabel) }
        if !route.isEmpty, route != name { parts.append(route) }
        return parts.joined(separator: " · ")
    }
    var color: Color {
        switch state {
        case "done": return .green
        case "failed", "interrupted": return .red
        case "queued", "cancelled": return .secondary
        default: return .accentColor
        }
    }
    var symbol: String {
        switch state {
        case "done": return "checkmark.circle.fill"
        case "failed", "interrupted": return "exclamationmark.triangle.fill"
        case "queued": return "clock"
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
    var queued: Int { workers.filter { $0.live && $0.isQueued }.count }
    var running: Int { active - queued }
    var activitySummary: String { activityCounts.joined(separator: " · ") }
    var activityCounts: [String] {
        let waiting = queued
        return waiting == 0 ? ["\(active) active"] : ["\(active - waiting) running", "\(waiting) queued"]
    }
    var statusSymbol: String {
        if failed { return "exclamationmark.triangle" }
        return running == 0 && queued > 0 ? "clock" : "arrow.triangle.branch"
    }
    var statusTitle: String {
        let count = running
        return count == 0 ? "" : " \(count)"
    }
    var menu: [Worker] {
        let live = workers.filter(\.live)
        var rows = live.filter { !$0.isQueued } + live.filter(\.isQueued)
        if rows.count < 6 { rows += workers.lazy.filter { !$0.live }.prefix(6 - rows.count) }
        return rows
    }
    func canStopRun(for worker: Worker, count: Int? = nil) -> Bool {
        let total = count ?? worker.count
        return total > 1 && workers.contains { $0.run == worker.run && $0.live }
    }
}

struct WorkerErrorGuidance: Decodable, Equatable {
    let title, action, destination: String
    var actionLabelKey: String? {
        switch destination {
        case "integrations": return "Open Integrations"
        case "projects": return "Open Projects"
        case "settings": return "Open Settings"
        case "refresh": return "Refresh"
        default: return nil
        }
    }

    static let missing = WorkerErrorGuidance(title: "Run data unavailable",
        action: "Refresh Activity to reload this run.", destination: "refresh")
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

struct EngineDisconnected: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

// One serialized request at a time. Never retry a write when a reply is lost.
actor Engine {
    private var process: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var session: UUID?
    static let cli = Bundle.main.resourceURL!.appendingPathComponent("engine/agent-routes")
    let executable: URL
    let environment: [String: String]?
    init(executable: URL = Engine.cli, environment: [String: String]? = nil) {
        self.executable = executable
        self.environment = environment
    }

    private func start() throws {
        // Do not establish a new write baseline while the old child may still
        // be finishing a request. If it will not exit, let the next poll try again.
        let deadline = DispatchTime.now().uptimeNanoseconds + 250_000_000
        while process?.isRunning == true {
            guard DispatchTime.now().uptimeNanoseconds < deadline else {
                throw Problem("The previous local engine is still stopping.")
            }
            Thread.sleep(forTimeInterval: 0.01)
        }
        let child = Process(), requests = Pipe(), replies = Pipe()
        child.executableURL = executable
        child.environment = environment ?? ProcessInfo.processInfo.environment
        child.arguments = ["_panel"]
        child.currentDirectoryURL = URL(fileURLWithPath: "/")
        child.standardInput = requests
        child.standardOutput = replies
        child.standardError = FileHandle.nullDevice
        #if os(macOS)
        // A child can exit between isRunning and write. Return EPIPE to
        // the caller instead of terminating the app with SIGPIPE.
        guard fcntl(requests.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1) != -1 else {
            throw Problem("Cannot configure the local engine pipe.")
        }
        #endif
        guard fcntl(requests.fileHandleForWriting.fileDescriptor, F_SETFL, O_NONBLOCK) != -1,
              fcntl(replies.fileHandleForReading.fileDescriptor, F_SETFL, O_NONBLOCK) != -1 else {
            throw Problem("Cannot configure the local engine pipes.")
        }
        try child.run()
        process = child
        input = requests.fileHandleForWriting
        output = replies.fileHandleForReading
    }

    private func disconnect() {
        if let process, process.isRunning { process.terminate() }
        try? input?.close()
        try? output?.close()
        input = nil
        output = nil
        session = nil
    }

    func call<T: Decodable>(_ action: String, _ args: [String: Any] = [:]) throws -> T {
        try call(action, args, session: nil)
    }

    // Bind Store requests to the load they were prepared against, even if
    // another load is serviced first by this actor.
    func call<T: Decodable>(_ action: String, _ args: [String: Any] = [:], session expected: UUID?) throws -> T {
        var body = args
        body["action"] = action
        guard JSONSerialization.isValidJSONObject(body) else { throw Problem("Invalid local engine request.") }
        let request = try JSONSerialization.data(withJSONObject: body)
        // Setup reads the saved settings independently and can offer generic
        // prompts even when loading the editable catalog failed.
        let setup = action == "setupOptions" || action == "setupPrompt"
        if input == nil || process?.isRunning != true {
            if input != nil { disconnect() }
            guard action == "load" || (setup && expected == nil) else {
                throw EngineDisconnected("The local engine stopped. Reload settings to reconnect.")
            }
            do { try start() } catch { throw EngineDisconnected(error.localizedDescription) }
        }
        if action == "load" {
            // A failed reload must not leave Python's previous catalog usable.
            session = nil
        } else if expected != nil || (!setup && action != "activity") {
            guard let session else { throw EngineDisconnected("Reload settings before using the local engine.") }
            if let expected, expected != session {
                throw EngineDisconnected("Settings were reloaded. Review the current values and try again.")
            }
        }
        let reply: Result<T, Problem>
        do {
            reply = try exchange(request)
        } catch {
            disconnect()
            throw EngineDisconnected(error.localizedDescription)
        }
        let value = try reply.get()
        if action == "load" { session = expected ?? UUID() }
        return value
    }

    // A single actor turn keeps concurrent member lookups from invalidating
    // each other's probe sessions between loading and reading the catalog.
    func memberOptions(_ key: String, catalog: Catalog) throws -> [String: ModelDiscovery] {
        let token = UUID()
        let saved: Catalog = try call("load", session: token)
        guard saved.targets[key] == catalog.targets[key] else { throw CancellationError() }
        let rows: [String: ModelDiscovery] = try call("modelOptions", ["refresh": key], session: token)
        return rows.filter { id, _ in saved.targets[id] == catalog.targets[id] }
    }

    private func exchange<T: Decodable>(_ request: Data) throws -> Result<T, Problem> {
        guard let input, let output else { throw Problem("Missing engine connection.") }
        let deadline = DispatchTime.now().uptimeNanoseconds + 15_000_000_000
        let line = request + Data([10])
        try line.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                try waitForPipe(input, events: Int16(POLLOUT), deadline: deadline)
                let count = write(input.fileDescriptor, bytes.baseAddress!.advanced(by: sent), bytes.count - sent)
                if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard count > 0 else { throw Problem("Could not send a request to the local engine.") }
                sent += count
            }
        }
        var response = Data()
        var part = [UInt8](repeating: 0, count: 8192)
        while true {
            try waitForPipe(output, events: Int16(POLLIN), deadline: deadline)
            let count = part.withUnsafeMutableBytes { read(output.fileDescriptor, $0.baseAddress, $0.count) }
            if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard count >= 0 else { throw Problem("Could not read the local engine reply.") }
            guard count > 0 else { throw Problem("The local engine closed the connection.") }
            let chunk = part.prefix(count)
            if let end = chunk.firstIndex(of: 10) {
                guard end == count - 1 else { throw Problem("Unexpected data after the local engine reply.") }
                response.append(contentsOf: chunk[..<end])
                break
            }
            response.append(contentsOf: chunk)
        }
        let reply: Reply<T>
        do { reply = try JSONDecoder().decode(Reply<T>.self, from: response) }
        catch { throw Problem("Invalid local engine reply: \(error.localizedDescription)") }
        switch (reply.value, reply.error) {
        case (let value?, nil): return .success(value)
        case (nil, let error?):
            return .failure(Problem(error.isEmpty ? "The local engine returned an error without a message." : error))
        default: throw Problem("Invalid local engine reply: expected a value or an error.")
        }
    }

    private func waitForPipe(_ pipe: FileHandle, events: Int16, deadline: UInt64) throws {
        var descriptor = pollfd(fd: pipe.fileDescriptor, events: events, revents: 0)
        while true {
            let now = DispatchTime.now().uptimeNanoseconds
            guard now < deadline else { throw Problem("The local engine stopped responding.") }
            let ready = poll(&descriptor, 1, Int32((deadline - now + 999_999) / 1_000_000))
            if ready < 0 && errno == EINTR { continue }
            if ready < 0 { throw Problem("Could not poll the local engine connection.") }
            if ready == 0 { throw Problem("The local engine stopped responding.") }
            return
        }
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
    let engine: Engine
    // A client may take seconds to answer discovery. Keep the primary pipe
    // available for activity, inspection and cancellation during that time.
    private lazy var probes = Engine(executable: engine.executable, environment: engine.environment)
    init(engine: Engine = Engine()) { self.engine = engine }

    func probe<T: Decodable & Sendable>(_ action: String, _ args: [String: Any], session expected: UUID?) async throws -> T {
        guard let expected, session == expected,
              ["models", "test_connection", "confirm_connection"].contains(action) else {
            throw Problem("Reload settings before checking this integration.")
        }
        let token = UUID()
        let saved: Catalog = try await probes.call("load", session: token)
        try Task.checkCancellation()
        guard session == expected, saved == catalog else {
            throw Problem("Settings changed. Review the saved integration and try again.")
        }
        let result: T = try await probes.call(action, args, session: token)
        guard session == expected, saved == catalog else { throw Problem("Settings changed during the check.") }
        return result
    }
    func memberOptions(_ key: String) async throws -> [String: ModelDiscovery] {
        guard let session else { throw Problem("Reload settings before checking this integration.") }
        let saved = catalog
        let rows = try await probes.memberOptions(key, catalog: saved)
        guard self.session == session else { throw CancellationError() }
        return rows.filter { id, _ in
            saved.targets[id] != nil && saved.targets[id] == catalog.targets[id]
        }
    }

    @Published var catalog = Catalog()
    @Published private(set) var hasCatalog = false
    var loaded: Bool { session != nil }
    @Published var hosts: [Host] = []
    @Published var snapshot = Snapshot()
    @Published private(set) var selection: String?
    @Published private(set) var details: Details?
    @Published private(set) var findingSaves: Set<String> = []
    @Published var page: Page = .activity
    @Published var showsSetupAssistant = false
    @Published var issue: String? {
        didSet {
            if issue == nil, let shownReadIssue { readIssues[shownReadIssue] = nil }
            shownReadIssue = nil // UI and write errors are not owned by a background read.
        }
    }
    @Published var notice: String?
    var selected: Worker? { snapshot.workers.first { $0.key == selection } }
    var reveal: (Page) -> Void = { _ in }

    private enum ReadIssue: CaseIterable, Hashable { case settings, hosts, activity, inspection }
    private var readIssues: [ReadIssue: String] = [:]
    private var shownReadIssue: ReadIssue?
    @Published private(set) var session: UUID?
    private var loading = false
    private var refreshing = false
    private var needsInspection = false
    private var needsHosts = true
    private var savingCatalog = false

    func showSetupAssistant(automatically: Bool = false, defaults: UserDefaults = .standard) {
        guard !automatically || !defaults.bool(forKey: "setupAssistantSeen") else { return }
        showsSetupAssistant = true
        defaults.set(true, forKey: "setupAssistantSeen")
    }

    private func setReadIssue(_ source: ReadIssue, _ message: String?) {
        readIssues[source] = message
        guard issue == nil || shownReadIssue != nil else { return }
        let next = ReadIssue.allCases.first { readIssues[$0] != nil }
        let text = next.flatMap { readIssues[$0] }
        if next != shownReadIssue || text != issue {
            issue = text
            shownReadIssue = next
        }
    }

    @discardableResult
    private func handleDisconnect(_ error: Error, in session: UUID) -> Bool {
        guard error is EngineDisconnected else { return false }
        if self.session == session {
            self.session = nil
            inspectionID = nil
            details = nil
            setReadIssue(.settings, error.localizedDescription)
        }
        return true
    }

    func load() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        session = nil
        inspectionID = nil
        details = nil
        let next = UUID()
        do {
            catalog = try await engine.call("load", session: next)
            session = next
            hasCatalog = true
            needsHosts = true
            setReadIssue(.settings, nil)
        } catch {
            setReadIssue(.settings, error.localizedDescription)
            return
        }
        await refreshHosts(in: next)
    }

    private func refreshHosts(in session: UUID) async {
        do {
            let found: [Host] = try await engine.call("hosts", session: session)
            guard self.session == session else { return }
            hosts = found
            needsHosts = false
            setReadIssue(.hosts, nil)
        } catch {
            if !handleDisconnect(error, in: session), self.session == session {
                setReadIssue(.hosts, error.localizedDescription)
            }
        }
    }

    func refresh(reloadDetails: Bool = false) async {
        if reloadDetails { needsInspection = true }
        guard !loading, !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        if let session {
            if needsHosts { await refreshHosts(in: session) }
        } else {
            await load()
        }
        guard !loading else { return }
        let session = self.session
        do {
            let pinned = selected?.run
            let args = pinned.map { ["selected_run": $0] } ?? [:]
            let current: Snapshot = try await engine.call("activity", args, session: session)
            guard self.session == session, pinned == selected?.run else { return }
            snapshot = current
            setReadIssue(.activity, nil)
            if selected == nil, selection != snapshot.workers.first?.id {
                setSelection(snapshot.workers.first?.id)
            }
            if page == .activity, let worker = selected,
               needsInspection || worker.live || worker.state == "failed" || details == nil || worker.state != lastState ||
                worker.locked != lastLocked || worker.proposal != lastProposal ||
                worker.tokenSummary != lastTokenSummary {
                needsInspection = false
                await inspect(worker)
            }
        } catch {
            if let session, handleDisconnect(error, in: session) { return }
            if self.session == session {
                setReadIssue(.activity, error.localizedDescription)
            }
        }
    }

    private var lastState = ""
    private var lastLocked = false
    private var lastProposal: String?
    private var lastTokenSummary: String?
    private var inspectionID: UUID?

    private func inspect(_ worker: Worker, afterFindingSave: Bool = false) async {
        guard let session, worker.id == selection, afterFindingSave || !findingSaves.contains(worker.id) else { return }
        let request = UUID()
        inspectionID = request
        do {
            let info: Details = try await engine.call("inspect", worker.args, session: session)
            guard self.session == session, inspectionID == request, worker.id == selection else { return }
            details = info
            lastState = worker.state
            lastLocked = worker.locked
            lastProposal = worker.proposal
            lastTokenSummary = worker.tokenSummary
            setReadIssue(.inspection, nil)
        } catch {
            guard !handleDisconnect(error, in: session), self.session == session,
                  inspectionID == request, worker.id == selection else { return }
            details = nil // Don't expose stale findings after a failed read.
            setReadIssue(.inspection, error.localizedDescription)
        }
    }

    private func setSelection(_ id: String?) {
        inspectionID = nil
        selection = id
        details = nil
        setReadIssue(.inspection, nil)
    }

    func select(_ worker: Worker) {
        setSelection(worker.id)
        Task { await inspect(worker) }
    }

    func setFinding(_ decision: FindingDecision, for finding: Finding, on worker: Worker) {
        guard let session, let current = selected, current.id == worker.id, !findingSaves.contains(current.id),
              let saved = details?.editableFindings(for: current)?.first(where: { $0.id == finding.id })?.savedDecision,
              saved == finding.savedDecision, saved != decision else { return }
        findingSaves.insert(current.id)
        inspectionID = nil // Ignore any inspection that started before the write.
        var args = current.args
        args["id"] = finding.id
        args["decision"] = decision.rawValue
        Task {
            defer { findingSaves.remove(current.id) }
            do {
                guard self.session == session else { throw Problem("Settings were reloaded. Review the finding and try again.") }
                let saved: Bool = try await engine.call("setFinding", args, session: session)
                if !saved { throw Problem("The local engine did not save the decision.") }
            } catch {
                handleDisconnect(error, in: session)
                issue = "Could not confirm the finding decision was saved: \(error.localizedDescription)"
            }
            // Re-read if still connected; otherwise the next refresh will do it after loading.
            if self.session == session, let selected, selected.id == current.id {
                await inspect(selected, afterFindingSave: true)
            }
        }
    }

    func perform(_ action: String, _ args: [String: Any] = [:]) {
        guard let session else {
            if issue == nil { issue = "Reload settings before performing this action." }
            return
        }
        Task {
            do {
                guard self.session == session else { throw Problem("Settings were reloaded. Review the current values and try again.") }
                if action == "install" {
                    let found: [Host] = try await engine.call(action, args, session: session)
                    if self.session == session {
                        hosts = found
                        needsHosts = false
                        setReadIssue(.hosts, nil)
                    }
                    notice = "MCP installed. Start a new session in the host."
                } else {
                    let done: Bool = try await engine.call(action, args, session: session)
                    guard done else { throw Problem("The local engine did not complete the action.") }
                    if action == "sync" { notice = "Route skills are up to date." }
                    guard self.session == session else { return }
                    inspectionID = nil
                    details = nil
                    await refresh()
                }
            } catch {
                handleDisconnect(error, in: session)
                issue = error.localizedDescription
            }
        }
    }

    func save<T: Encodable>(_ group: String, original: String?, key: String, value: T, remove: Bool = false) async throws {
        guard let session else { throw Problem("Reload settings before saving.") }
        let object = try JSONSerialization.jsonObject(with: JSONEncoder().encode(value))
        let edit: [String: Any] = ["group": group, "operation": remove ? "remove" : original == nil ? "add" : "edit",
                                   "original": original ?? key, "key": key, "data": object]
        try await writeCatalog("save", ["edit": edit], session: session)
    }

    func writeCatalog(_ action: String, _ args: [String: Any], session: UUID) async throws {
        guard session == self.session else { throw Problem("Settings changed. Review them before saving.") }
        guard !savingCatalog else { throw Problem("Another settings save is in progress.") }
        savingCatalog = true
        defer { savingCatalog = false }
        do {
            let saved: Catalog = try await engine.call(action, args, session: session)
            if self.session == session { catalog = saved }
        } catch {
            if handleDisconnect(error, in: session) {
                let change = action == "importPreset" ? "the route was created" : "settings were saved"
                issue = "Could not confirm \(change). Check before retrying. \(error.localizedDescription)"
            }
            throw error
        }
    }
}

extension Worker {
    var args: [String: Any] { ["run": run, "worker": worker] }
}
