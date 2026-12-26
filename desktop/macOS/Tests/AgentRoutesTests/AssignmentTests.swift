import Foundation
import SwiftUI
import Testing
@testable import AgentRoutes

@Test func assignmentDependencyChangesShareValidationAndCanRepairBrokenLinks() {
    func node(_ id: String, requires: [String] = []) -> Doc {
        .object(["id": .string(id), "requires": .array(requires.map(Doc.string))])
    }
    let plan = node("plan")
    let build = node("build", requires: ["plan"])
    var review = node("review", requires: ["build"])
    review["reviews"] = .string("build")
    let graph = [plan, build, review]
    let start = WorkflowDependencies(step: plan, nodes: graph)
    for id in ["plan", "build", "review", "missing"] {
        var target = plan
        #expect(!start.canAdd(id))
        #expect(!start.set(id, included: true, on: &target))
        #expect(target == plan)
    }
    let links = WorkflowDependencies(step: review, nodes: graph)
    #expect(!links.canAdd("build"))
    #expect(links.canAdd("plan"))
    #expect(links.set("plan", included: true, on: &review))
    #expect(!links.set("plan", included: true, on: &review))
    #expect(review["requires"] == .array([.string("build"), .string("plan")]))
    #expect(review["reviews"] == .string("build"))
    #expect(links.set("build", included: false, on: &review))
    #expect(review["requires"] == .array([.string("plan")]))
    #expect(review["reviews"] == .null)

    var invalid = node("plan", requires: ["plan", "missing", "review", "review"])
    let repair = WorkflowDependencies(step: invalid, nodes: [invalid, build, graph[2]])
    for id in ["plan", "missing", "review"] {
        #expect(repair.set(id, included: false, on: &invalid))
    }
    #expect(invalid == plan)
}

@MainActor @Test func assignmentModelCanReturnToLeadWithoutClearingEffort() {
    let editor = EditorSession("workflows")
    editor.draft = .object(["effort": .string("high"), "model": .null])
    let initial = editor.draft
    let model = Binding<Doc>(get: { editor.draft }, set: editor.edit)["model"].optional
    model.wrappedValue = "custom/model"
    let chosen = editor.draft
    #expect(chosen["model"] == .string("custom/model"))
    model.wrappedValue = ""
    #expect(editor.draft == initial)
    #expect(editor.undo == [initial, chosen])
}

@Test func assignmentGroupNamesKeepInternalSpacesAndExistingGroupIdentity() {
    let existing: Doc = .object(["id": .string("existing"), "group": .string(" legacy ")])
    let saved: Doc = .object(["participants": .array([existing])])
    var draft = saved
    draft["participants"] = .array([
        .object(["id": .string("new"), "group": .string("  code review  ")]),
        existing,
        .object(["id": .string("blank"), "group": .string("   ")])
    ])
    let rows = draft.normalizingGroups(since: saved)["participants"]
    #expect(rows[0]["group"] == .string("code review"))
    #expect(rows[1] == existing)
    #expect(rows[2]["group"] == .null)
}

@Test func assignmentDiscoveryIgnoresHiddenPagesAndUnrelatedDraftChanges() throws {
    var connection: Doc = .object(["kind": .string("hermes"), "profile": .string("demo")])
    #expect(ModelDiscovery(connection: connection, visible: false, refresh: 0) == nil)
    let initial = try #require(ModelDiscovery(connection: connection, visible: true, refresh: 0))
    connection["name"] = .string("Just renamed")
    connection["proxy"] = .string("@example")
    connection["keyring_account"] = .string("example")
    #expect(ModelDiscovery(connection: connection, visible: true, refresh: 0) == initial)
    #expect(initial.settings["keyring_account"] == .null)
    #expect(ModelDiscovery(connection: connection, visible: true, refresh: 1) != initial)
    connection["codex_login"] = .bool(true)
    #expect(ModelDiscovery(connection: connection, visible: true, refresh: 0) != initial)
    connection["profile"] = .string("invalid profile")
    #expect(ModelDiscovery(connection: connection, visible: true, refresh: 0) == nil)
}

@Test func assignmentEffortInheritsAndFiltersByPhaseAndModel() {
    var member: Doc = .object(["model": .string("light"), "effort": .string("low")])
    let models: Doc = .object([
        "levels": .array([.string("low"), .string("high"), .string("xhigh")]),
        "model_levels": .object(["light": .array([.string("low"), .string("high")])])
    ])
    #expect(member.permits(phase: "implement"))
    #expect(member.allowedEfforts(in: models) == ["low", "high"])
    member["phase_effort"]["review"] = .string("high")
    #expect(member.effort(for: "review") == "high")
    #expect(member.effort(for: "investigate") == "low")
    member["levels"] = .array([.string("low")])
    #expect(member.unavailablePhases(in: models) == ["review"])
    member["phase_effort"].setMember("review", to: nil)
    #expect(member["phase_effort"] == .object([:]))
    #expect(member.effort(for: "review") == "low")
    member["effort"] = .null
    #expect(member.effort(for: "review").isEmpty)
    member["levels"] = .array([.string("xhigh")])
    member["phases"] = .array([.string("implement")])
    #expect(member.unavailablePhases(in: models) == ["implement"])
    #expect(!member.permits(phase: "review"))
    member["levels"] = .array([])
    #expect(member.unavailablePhases(in: models).isEmpty)
}

