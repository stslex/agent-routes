import Foundation
import Testing
@testable import AgentRoutes

@MainActor @Test func libraryArchiveRestoresSavedEntriesAcrossPanelRestarts() async throws {
    let files = FileManager.default
    let home = files.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? files.removeItem(at: home) }
    let config = home.appending(path: ".config/agent-routes/config.json")
    try files.createDirectory(at: config.deletingLastPathComponent(), withIntermediateDirectories: true)
    let fixture = """
    {
      "version": 2, "name": "Archive", "timeout_minutes": 30, "tray": false,
      "targets": {"local":{"kind":"codex","name":"Saved"}},
      "routes": {"team":{"participants":[{"id":"1000000000000001","integration":"local"}]}},
      "workflows": {
        "inspect":{"name":"Inspect","installed":true,"key":"2000000000000001","layout":{"work":[125,70]},
          "graph":{"kind":"workflow","nodes":[{"id":"work","phase":"investigate","routes":["team"],
            "outcome":"Inspect","acceptance":"Report"}]}},
        "bundle":{"name":"Bundle","installed":true,"key":"2000000000000002",
          "graph":{"kind":"multi","workflows":["inspect"]}}
      }
    }
    """
    try Data(fixture.utf8).write(to: config)
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
    func session() -> Panel {
        Panel(engine: PanelPipe(executable: root.appending(path: "target/debug/agent-routes"),
            environment: ["HOME": home.path, "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1",
                          "XDG_CONFIG_HOME": home.path + "/.config", "XDG_STATE_HOME": home.path + "/.local/state"]))
    }
    let panel = session()
    await panel.call("load")
    try #require(panel.error.isEmpty, "\(panel.error)")
    #expect(Set(panel.accessCommandIDs) == Set(["team", "inspect", "bundle"]))
    #expect(panel.accessCommandTitle("inspect") == "Inspect · $inspect")
    let original = panel.catalog
    for (editor, key) in [(panel.workflows, "bundle"), (panel.workflows, "inspect"),
                          (panel.routes, "team"), (panel.integrations, "local")] {
        editor.load(key, panel)
        var draft = editor.draft
        draft["name"] = .string("Unsaved")
        editor.edit(draft)
        await editor.save(panel, remove: true)
        try #require(panel.error.isEmpty, "\(panel.error)")
        #expect(panel.catalog[editor.group][key] == .null)
        #expect(!panel.accessCommandIDs.contains(key))
    }

    let reopened = session()
    await reopened.call("load")
    reopened.query = "filter"
    for (editor, key) in [(reopened.integrations, "local"), (reopened.routes, "team"),
                          (reopened.workflows, "inspect"), (reopened.workflows, "bundle")] {
        let rows = try await reopened.engine.send("archive", ["group": .string(editor.group)]).list
        let row = try #require(rows.first { $0["key"].str == key })
        #expect(row["value"] == .null)
        #expect(row["deleted_at"].int > 0)
        if editor.group == "targets" {
            editor.key = "pending"
            await editor.restore(row, reopened)
            #expect(editor.dirty && editor.key == "pending")
            #expect(reopened.catalog[editor.group][key] == .null)
            editor.load("", reopened)
        }
        await editor.restore(row, reopened)
        try #require(reopened.error.isEmpty, "\(reopened.error)")
        #expect(editor.original == key && !editor.dirty)
        #expect(editor.draft == original[editor.group][key])
        #expect(reopened.query.isEmpty)
    }
    #expect(reopened.catalog == original)
    for editor in reopened.editors {
        let rows = try await reopened.engine.send("archive", ["group": .string(editor.group)])
        #expect(rows == .array([]))
    }

    // Recorded links must follow ID changes even when the owner is archived.
    for (owner, key, dependency, old, new) in [
        (reopened.workflows, "bundle", reopened.workflows, "inspect", "audit"),
        (reopened.workflows, "audit", reopened.routes, "team", "office"),
        (reopened.routes, "office", reopened.integrations, "local", "remote")
    ] {
        owner.load(key, reopened)
        await owner.save(reopened, remove: true)
        try #require(reopened.error.isEmpty, "\(reopened.error)")
        dependency.load(old, reopened)
        dependency.key = new
        await dependency.save(reopened, remove: false)
        try #require(reopened.error.isEmpty, "\(reopened.error)")
    }
    for (owner, key) in [(reopened.routes, "office"), (reopened.workflows, "audit"), (reopened.workflows, "bundle")] {
        let rows = try await reopened.engine.send("archive", ["group": .string(owner.group)])
        let record = try #require(rows.list.first { $0["key"].str == key })
        await owner.restore(record, reopened)
        try #require(reopened.error.isEmpty, "\(reopened.error)")
    }
    #expect(reopened.catalog["workflows"]["bundle"]["graph"]["workflows"][0].str == "audit")
    #expect(reopened.catalog["workflows"]["audit"]["graph"]["nodes"][0]["routes"][0].str == "office")
    #expect(reopened.catalog["routes"]["office"]["participants"][0]["integration"].str == "remote")
}

@MainActor @Test(arguments: [false, true])
func archivedMigrationIsRestoredForRepair(variants: Bool) async throws {
    let files = FileManager.default
    let home = files.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? files.removeItem(at: home) }
    let config = home.appending(path: ".config/agent-routes/config.json")
    try files.createDirectory(at: config.deletingLastPathComponent(), withIntermediateDirectories: true)
    let choices = variants ? #"[{"kind":"workflow","nodes":[]}]"# : "[]"
    try Data("""
    {"version":2,"name":"Migrated","timeout_minutes":30,"tray":false,"targets":{},"routes":{},
     "workflows":{"lint":{"key":"2000000000000001","installed":true,"variants":\(choices),"graph":{"kind":"workflow",
       "nodes":[{"id":"check","phase":"review","outcome":"Inspect","acceptance":"Report","legacy_native":true}]}}}}
    """.utf8).write(to: config)
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
    let panel = Panel(engine: PanelPipe(executable: root.appending(path: "target/debug/agent-routes"),
                                      environment: ["HOME": home.path, "PATH": "/bin:/usr/bin"]))
    await panel.call("load")
    try #require(panel.error.isEmpty, "\(panel.error)")
    let editor = panel.workflows
    let graph = editor.draft["graph"]
    await editor.save(panel, remove: true)
    let rows = try await panel.engine.send("archive", ["group": .string("workflows")])
    await editor.restore(rows[0], panel)
    try #require(panel.error.isEmpty, "\(panel.error)")
    #expect(editor.draft["graph"] == graph)
    #expect(editor.draft["variants"].list.isEmpty == !variants)
    #expect(editor.draft["installed"] == .bool(false))
}
