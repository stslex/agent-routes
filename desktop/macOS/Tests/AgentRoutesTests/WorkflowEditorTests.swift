import Foundation
import SwiftUI
import Testing
@testable import AgentRoutes

@MainActor @Test(arguments: ["", "first"])
func workflowReopensTheInspectorWithAnUnfinishedRename(invalid: String) {
    let panel = Panel()
    panel.revision = .string("original")
    panel.catalog["workflows"]["test"]["graph"]["nodes"] = .array([
        .object(["id": .string("first")]), .object(["id": .string("second")])
    ])
    let editor = panel.workflows
    editor.load("test", panel)
    editor.editingWorkflow = true
    editor.stageID(invalid, for: "second")
    #expect(!editor.commitID())
    editor.refresh(panel)

    let entry = Binding<Doc>(get: { editor.draft }, set: editor.edit)
    let reopened = Workflow(entry: entry, editor: editor)
    #expect(reopened.current == 1)
    #expect(editor.rename?.text == invalid)
    editor.stageID("fixed", for: reopened.node.wrappedValue["id"].str)
    #expect(editor.commitID())
    #expect(editor.draft["graph"]["nodes"][1]["id"].str == "fixed")
    #expect(Workflow(entry: entry, editor: editor).current == -1)
}

@Test func workflowDependencyInspectorBlocksCyclesButKeepsBrokenReferencesRemovable() {
    func node(_ id: String, requires: [String] = []) -> Doc {
        .object(["id": .string(id), "requires": .array(requires.map(Doc.string))])
    }
    let source = node("start", requires: ["missing"])
    let nodes = [source, node("build", requires: ["start"]), node("review", requires: ["build"]), node("other")]
    let links = WorkflowDependencies(step: source, nodes: nodes)
    #expect(links.descendants == ["start", "build", "review"])
    #expect(links.missing == ["missing"])
    #expect(links.choices == ["build", "review", "other", "missing"])
    let cycle = node("start", requires: ["review"])
    let invalid = WorkflowDependencies(step: cycle, nodes: [cycle] + Array(nodes.dropFirst()))
    #expect(invalid.descendants.contains("review"))
    #expect(invalid.choices.contains("review"))
}

@MainActor @Test func workflowSetOnlyOffersResolvedOrdinaryMembersAndKeepsUndo() {
    let editor = EditorSession("workflows")
    let ordinary: Doc = .object(["graph": .object(["kind": .string("workflow")])])
    var unresolved = ordinary
    unresolved["variants"] = .array([ordinary["graph"]])
    let catalog: Doc = .object(["ok": ordinary, "unresolved": unresolved,
                                "other": .object(["graph": .object(["kind": .string("multi")])])])
    editor.load("", Panel(), multi: true)
    editor.draft["graph"]["workflows"] = .array([.string("unresolved"), .string("gone")])
    let before = editor.draft
    let members = Binding<Doc>(get: { editor.draft }, set: editor.edit)["graph"]["workflows"]
    #expect(editor.allowedWorkflows(in: catalog) == ["ok"])
    #expect(editor.unavailableWorkflows(in: catalog) == ["gone", "unresolved"])
    members.includes("gone").wrappedValue = false
    #expect(editor.undo == [before])
    members.includes("unresolved").wrappedValue = false
    members.includes("ok").wrappedValue = true
    #expect(editor.draft["graph"]["kind"] == .string("multi"))
    #expect(editor.draft["graph"]["workflows"] == .array([.string("ok")]))
    #expect(editor.unavailableWorkflows(in: catalog).isEmpty)
}

@MainActor @Test func workflowGraphKeepsTheCenterStableDuringADragAndConnectsCardFaces() {
    let a = CGPoint(x: 80, y: 40)
    let b = CGPoint(x: 280, y: 140)
    let viewport = CGSize(width: 1060, height: 640)
    let start = GraphCanvas.Surface([a, b], viewport: viewport, centered: true)
    let live = GraphCanvas.Surface([a, CGPoint(x: 350, y: 200)], viewport: viewport,
                                  scale: start.scale, centered: true, pinned: start.inset)
    #expect(start.center(a) == live.center(a))
    #expect(start.inset.width > 0 && start.inset.height > 0)
    #expect(start.extent == viewport)
    let compact = CGSize(width: 320, height: 330)
    let edge = CGPoint(x: 428, y: 221)
    let compactGraph = GraphCanvas.Surface([a, b, edge], viewport: compact, centered: true)
    #expect(compactGraph.extent.width <= compact.width + 0.01)
    #expect(compactGraph.center(edge).x + compactGraph.scale * 68 < compact.width)
    let right = GraphCanvas.Link(from: a, to: b, scale: 1)
    #expect(right.start.x == a.x + 68 && right.tip.x < b.x - 68 && right.tip.y == b.y)
    #expect(right.control2.y == right.tip.y)
    let up = GraphCanvas.Link(from: b, to: CGPoint(x: b.x, y: 20), scale: 1)
    #expect(up.start.y == b.y - 28 && up.tip.y > 20 + 28 && up.tip.x == b.x)
    #expect(up.control2.x == up.tip.x)
}

#if DEBUG
@MainActor @Test func workflowSetAndStepPathsReopenThroughEngine() async throws {
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { url, _ in url.deletingLastPathComponent() }
    let files = FileManager.default
    let home = files.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? files.removeItem(at: home) }
    try DemoFixtures.seed(home: home)
    let env = ["HOME": home.path, "XDG_CONFIG_HOME": home.path + "/.config",
               "XDG_STATE_HOME": home.path + "/.local/state", "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1"]
    func session() -> Panel {
        Panel(engine: PanelPipe(executable: root.appending(path: "target/debug/agent-routes"), environment: env))
    }
    let panel = session()
    await panel.call("load")
    try #require(panel.error.isEmpty, "\(panel.error)")
    let editor = panel.workflows
    editor.load("android", panel)
    var entry = editor.draft
    let paths = Doc.array([.string("app/src/file,name.swift"), .string("app/src/file name.swift")])
    var node = entry["graph"]["nodes"][1]
    node["reads"] = paths
    entry.updateStep(at: 1, with: node)
    editor.edit(entry)
    await editor.save(panel, remove: false)
    try #require(panel.error.isEmpty, "\(panel.error)")
    editor.load("", panel, multi: true)
    editor.key = "verification"
    var set = editor.draft
    set["name"] = .string("Verification")
    set["graph"]["workflows"] = .array([.string("review"), .string("android")])
    set["graph"]["groups"]["reviewers"] = .number(2)
    set["graph"]["calls"] = .number(50000)
    set["installed"] = .bool(true)
    editor.edit(set)
    await editor.save(panel, remove: false)
    try #require(panel.error.isEmpty, "\(panel.error)")
    let reopened = session()
    await reopened.call("load")
    try #require(reopened.error.isEmpty, "\(reopened.error)")
    let loaded = reopened.catalog["workflows"]
    #expect(loaded["android"]["graph"]["nodes"][1]["reads"] == paths)
    let graph = loaded["verification"]["graph"]
    #expect(graph["kind"] == .string("multi"))
    #expect(graph["workflows"] == set["graph"]["workflows"])
    #expect(graph["groups"] == set["graph"]["groups"])
    #expect(graph["calls"] == .number(50000))
}
#endif