@Test func assignmentChangingClientClearsInapplicableFlagsTogether() {
    let source: Doc = .object([
        "kind": .string("hermes"), "profile": .string("lab"),
        "codex_login": .bool(true), "proxy": .string("@local")
    ])
    var next = IntegrationKind.agy.switching(from: source)
    #expect(!next["codex_login"].yes && next["profile"].str.isEmpty)
    #expect(next["proxy"].str == "default")
    next["google_login"] = .bool(true)
    next["keyring_account"] = .string("sample-only")
    let other = IntegrationKind.codex.switching(from: next)
    #expect(!other["google_login"].yes && other["keyring_account"] == .null)
    #expect(IntegrationKind.allCases.filter(\.usesProxy) == [.hermes, .opencode, .zai])
}

#if DEBUG
@MainActor @Test func assignmentLimitsAndOverridesSurviveRouteAndWorkflowEdits() async throws {
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { path, _ in path.deletingLastPathComponent() }
    let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: home) }
    try DemoFixtures.seed(home: home)
    let env = ["HOME": home.path, "CODEX_HOME": home.path, "XDG_CONFIG_HOME": home.path + "/.config",
               "XDG_STATE_HOME": home.path + "/.local/state", "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1"]
    func session() -> Panel {
        Panel(engine: PanelPipe(executable: root.appending(path: "target/debug/agent-routes"), environment: env))
    }
    let panel = session()
    await panel.call("load")
    try #require(panel.error.isEmpty, "\(panel.error)")
    let modelCache = """
    {"models":[{"slug":"fixture","supported_reasoning_levels":[{"effort":"high"},"low"]},{"slug":"hidden","hidden":true}]}
    """
    try Data(modelCache.utf8).write(to: home.appending(path: "models_cache.json"))
    let discovery = try #require(ModelDiscovery(connection: .object(["kind": .string("codex")]), visible: true, refresh: 0))
    let localModels = try await panel.engine.send("models", ["connection": discovery.settings])
    #expect(localModels["models"] == .array([.string("fixture")]))
    #expect(localModels.levels(for: "fixture") == ["low", "high"])

    let settings: [String: Doc] = [
        "group": .string("review"), "model": .string("fixture"), "effort": .string("low"),
        "phase_effort": .object(["review": .string("high")]),
        "phases": .array([.string("implement"), .string("review")]),
        "levels": .array([.string("low"), .string("high")])
    ]
    let nodes = panel.catalog["workflows"]["android"]["graph"]["nodes"].list
    let tests = try #require(nodes.firstIndex { $0["id"].str == "tests" })
    for editor in [panel.routes, panel.workflows] {
        let workflow = editor.group == "workflows"
        editor.load(workflow ? "android" : "work-mixed", panel)
        var record = editor.draft
        var policy = workflow ? record["graph"] : record
        policy["groups"]["review"] = .number(2)
        policy["groups"]["temporary"] = .number(1)
        policy["groups"].setMember("temporary", to: nil)
        policy["limit"] = .number(1000)
        policy["calls"] = .number(Int(UInt32.max))
        if workflow {
            for (key, value) in settings { policy["nodes"][tests]["participants"][0][key] = value }
            policy["nodes"][tests]["participants"][0]["group"] = .string(" review ")
            record["graph"] = policy
        } else {
            for (key, value) in settings { policy["participants"][1][key] = value }
            policy["participants"][1]["group"] = .string(" review ")
            record = policy
        }
        editor.edit(record)
        await editor.save(panel, remove: false)
        try #require(panel.error.isEmpty, "\(panel.error)")
        let snapshot = editor.draft
        editor.draft["name"] = .string("Renamed")
        await editor.save(panel, remove: false)
        try #require(panel.error.isEmpty, "\(panel.error)")
        var expected = snapshot
        expected["name"] = .string("Renamed")
        let reopened = session()
        await reopened.call("load")
        try #require(reopened.error.isEmpty, "\(reopened.error)")
        let entry = reopened.catalog[editor.group][editor.key]
        #expect(entry == expected)
        let saved = workflow ? entry["graph"] : entry
        #expect(saved["groups"] == .object(["review": .number(2)]))
        #expect(saved["limit"].int == 1000 && saved["calls"].int == Int(UInt32.max))
        let member = workflow ? saved["nodes"][tests]["participants"][0] : saved["participants"][1]
        for (key, value) in settings { #expect(member[key] == value) }

        let draft = Binding<Doc>(get: { editor.draft }, set: editor.edit)
        let person = workflow ? draft["graph"]["nodes"][tests]["participants"][0] : draft["participants"][1]
        person["model"].optional.wrappedValue = ""
        await editor.save(panel, remove: false)
        try #require(panel.error.isEmpty, "\(panel.error)")
        await reopened.call("load")
        try #require(reopened.error.isEmpty, "\(reopened.error)")
        let cleared = reopened.catalog[editor.group][editor.key]
        let updated = workflow ? cleared["graph"]["nodes"][tests]["participants"][0] : cleared["participants"][1]
        var expectedMember = member
        expectedMember["model"] = .null
        #expect(updated == expectedMember)
    }
}
#endif
