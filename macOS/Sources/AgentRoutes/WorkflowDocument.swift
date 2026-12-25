import Foundation

struct WorkflowStep: Codable, Equatable, Identifiable {
    var id: String
    var outcome = "Expected result"
    var acceptance = "Check evidence"
    var phase = "investigate"
    var owners = ["self"]
    var alternatives: [String] = []
    var models: [String: String]?
    var requires: [String] = []
    var reads: [String] = []
    var writes: [String] = []
    var host_paths: Bool?
    var effort = "inherit"
    var levels: [String] = []
    var reviews: String?
    var optional = false

    // Model IDs use byte identity, just like the picker and the engine. Swift's
    // normal String comparison treats two Unicode spellings as equivalent.
    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.id == rhs.id && lhs.outcome == rhs.outcome && lhs.acceptance == rhs.acceptance &&
            lhs.phase == rhs.phase && lhs.owners == rhs.owners && lhs.alternatives == rhs.alternatives &&
            lhs.requires == rhs.requires && lhs.reads == rhs.reads && lhs.writes == rhs.writes &&
            lhs.host_paths == rhs.host_paths &&
            lhs.effort == rhs.effort && lhs.levels == rhs.levels && lhs.reviews == rhs.reviews &&
            lhs.optional == rhs.optional && lhs.models?.mapValues { Array($0.utf8) } == rhs.models?.mapValues { Array($0.utf8) }
    }

    mutating func chooseHostPaths(_ enabled: Bool) {
        host_paths = enabled && phase == "implement" ? true : nil
        if host_paths == true { writes = [] }
    }

    mutating func setPrerequisite(_ id: String, enabled: Bool) {
        if enabled {
            if !requires.contains(id) { requires.append(id) }
        } else {
            requires.removeAll { $0 == id }
            if reviews == id { reviews = nil }
        }
    }

    mutating func chooseModel(_ id: String, for key: String) {
        if !owners.contains("route") { owners.append("route") }
        if !alternatives.contains(key) { alternatives.append(key) }
        var values = models ?? [:]
        values[key] = id.isEmpty ? nil : id
        models = values.isEmpty ? nil : values
    }

    mutating func reconcileAlternatives() {
        if !owners.contains("route") {
            alternatives = []
            effort = "inherit"
            levels = []
        }
        let retained = models?.filter { alternatives.contains($0.key) } ?? [:]
        models = retained.isEmpty ? nil : retained
    }
}

struct WorkflowGraph: Codable, Equatable {
    var version = 1
    var id = "workflow"
    var nodes: [WorkflowStep] = []

    // Keep an unfinished comma while the user is typing. Normalize at submission.
    var prepared: Self {
        var graph = self
        func paths(_ values: [String]) -> [String] {
            values.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
        }
        for i in graph.nodes.indices {
            graph.nodes[i].reads = paths(graph.nodes[i].reads)
            graph.nodes[i].writes = paths(graph.nodes[i].writes)
        }
        return graph
    }
}

struct WorkflowDocument: Codable, Equatable {
    var graph = WorkflowGraph()
    var layout: [String: [Int]] = [:]

    func validChoices(_ choices: [String: String]) -> [String: String] {
        var retained: [String: String] = [:]
        for node in graph.nodes {
            guard let choice = choices[node.id] else { continue }
            if node.alternatives.contains(choice) || (choice != "route" && node.owners.contains(choice)) {
                retained[node.id] = choice
            }
        }
        return retained
    }

    mutating func replace(_ key: String, with step: WorkflowStep?) {
        guard let i = graph.nodes.firstIndex(where: { $0.id == key }) else { return }
        if let step { graph.nodes[i] = step } else { graph.nodes.remove(at: i) }
        guard key != step?.id else { return }
        let position = layout.removeValue(forKey: key)
        if let step { layout[step.id] = position }
        for j in graph.nodes.indices {
            graph.nodes[j].requires = graph.nodes[j].requires.compactMap { $0 == key ? step?.id : $0 }
            if graph.nodes[j].reviews == key { graph.nodes[j].reviews = step?.id }
        }
    }

    mutating func link(_ from: String, to: String?, replacing old: String? = nil) {
        guard from != to else { return }
        if let index = graph.nodes.firstIndex(where: { $0.id == old }) {
            graph.nodes[index].setPrerequisite(from, enabled: false)
        }
        if let index = graph.nodes.firstIndex(where: { $0.id == to }),
           !graph.nodes[index].requires.contains(from) {
            graph.nodes[index].requires.append(from)
            if graph.nodes[index].phase == "review" && graph.nodes[index].reviews == nil {
                graph.nodes[index].reviews = from
            }
        }
    }
}

struct WorkflowHistory {
    private(set) var value: WorkflowDocument
    private(set) var past: [WorkflowDocument] = []
    private(set) var future: [WorkflowDocument] = []

    init(_ value: WorkflowDocument = WorkflowDocument()) {
        self.value = value
    }

    mutating func saved(_ normalized: WorkflowDocument) {
        value = normalized
    }

