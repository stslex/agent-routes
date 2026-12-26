import Foundation
import Testing
@testable import AgentRoutes

@Test func repeatedAssignments() throws {
    let rows = Doc.array((0..<100).map { i in
        .object(["id":.id(),"integration":.string("test"),"model":i % 2 == 0 ? .string("test") : .null])
    })
    for var list in [Doc.object(["participants":rows]),Doc.object(["graph":.object(["nodes":.array([.object(["participants":rows])])])])] {
        let route = list["participants"] != .null
        var members = route ? list["participants"] : list["graph"]["nodes"][0]["participants"]
        members[49]["effort"] = .string("high")
        members.duplicate(49)
        #expect(members[50]["id"] != members[49]["id"])
        members.list.remove(at:50)
        members.list.reverse()
        if route { list["participants"] = members } else { list["graph"]["nodes"][0]["participants"] = members }
        let decoded = try JSONDecoder().decode(Doc.self, from: JSONEncoder().encode(list))
        #expect(decoded == list)
        #expect(members[50]["id"] == rows[49]["id"])
        #expect(Set(members.list.map { $0["id"].str }).count == 100)
        #expect(members[49] == rows[50])
    }
}
@Test func unsupportedArchive() {
    #expect(Release.arch == "macos26-arm64")
    #expect(Release.components("1.0.0") == [1,0,0])
}

@Test func stepReferencesFollowEdits() {
    let source = Doc.object(["id":.string("a"), "phase":.string("implement")])
    let review = Doc.object(["id":.string("b"), "phase":.string("review"),
                             "requires":.array([.string("a")]), "reviews":.string("a")])
    let point = Doc.array([.number(5), .number(7)])
    var entry = Doc.object(["layout":.object(["a":point]),
                            "graph":.object(["nodes":.array([source, review])])])
    var renamed = source
    renamed["id"] = .string("updated")
    entry.updateStep(at: 0, with: renamed)
    #expect(entry["graph"]["nodes"][1]["requires"] == .array([.string("updated")]))
    #expect(entry["graph"]["nodes"][1]["reviews"] == .string("updated"))
    #expect(entry["layout"] == .object(["updated":point]))
    var unlink = entry
    var changed = entry["graph"]["nodes"][1]
    changed["requires"] = .array([])
    unlink.updateStep(at: 1, with: changed)
    #expect(unlink["graph"]["nodes"][1]["reviews"] == .null)
    var collision = renamed
    collision["id"] = review["id"]
    let before = entry
    entry.updateStep(at: 0, with: collision)
    #expect(entry == before)
    entry.updateStep(at: 0, with: nil)
    #expect(entry["graph"]["nodes"][0]["requires"] == .array([]))
    #expect(entry["graph"]["nodes"][0]["reviews"] == .null)
    #expect(entry["layout"] == .object([:]))
}

@MainActor @Test func stepIDCommitsOnceAfterTransientCollisions() {
    let editor = EditorSession("workflows")
    let point = Doc.array([.number(5), .number(7)])
    let source = Doc.object(["id":.string("step-2"), "phase":.string("implement")])
    let review = Doc.object(["id":.string("step-1"), "phase":.string("review"),
                             "requires":.array([.string("step-2")]), "reviews":.string("step-2")])
    editor.draft = .object(["layout":.object(["step-2":point]),
                            "graph":.object(["nodes":.array([source, review])])])
    editor.saved = editor.draft
    for text in ["", "step-1", "1-step", String(repeating: "a", count: 41)] {
        editor.stageID(text, for: "step-2")
        #expect(editor.dirty && !editor.commitID())
        #expect(editor.undo.isEmpty && editor.draft == editor.saved)
        var invalid = source
        invalid["id"] = .string(text)
        editor.draft.updateStep(at: 0, with: invalid)
        #expect(editor.draft == editor.saved)
    }
    editor.stageID("step-10", for: "step-2")
    #expect(editor.commitID())
    #expect(editor.undo == [editor.saved])
    #expect(editor.draft["graph"]["nodes"][1]["requires"] == .array([.string("step-10")]))
    #expect(editor.draft["graph"]["nodes"][1]["reviews"] == .string("step-10"))
    #expect(editor.draft["layout"] == .object(["step-10":point]))
}

