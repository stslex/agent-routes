import Foundation

/// A lossless value document keeps optional fields and unknown metadata intact across edits.
enum Doc: Codable, Equatable, Sendable {
    case object([String: Doc]), array([Doc]), string(String), number(Int), decimal(Double), bool(Bool), null
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let i = try? c.decode(Int.self) { self = .number(i) }
        else if let n = try? c.decode(Double.self) { self = .decimal(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([Doc].self) { self = .array(a) }
        else { self = .object(try c.decode([String: Doc].self)) }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let v): try c.encode(v)
        case .decimal(let v): try c.encode(v)
        case .number(let v): try c.encode(v)
        case .string(let v): try c.encode(v)
        case .array(let v): try c.encode(v)
        case .object(let v): try c.encode(v)
        }
    }
    var str: String { if case let .string(s) = self { return s }; return "" }
    var int: Int { if case let .number(n) = self { return n }; return 0 }
    var yes: Bool { self == .bool(true) }
    var list: [Doc] {
        get { if case let .array(a) = self { return a }; return [] }
        set { self = .array(newValue) }
    }
    var fields: [String: Doc] { if case let .object(o) = self { return o }; return [:] }
    subscript(_ key: String) -> Doc {
        get { fields[key] ?? .null }
        set { var d = fields; d[key] = newValue; self = .object(d) }
    }
    subscript(_ index: Int) -> Doc {
        get { list.indices.contains(index) ? list[index] : .null }
        set { if list.indices.contains(index) { list[index] = newValue } }
    }
    var formatted: String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        return (try? String(decoding: encoder.encode(self), as: UTF8.self)) ?? ""
    }
    static func id() -> Doc { .string(UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")) }
    var normalizedPaths: Doc {
        var copy = self
        for index in self["graph"]["nodes"].list.indices {
            for key in ["reads", "writes"] {
                let values = self["graph"]["nodes"][index][key].list
                copy["graph"]["nodes"][index][key] = .array(values.map {
                    .string($0.str.trimmingCharacters(in: .whitespacesAndNewlines))
                }.filter { !$0.str.isEmpty })
            }
        }
        return copy
    }
    static func validStepID(_ text: String) -> Bool {
        text.wholeMatch(of: /[a-z][a-z0-9-]{0,39}/) != nil
    }
    /// Update the node, its incoming references and its position as one undoable edit.
    mutating func updateStep(at index: Int, with replacement: Doc?) {
        var nodes = self["graph"]["nodes"].list
        guard nodes.indices.contains(index) else { return }
        let old = nodes[index]["id"]
        let new = replacement?["id"]
        if var step = replacement {
            guard new == old || (Self.validStepID(step["id"].str) && !nodes.contains(where: { $0["id"] == new })) else { return }
            if step["legacy_native"].yes && (step["lead"].yes || !step["routes"].list.isEmpty || !step["participants"].list.isEmpty) {
                step["legacy_native"] = .bool(false)
            }
            if step["phase"] != .string("implement") {
                step["writes"] = .array([])
                step["host_paths"] = .bool(false)
            } else if step["host_paths"].yes {
                step["writes"] = .array([])
            }
            if step["reviews"] != .null &&
                (step["phase"] != .string("review") || !step["requires"].list.contains(step["reviews"])) {
                step["reviews"] = .null
            }
            nodes[index] = step
        } else {
            nodes.remove(at: index)
        }
        if new != old {
            for i in nodes.indices {
                if nodes[i]["requires"].list.contains(old) {
                    nodes[i]["requires"] = .array(nodes[i]["requires"].list.compactMap { $0 == old ? new : $0 })
                }
                if nodes[i]["reviews"] == old { nodes[i]["reviews"] = new ?? .null }
            }
            var layout = self["layout"].fields
            if let point = layout.removeValue(forKey: old.str), let new { layout[new.str] = point }
            self["layout"] = .object(layout)
        }
        self["graph"]["nodes"] = .array(nodes)
    }
    mutating func duplicate(_ index: Int) {
        guard list.indices.contains(index) else { return }
        var copy = self[index]
        copy["id"] = Self.id()
        list.insert(copy, at: index + 1)
    }
}

struct Problem: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct EngineDisconnected: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

// One serialized request at a time. Never retry a write when a reply is lost.

actor PanelPipe {
    private var process: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var serial = 0
    static var bundledEngine: URL { Bundle.main.resourceURL!.appendingPathComponent("engine/agent-routes") }
    private let executable: URL
    private let timeout: UInt64
    private let environment: [String: String]?

    init(executable: URL = PanelPipe.bundledEngine, environment: [String:String]? = nil,
         timeout: UInt64 = 15_000_000_000) {
        self.executable = executable
        self.environment = environment
        self.timeout = timeout
    }

    private func waitForExit() -> Bool {
        let deadline = DispatchTime.now().uptimeNanoseconds + 250_000_000
        while process?.isRunning == true {
            guard DispatchTime.now().uptimeNanoseconds < deadline else { return false }
            Thread.sleep(forTimeInterval: 0.01)
        }
        return true
    }

    private func start() throws {
        // Never start a new writer until the previous child has exited.
        guard waitForExit() else { throw Problem("The previous local engine is still stopping.") }
        let child = Process(), requests = Pipe(), replies = Pipe()
        child.executableURL = executable
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = (env["PATH"] ?? "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"
        child.environment = environment ?? env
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
        // A stopped process or one ignoring SIGTERM can otherwise wedge all future polls.
        if let process, !waitForExit(), process.isRunning {
            kill(process.processIdentifier, SIGKILL)
        }
    }

    // Slow reads must not serialize saves and activity behind a provider.
    nonisolated func makeReader(timeout: UInt64? = nil) -> PanelPipe {
        PanelPipe(executable: executable, environment: environment, timeout: timeout ?? self.timeout)
    }

    // Scanning history can take longer than an activity poll. Use a short-lived
    // reader so switching tabs never cancels a save on the main connection.
    nonisolated func usage(_ args: [String: Doc]) async throws -> Doc {
        let reader = makeReader(timeout: 60_000_000_000)
        return try await reader.readUsage(args)
    }

    private func readUsage(_ args: [String: Doc]) throws -> Doc {
        defer { disconnect() }
        return try send("analytics", args)
    }

    func send(_ action: String, _ args: [String: Doc], deadlineAfter: UInt64? = nil) throws -> Doc {
        try Task.checkCancellation()
        serial += 1
        var doc = Doc.object(args)
        doc["action"] = .string(action)
        doc["id"] = .number(serial)
        doc["version"] = .number(2)
        let request = try JSONEncoder().encode(doc)
        let reply: Doc
        do {
            if process?.isRunning != true || input == nil { try start() }
            // Once ACP starts, allow the bounded request to populate the cache
            // and clean up its sandbox even if the integration view disappears.
            let discovery = action == "models" && args["connection"]?["kind"].str == "agy"
            let polling = !discovery && ["activity", "load", "hosts", "models", "events", "analytics"].contains(action)
            reply = try exchange(request, polling: polling,
                                 timeout: deadlineAfter ?? timeout)
            guard reply["id"].int == serial, reply["version"].int == 2,
                  reply.fields["value"] != nil || reply["error"] != .null else {
                throw Problem("Protocol mismatch")
            }
        } catch {
            disconnect()
            if error is CancellationError { throw error }
            throw EngineDisconnected(error.localizedDescription)
        }
        if reply["error"] != .null { throw Problem(reply["error"].str) }
        return reply["value"]
    }

    private func exchange(_ request: Data, polling: Bool, timeout: UInt64) throws -> Doc {
        guard let input, let output else { throw Problem("Missing engine connection.") }
        let deadline = DispatchTime.now().uptimeNanoseconds + timeout
        let line = request + Data([10])
        try line.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                try waitForPipe(input, events: Int16(POLLOUT), deadline: deadline, polling: polling)
                let count = write(input.fileDescriptor, bytes.baseAddress!.advanced(by: sent), bytes.count - sent)
                if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard count > 0 else { throw Problem("Could not send a request to the local engine.") }
                sent += count
            }
        }
        var response = Data()
        var part = [UInt8](repeating: 0, count: 8192)
        while true {
            try waitForPipe(output, events: Int16(POLLIN), deadline: deadline, polling: polling)
            let count = part.withUnsafeMutableBytes { read(output.fileDescriptor, $0.baseAddress, $0.count) }
            if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard count >= 0 else { throw Problem("Could not read the local engine reply.") }
            guard count > 0 else { throw Problem("The local engine closed the connection.") }
            guard response.count + count <= 64 * 1024 * 1024 else { throw Problem("Local engine reply too large.") }
            let chunk = part.prefix(count)
            if let end = chunk.firstIndex(of: 10) {
                guard end == count - 1 else { throw Problem("Unexpected data after the local engine reply.") }
                response.append(contentsOf: chunk[..<end])
                break
            }
            response.append(contentsOf: chunk)
        }
        return try JSONDecoder().decode(Doc.self, from: response)
    }

    private func waitForPipe(_ pipe: FileHandle, events: Int16, deadline: UInt64, polling: Bool) throws {
        var descriptor = pollfd(fd: pipe.fileDescriptor, events: events, revents: 0)
        while true {
            if polling { try Task.checkCancellation() }
            let now = DispatchTime.now().uptimeNanoseconds
            guard now < deadline else { throw Problem("The local engine stopped responding.") }
            let remaining = Int32((deadline - now + 999_999) / 1_000_000)
            let ready = poll(&descriptor, 1, polling ? min(remaining, 100) : remaining)
            if ready < 0 && errno == EINTR { continue }
            if ready < 0 { throw Problem("Could not poll the local engine connection.") }
            if ready == 0 { continue }
            return
        }
    }
}