    mutating func edit(_ change: (inout WorkflowDocument) -> Void) {
        let previous = value
        change(&value)
        guard value != previous else { return }
        if past.count == 80 { past.removeFirst() }
        past.append(previous)
        future.removeAll()
    }
    mutating func undo() {
        guard let last = past.popLast() else { return }
        future.append(value)
        value = last
    }
    mutating func redo() {
        guard let next = future.popLast() else { return }
        past.append(value)
        value = next
    }
}

struct WorkflowRecipient: Codable, Equatable {
    var group = "shared"
    var model: String?
    var profile_skills: Bool?
    var keyring_account: String?
    var phases = ["investigate"]
    var preference = 0
    var mode = "inherit"
    var levels: [String] = []
}

struct WorkflowPolicy: Codable, Equatable {
    var version = 1
    var host = ""
    var mode = "commands"
    var workflow: String?
    var native = "managed"
    var graph: String?
    var library: String?
    var routes: [String] = []
    var targets: [String: WorkflowRecipient] = [:]
    var groups: [String: Int] = [:]
    var parallel = 2
    var calls = 4
    var recipes: [String] = []

    mutating func set(_ id: String, recipient: WorkflowRecipient?) {
        targets[id] = recipient
        let used = Set(targets.values.map(\.group))
        groups = groups.filter { used.contains($0.key) }
        for name in used where groups[name] == nil { groups[name] = 1 }
    }
}

struct WorkflowOverview: Decodable {
    struct HostOption: Decodable, Identifiable, Equatable {
        let id, name: String
        let allowed: Bool
        let capabilities: [String: Bool]?
    }
    struct Destination: Decodable {
        let integration, budget, freshness, availability, issue: String
        let supported: [String]
        let quota: WorkflowQuota?
        let canRefreshQuota: Bool?
    }
    struct Run: Decodable {
        let title, detail: String
        let handle, state, host: String?
        let generation: Int?
    }
    struct Proposal: Decodable {
        let scope, detail: String
        let draft: String?
        let version: Int?
        let active: Bool?
        let body: [String: String]
    }
    let status: String
    let commandsBlocked: Bool?
    let commandScope: String?
    let host: String?
    let hosts: [HostOption]?
    let policy: WorkflowPolicy
    let catalog: [Destination]
    let runs: [Run]
    let workflows: [String]?
    let proposals: [Proposal]
}

struct WorkflowInspection: Decodable {
    struct HostChange: Decodable {
        struct Reservation: Decodable {
            let handle, host, state: String
            let generation: Int
        }
        let from, to: String
        let active_reservations: [Reservation]
    }
    let stamp, project, scope: String
    let revision: String?
    let current: WorkflowPolicy?
    let host_change: HostChange?
    let proposed: WorkflowPolicy
    let recipients: [String: String]
}

struct WorkflowSimulation: Decodable {
    struct Result: Decodable {
        let task, state: String
        let missing: [String]
        let members: [String]?
        let models: [String: String]?
        let host_options: [String: [String: [String]]]?
        let quota: WorkflowQuota?

        func modelLabel(_ key: String) -> String {
            guard let options = host_options?[key] else { return models?[key] ?? ui("Unknown") }
            let choices = options.keys.sorted().map { model in
                model + " (" + (options[model] ?? []).map(uiLabel).joined(separator: ", ") + ")"
            }
            return ui("Host choice") + " · " + choices.joined(separator: ", ")
        }
    }
    let nodes: [Result]
    let notice: String?
}

struct WorkflowQuota: Decodable {
    let label: String
}

struct DeliverySummary: Decodable {
    struct Selector: Decodable, Identifiable {
        let id: String
        var check, variant, test, environment: String

        init() {
            id = "new-" + UUID().uuidString
            check = ""
            variant = "default"
            test = ""
            environment = ""
        }

        private enum CodingKeys: String, CodingKey { case id, check, variant, test, environment }

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: CodingKeys.self)
            id = try values.decode(String.self, forKey: .id)
            check = try values.decode(String.self, forKey: .check)
            variant = try values.decode(String.self, forKey: .variant)
            test = try values.decode(String?.self, forKey: .test) ?? ""
            environment = try values.decode(String?.self, forKey: .environment) ?? ""
        }

        var payload: [String: Any] {
            ["id": id, "check": check, "variant": variant,
             "test": test.isEmpty ? NSNull() : test as Any,
             "environment": environment.isEmpty ? NSNull() : environment as Any]
        }
    }

    struct Criterion: Decodable, Identifiable {
        let id, title, detail, next: String
        let text, tasks, checks, reviews: String
        let selectors: [Selector]
        let required, manual, canAccept, removed: Bool
    }
    struct Renewal: Decodable {
        let task, handle: String
        let generation: Int
    }
    let workflow, title, detail, intent, proof: String
    let revision: String?
    let rows: [Criterion]
    struct Replacement: Decodable {
        let handle, task, detail, proof: String
        let generation: Int

        var acceptance: [String: Any] {
            ["handle": handle, "task": task, "generation": generation, "replacementProof": proof]
        }
    }
    let replacements: [Renewal]
    let replacement: Replacement?
    let renew: [Renewal]
}
