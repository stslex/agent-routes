import Foundation
import Testing
@testable import AgentRoutes

private func people() -> [Doc] {
    (0..<100).map { i in
        .object(["id": .id(), "integration": .string("test"),
                 "model": i % 2 == 0 ? .null : .string("synthetic"),
                 "effort": i % 3 == 0 ? .null : .string("high")])
    }
}

@MainActor @Test func bothEditorsRoundTripThroughRust() async throws {
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
    let engine = root.appendingPathComponent("target/debug/agent-routes")
    let fm = FileManager.default
    try #require(fm.isExecutableFile(atPath: engine.path), "Run cargo build --locked before swift test")
    let home = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let config = home.appendingPathComponent(".config/agent-routes")
    try fm.createDirectory(at: config, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: home) }
    try """
    {"version":2,"name":"Fixture","timeout_minutes":10,"tray":false,
     "targets":{"test":{"name":"Offline","kind":"codex"}},"routes":{},"workflows":{}}
    """.write(to: config.appendingPathComponent("config.json"), atomically: true, encoding: .utf8)
    let env = ["HOME": home.path, "XDG_CONFIG_HOME": home.path + "/.config",
               "XDG_STATE_HOME": home.path + "/.state", "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1"]
    let panel = Panel(engine: PanelPipe(executable: engine, environment: env))
    await panel.call("load")
    try #require(panel.error.isEmpty, "\(panel.error)")
    let route = panel.routes, workflow = panel.workflows
    route.key = "team"
    route.draft["name"] = .string("Team")
    var members = people()
    members[1]["instructions"] = .string("Only me")
    members.swapAt(1, 99)
    route.draft["participants"] = .array(members)
    workflow.key = "inspect"
    workflow.draft["name"] = .string("Inspect")
    let direct = people()
    workflow.draft["graph"]["nodes"] = .array([.object([
        "id": .string("check"), "outcome": .string("Inspect"), "acceptance": .string("Report"),
        "phase": .string("review"), "participants": .array(direct),
        "reads": .array([.string(" file "), .string("")])
    ])])
    let delta = NodeMouseView.translation(from: CGPoint(x: 100, y: 140), to: CGPoint(x: 148, y: 117))
    workflow.draft["layout"]["check"] = GraphCanvas.coordinates(CGPoint(x: 85, y: 40), by: delta)
    panel.integrations.draft["name"] = .string("Edited during draft")
    for session in [panel.integrations, route, workflow] {
        await session.save(panel, remove: false)
        try #require(panel.error.isEmpty && !session.dirty, "\(panel.error)")
    }
    let reopened = Panel(engine: PanelPipe(executable: engine, environment: env))
    await reopened.call("load")
    try #require(reopened.error.isEmpty, "\(reopened.error)")
    let graph = reopened.workflows.draft
    let node = graph["graph"]["nodes"][0]
    #expect(graph["layout"]["check"] == .array([.number(65), .number(35)]))
    #expect(node["reads"] == .array([.string("file")]))
    let saved = reopened.routes.draft["participants"].list
    #expect(saved.last?["instructions"].str == "Only me")
    #expect(saved.filter { !$0["instructions"].str.isEmpty }.count == 1)
    for (from, to) in [(members, saved), (direct, node["participants"].list)] {
        try #require(to.count == 100)
        #expect(Set(to.map { $0["id"].str }).count == 100)
        for k in ["id", "model", "effort", "integration"] {
            #expect(from.map { $0[k] } == to.map { $0[k] })
        }
    }
}

@Test func updatesRequireStableExactAssetAndDigest() throws {
    func release(_ version: String, host: String = "github.com", draft: Bool = false,
                 pre: Bool = false, size: Int = 64, formats: [String] = ["zip"]) throws -> Release {
        let assets = try formats.map { format in
            let name = "AgentRoutes-\(version)-macos26-arm64.\(format)"
            let url = try #require(URL(string: "https://\(host)/stslex/agent-routes/releases/download/macos-v\(version)/\(name)"))
            return Release.Asset(name: name, browser_download_url: url, digest: "sha256:" + String(repeating: "a", count: size))
        }
        return Release(tag_name: "macos-v" + version, draft: draft, prerelease: pre, assets: assets)
    }
    let list = try [release("1.0.10", formats: ["dmg", "zip"]), release("1.0.11", formats: ["dmg"]),
                    release("1.0.9"), release("1.1.0", draft: true),
                    release("1.2.0", pre: true), release("2.0.0", host: "invalid.example"),
                    release("2.1.0", size: 63), release("3.01.0")]
    #expect(Release.latest(list, after: "1.0.8")?.version == "1.0.10")
    #expect(list[0].asset?.name == "AgentRoutes-1.0.10-macos26-arm64.zip")
    #expect(Release.latest(list, after: "1.0.10") == nil)
    #expect(Release.latest(list, after: "invalid") == nil)
    #expect(throws: Problem.self) { try list[0].verify(Data("damaged archive".utf8)) }
}

@Test func replacementCanBeReversedInTemporaryDirectory() throws {
    let fm = FileManager.default
    let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: dir, withIntermediateDirectories: false)
    defer { try? fm.removeItem(at: dir) }
    let a = dir.appendingPathComponent("current"), b = dir.appendingPathComponent("staged")
    try Data("old".utf8).write(to: a)
    try Data("new".utf8).write(to: b)
    try Release.swap(a, b)
    #expect(try Data(contentsOf: a) == Data("new".utf8))
    try Release.swap(a, b)
    #expect(try Data(contentsOf: a) == Data("old".utf8))
}