@MainActor @Test func dragCommitsTheIDBeforeCapturingLayout() throws {
    let editor = EditorSession("workflows")
    let steps: [Doc] = ["first", "second"].map { .object(["id": .string($0)]) }
    editor.draft["graph"]["nodes"] = .array(steps)
    let point = Doc.array([.number(12), .number(7)])
    editor.draft["layout"]["first"] = point
    let original = editor.draft
    for invalid in ["", "second"] {
        editor.stageID(invalid, for: "first")
        #expect(GraphCanvas.Drag(editor, index: 0) == nil)
        #expect(GraphCanvas.Drag(editor, index: 1) == nil)
        #expect(editor.undo.isEmpty && editor.draft == original)
    }

    editor.stageID("renamed", for: "first")
    let drag = try #require(GraphCanvas.Drag(editor, index: 0))
    let renamed = editor.draft
    #expect(renamed["layout"] == .object(["renamed": point]))
    #expect(editor.undo == [original])
    #expect(drag.finish(editor, delta: CGSize(width: 8, height: 3)))
    #expect(editor.undo == [original, renamed])
    #expect(editor.draft["layout"] == .object([
        "renamed": .array([.number(20), .number(10)]),
        "second": .array([.number(17), .number(98)])
    ]))
    editor.draft = original
    #expect(!drag.finish(editor, delta: CGSize(width: 4, height: 4)))
    #expect(editor.draft == original)
}

@MainActor @Test func multiWorkflowExcludesSavedAndEditedIDs() {
    let editor = EditorSession("workflows")
    editor.original = "existing"
    editor.key = "edited"
    let single = Doc.object(["graph": .object(["kind": .string("workflow")])])
    let workflows = Doc.object(["existing": single, "edited": single, "other": single,
                                "multi": .object(["graph": .object(["kind": .string("multi")])])])
    #expect(editor.allowedWorkflows(in: workflows) == ["other"])
    editor.draft["graph"]["workflows"] = .array(["multi","edited","other","deleted"].map(Doc.string))
    #expect(editor.unavailableWorkflows(in: workflows) == ["deleted", "edited", "multi"])
    editor.draft["graph"]["workflows"] = .array([.string("other")])
    #expect(editor.unavailableWorkflows(in: workflows).isEmpty)
    editor.key = "fresh"
    #expect(editor.allowedWorkflows(in: workflows) == ["edited", "other"])
}

@Test func updateAcceptsParentAliasesButRejectsLinkedBundleComponents() throws {
    let fm = FileManager.default
    let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let app = root.appendingPathComponent("real/Test.app")
    let bin = app.appendingPathComponent("Contents/MacOS")
    try fm.createDirectory(at: bin, withIntermediateDirectories: true)
    defer { try? fm.removeItem(at: root) }
    let target = bin.appendingPathComponent("example")
    try Data().write(to: target)
    try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: target.path)
    let alias = root.appendingPathComponent("alias")
    try fm.createSymbolicLink(at: alias, withDestinationURL: app.deletingLastPathComponent())
    let path = "Contents/MacOS/example"
    let valid = try Release.executable(in: alias.appendingPathComponent("Test.app"), path: path)
    #expect(valid.resolvingSymlinksInPath() == target.resolvingSymlinksInPath())
    let linked = root.appendingPathComponent("Link.app")
    try fm.createSymbolicLink(at: linked, withDestinationURL: app)
    #expect(throws: (any Error).self) { try Release.executable(in: linked, path: path) }
    try fm.createSymbolicLink(at: app.appendingPathComponent("Other"), withDestinationURL: bin)
    #expect(throws: (any Error).self) { try Release.executable(in: app, path: "Other/example") }
    try fm.createSymbolicLink(at: bin.appendingPathComponent("link"), withDestinationURL: target)
    #expect(throws: (any Error).self) { try Release.executable(in: app, path: "Contents/MacOS/link") }
}

@Test func panelRecoversAfterLostReply() async throws {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: dir) }
    let script = dir.appendingPathComponent("engine")
    try """
    #!/bin/sh
    read -r line || exit 1
    echo "$line" >> "$0.log"
    if [ ! -f "$0.once" ]; then
        : > "$0.once"
        exit 1
    fi
    echo '{"version":2,"id":2,"value":"loaded"}'
    """.write(to: script, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
    let pipe = PanelPipe(executable: script)
    var disconnected = false
    do { _ = try await pipe.send("save", [:]) }
    catch is EngineDisconnected { disconnected = true }
    #expect(disconnected)
    let result = try await pipe.send("load", [:])
    #expect(result == .string("loaded"))
    let log = try String(contentsOf: script.appendingPathExtension("log"), encoding: .utf8)
    #expect(log.components(separatedBy: "save").count == 2)
    try "#!/bin/sh\nread -r line\nread -r again\n".write(to: script, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
    let stalled = PanelPipe(executable: script, timeout: 500_000_000)
    var timedOut = false
    do { _ = try await stalled.send("load", [:]) }
    catch let error as EngineDisconnected { timedOut = error.localizedDescription.contains("stopped responding") }
    #expect(timedOut)
}
