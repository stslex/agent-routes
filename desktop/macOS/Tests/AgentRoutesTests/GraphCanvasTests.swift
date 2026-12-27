import SwiftUI
import Testing
@testable import AgentRoutes

@MainActor @Test func newStepAvoidsBothDefaultAndDraggedCards() {
    var entry = Doc.null
    #expect(GraphCanvas.nextPosition(in: entry) == .array([.number(17), .number(12)]))
    entry["graph"]["nodes"] = .array([.object(["id": .string("first")]), .object(["id": .string("moved")])])
    // The second card overlaps the default third position by one point.
    entry["layout"]["moved"] = .array([.number(202), .number(10)])
    #expect(GraphCanvas.nextPosition(in: entry) == .array([.number(17), .number(98)]))
}

@MainActor @Test func graphFillsViewportAndFitsDistantNodesAboveZoomControls() {
    let viewport = CGSize(width: 450, height: 330)
    let origin = GraphCanvas.origin(0, coords: .null)
    let small = GraphCanvas.Surface([origin], viewport: viewport)
    #expect(small.scale == 1)
    #expect(small.extent == viewport)

    let far = CGPoint(x: 700, y: 460)
    let large = GraphCanvas.Surface([origin, far], viewport: viewport, scale: 1)
    #expect(large.extent.width > viewport.width && large.extent.height > viewport.height)
    #expect(small.center(origin) == large.center(origin))
    let fit = GraphCanvas.Surface([origin, far], viewport: viewport, scale: large.fit)
    #expect(fit.extent.width <= viewport.width + 0.01)
    #expect(fit.extent.height <= viewport.height + 0.01)
    #expect(fit.center(far).y + 28 * fit.scale < viewport.height - GraphCanvas.Surface.controls)
    let typical = GraphCanvas.Surface([origin, CGPoint(x: 428, y: 221)], viewport: viewport)
    #expect(typical.scale == typical.fit && typical.extent.width <= viewport.width + 0.01)
}

@MainActor @Test func zoomedDragUsesDocumentPointsForPreviewAndSingleUndo() throws {
    let editor = EditorSession("workflows")
    editor.draft["graph"]["nodes"] = .array([.object(["id": .string("step")])])
    let initial = editor.draft
    let drag = try #require(GraphCanvas.Drag(editor, index: 0))
    let surface = GraphCanvas.Surface([drag.origin], viewport: CGSize(width: 700, height: 460), scale: 1.5)
    let delta = surface.translation(CGSize(width: 96, height: 48))
    let preview = surface.center(GraphCanvas.position(drag.origin, by: delta))
    #expect(preview.x - surface.center(drag.origin).x == 96)
    #expect(preview.y - surface.center(drag.origin).y == 48)
    #expect(drag.finish(editor, delta: delta))
    #expect(editor.undo == [initial])
    #expect(editor.draft["layout"]["step"] == .array([.number(81), .number(44)]))
}

private func graphStep(_ id: String, requires: [String] = []) -> Doc {
    .object(["id": .string(id), "requires": .array(requires.map(Doc.string)), "phase": .string("investigate")])
}

@MainActor @Test func activityUsesTheSelectedPassAndItsSavedLayout() throws {
    let nodes = [graphStep("scope"), graphStep("code", requires: ["scope"]), graphStep("tests", requires: ["scope"])]
    let diagram = Doc.object(["graph": .object(["nodes":.array(nodes)])])
    func row(_ step: String, _ index: Int, pass: String = "current") -> Doc {
        .object(["run_id":.string(String(index)), "invocation_index":.number(index), "step":.string(step),
                 "phase":.string("investigate"), "workflow":.string("build"), "workflow_call_id":.string(pass),
                 "workflow_graph":diagram])
    }
    let run = row("code", 2)
    var retry = row("code", 3)
    retry["accepted_run"] = run["run_id"]
    let group = [row("renamed", 5), row("tests", 4, pass: "other"), run, retry, row("scope", 1)]
    let saved = try #require(ActivityDiagram(run: run, group: group, catalog: .null))
    #expect(saved.latest["code"] == run)
    #expect(saved.latest["tests"] == nil)
    #expect(saved.latest["renamed"] == nil)
    let newer = row("code", 6)
    #expect(ActivityDiagram(run: newer, group: group + [newer], catalog: .null)?.latest["code"] == newer)
    let edges = GraphCanvas.edges(nodes, centers: GraphCanvas.points(in: saved.entry), scale: 1, selection: 1)
    #expect(edges.map(\.id) == ["0-1", "0-2"])
    #expect(edges.map(\.active) == [true, false])
}

@MainActor @Test func graphManualPlacementSurvivesDependencyChanges() throws {
    let editor = EditorSession("workflows")
    editor.draft["graph"]["nodes"] = .array([
        graphStep("a"), graphStep("b", requires: ["a"]), graphStep("c", requires: ["b"])
    ])
    let initial = editor.draft
    let drag = try #require(GraphCanvas.Drag(editor, index: 2))
    // C occupies the slot that the automatic layout would give B as a second root.
    #expect(drag.finish(editor, delta: CGSize(width: 172, height: -208)))
    let moved = editor.draft
    let points = GraphCanvas.points(in: moved)
    #expect(points[2] == CGPoint(x: 257, y: 40))
    #expect(GraphCanvas.setDependency(0, on: 1, included: false, editor: editor))
    #expect(GraphCanvas.points(in: editor.draft) == points)

    // Older versions saved only C. The missing positions must still avoid it.
    var partial = editor.draft
    partial["layout"] = .object(["c": moved["layout"]["c"]])
    let imported = GraphCanvas.points(in: partial)
    #expect(imported[2] == points[2])
    #expect(abs(imported[1].x - imported[2].x) >= 136 || abs(imported[1].y - imported[2].y) >= 56)
    editor.undoEdit()
    #expect(editor.draft == moved)
    editor.undoEdit()
    #expect(editor.draft == initial)
}

@MainActor @Test func graphVerticalLayersPreserveImportedPositionsAndAvoidCycles() {
    let nodes = [graphStep("end", requires: ["a", "b"]), graphStep("a", requires: ["start"]),
                 graphStep("b", requires: ["start"]), graphStep("start")]
    let points = GraphCanvas.vertical(nodes)
    #expect(points[3].y < points[1].y && points[1].y < points[0].y)
    #expect(points[1].y == points[2].y)
    #expect(points[2].x - points[1].x > 136)
    #expect(points[3].x == points[0].x)
    var entry = Doc.null
    entry["graph"]["nodes"] = .array(nodes)
    entry["layout"]["a"] = .array([.number(-170), .number(-70)])
    let custom = GraphCanvas.points(in: entry)
    #expect(custom[1] == CGPoint(x: -102, y: -42))
    let surface = GraphCanvas.Surface(custom, viewport: CGSize(width: 720, height: 540), centered: true)
    #expect(surface.center(custom[1]).x >= 68 * surface.scale)
    #expect(surface.center(custom[1]).y >= 28 * surface.scale)
    GraphCanvas.savePositions(points, in: &entry)
    #expect(GraphCanvas.points(in: entry) == points)

    let column = GraphCanvas.vertical([graphStep("a"), graphStep("b", requires: ["a"]),
                                       graphStep("c", requires: ["a", "b"])])
    let bypass = GraphCanvas.Link(from: column[0], to: column[2], scale: 1, avoiding: column)
    #expect(abs(bypass.middle.x - column[1].x) > 68)
    let direct = GraphCanvas.Link(from: column[0], to: column[1], scale: 1, avoiding: column)
    #expect(direct.lane == nil)

    let broken = GraphCanvas.vertical([graphStep("x", requires: ["y"]), graphStep("y", requires: ["x", "missing"])])
    #expect(broken.count == 2 && broken[0] != broken[1])
}

@MainActor @Test func workflowSubmissionKeepsAllCardsReachableWithoutChangingTheDraft() {
    let editor = EditorSession("workflows")
    editor.draft["graph"]["nodes"] = .array([graphStep("a"), graphStep("b"), graphStep("c")])
    editor.draft["layout"]["a"] = .array([.number(-163), .number(12)])
    editor.draft["layout"]["b"] = .array([.number(17), .number(-70)])
    let before = editor.draft
    let submitted = editor.submission
    #expect(submitted["layout"]["a"] == .array([.number(0), .number(82)]))
    #expect(submitted["layout"]["b"] == .array([.number(180), .number(0)]))
    #expect(GraphCanvas.points(in: submitted) == GraphCanvas.points(in: before).map {
        CGPoint(x: $0.x + 163, y: $0.y + 70)
    })
    #expect(editor.draft == before)
    editor.draft = submitted
    #expect(editor.submission == submitted)
}

@MainActor @Test func graphAdditionRenameMovementAndRemovalHaveIndividualUndo() throws {
    let editor = EditorSession("workflows")
    editor.draft["graph"]["nodes"] = .array([graphStep("source"), graphStep("review", requires: ["source"])])
    editor.stageID("first", for: "source")
    let before = GraphCanvas.points(in: editor.draft)
    let added = try #require(Workflow.appendStep(to: editor))
    #expect(editor.draft["graph"]["nodes"][0]["id"].str == "first")
    #expect(GraphCanvas.points(in: editor.draft).prefix(2).elementsEqual(before))
    let appended = editor.draft
    let drag = try #require(GraphCanvas.Drag(editor, index: added))
    #expect(drag.finish(editor, delta: CGSize(width: -155, height: -300)))
    let moved = editor.draft
    #expect(moved["layout"]["step-3"][0].int < 0 && moved["layout"]["step-3"][1].int < 0)
    #expect(Workflow.removeStep(added, from: editor))
    #expect(editor.draft["layout"]["step-3"] == .null)
    editor.undoEdit()
    #expect(editor.draft == moved)
    editor.undoEdit()
    #expect(editor.draft == appended)
    editor.redoEdit()
    #expect(editor.draft == moved)
}

@MainActor @Test func graphConnectionsShareCycleChecksAndUndoReviewInputs() {
    let editor = EditorSession("workflows")
    var last = graphStep("third", requires: ["second"])
    last["phase"] = .string("review")
    last["reviews"] = .string("second")
    editor.draft["graph"]["nodes"] = .array([graphStep("first"), graphStep("second"), last])
    #expect(GraphCanvas.setDependency(0, on: 1, included: true, editor: editor))
    let linked = editor.draft
    #expect(!GraphCanvas.setDependency(0, on: 1, included: true, editor: editor))
    #expect(!GraphCanvas.setDependency(1, on: 1, included: true, editor: editor))
    #expect(!GraphCanvas.setDependency(2, on: 0, included: true, editor: editor))
    #expect(editor.undo.count == 1)
    #expect(GraphCanvas.setDependency(1, on: 2, included: false, editor: editor))
    #expect(editor.draft["graph"]["nodes"][2]["reviews"] == .null)
    editor.undoEdit()
    #expect(editor.draft == linked)
    #expect(Workflow.removeStep(1, from: editor))
    #expect(editor.draft["graph"]["nodes"][1]["requires"].list.isEmpty)
    #expect(editor.draft["graph"]["nodes"][1]["reviews"] == .null)
    editor.undoEdit()
    #expect(editor.draft == linked)
}

private struct CanvasHost: View {
    let editor: EditorSession
    let changed: (Int) -> Void
    @State private var selection = -1

    var body: some View {
        GraphCanvas(editor: editor, current: $selection)
            .onChange(of: selection) { changed(selection) }
    }
}

extension PanelWindowTests {
    @MainActor @Test func graphPointerSelectsLinksMovesAndDeletesOnlyTheChosenStep() async throws {
        _ = NSApplication.shared
        let editor = EditorSession("workflows")
        editor.draft["graph"]["nodes"] = .array([graphStep("start"), graphStep("next")])
        var selection = -1
        let host = NSHostingView(rootView: CanvasHost(editor: editor) { selection = $0 }.environment(Panel()))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 520),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        defer { window.close() }
        window.alphaValue = 0.01
        window.hasShadow = false
        window.orderBack(nil)
        window.display()

        func cards(_ view: NSView) -> [NodeMouseView] {
            if let node = view as? NodeMouseView { return [node] }
            return view.subviews.flatMap(cards)
        }
        func center(_ node: NodeMouseView) -> CGPoint {
            node.convert(CGPoint(x: node.bounds.midX, y: node.bounds.midY + NodeMouseView.extra / 2), to: nil)
        }
        func gesture(_ from: CGPoint, to end: CGPoint? = nil) async throws {
            var sequence: [(NSEvent.EventType, CGPoint)] = [(.leftMouseDown, from)]
            if let end { sequence.append((.leftMouseDragged, end)) }
            sequence.append((.leftMouseUp, end ?? from))
            for (type, location) in sequence {
                let event = try #require(NSEvent.mouseEvent(with: type, location: location, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, eventNumber: 1, clickCount: 1, pressure: type == .leftMouseUp ? 0 : 1))
                window.sendEvent(event)
                try await Task.sleep(for: .milliseconds(50))
            }
            try await Task.sleep(for: .milliseconds(150))
        }

        try await Task.sleep(for: .milliseconds(250))
        let nodes = cards(host).sorted { center($0).y > center($1).y }
        try #require(nodes.count == 2)
        let first = nodes[0], next = nodes[1]
        func receiver(in view: NSView) -> CanvasEvents.Receiver? {
            if let receiver = view as? CanvasEvents.Receiver { return receiver }
            for child in view.subviews {
                if let found = receiver(in: child) { return found }
            }
            return nil
        }
        let input = try #require(receiver(in: host))
        let event = ZoomEvent()
        event.source = window
        let width = first.bounds.width
        #expect(input.consume(event))
        try await Task.sleep(for: .milliseconds(100))
        #expect(first.bounds.width < width)
        event.gesture = .magnify
        #expect(input.consume(event))
        try await Task.sleep(for: .milliseconds(100))
        #expect(abs(first.bounds.width - width) < 1)
        try await gesture(center(first))
        #expect(selection == 0)
        try await gesture(center(first))
        #expect(selection == -1)
        #expect(editor.undo.isEmpty)
        try await gesture(first.convert(first.port, to: nil), to: center(next))
        try #require(editor.draft["graph"]["nodes"][1]["requires"].list == [.string("start")])
        #expect(selection == 1)
        let connected = editor.draft
        try await gesture(next.convert(next.port, to: nil), to: center(first))
        #expect(editor.draft == connected)
        let a = center(first), b = center(next)
        try await gesture(CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2))
        #expect(editor.draft["graph"]["nodes"][1]["requires"].list.isEmpty)
        editor.undoEdit()
        try await Task.sleep(for: .milliseconds(150))
        #expect(editor.draft == connected)
        let start = center(next)
        try await gesture(start, to: CGPoint(x: start.x - 112, y: start.y + 35))
        #expect(editor.draft["layout"]["next"][0].int < 0)
        #expect(abs(center(next).x - start.x + 112) < 1)
        let moved = editor.draft
        let rect = next.convert(next.bounds, to: nil)
        let trash = CGPoint(x: rect.maxX - 5, y: rect.maxY - 5)
        try await gesture(trash)
        #expect(editor.draft["graph"]["nodes"].list.count == 1)
        #expect(selection == -1)
        func key(_ text: String, _ code: UInt16, _ flags: NSEvent.ModifierFlags = []) async throws {
            let event = try #require(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: flags,
                timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, characters: text, charactersIgnoringModifiers: text, isARepeat: false, keyCode: code))
            NSApp.sendEvent(event)
            try await Task.sleep(for: .milliseconds(150))
        }
        try await key("z", 6, .command)
        #expect(editor.draft == moved)
        try await key("Z", 6, [.command, .shift])
        #expect(editor.draft["graph"]["nodes"].list.count == 1)
        try await key("z", 6, .command)
        let restored = try #require(cards(host).min { center($0).y < center($1).y })
        try await gesture(center(restored))
        try await key("\u{7f}", 51)
        #expect(editor.draft["graph"]["nodes"].list.count == 1)
        #expect(selection == -1)
    }
}

private final class ZoomEvent: NSEvent {
    var source: NSWindow?
    var gesture: NSEvent.EventType = .scrollWheel
    override var window: NSWindow? { source }
    override var type: NSEvent.EventType { gesture }
    override var locationInWindow: CGPoint { CGPoint(x: 120, y: 120) }
    override var hasPreciseScrollingDeltas: Bool { false }
    override var scrollingDeltaY: CGFloat { -1 }
    override var magnification: CGFloat { exp(0.10) - 1 }
}

#if DEBUG
@MainActor @Test func graphLegacyDemoStaysVerticalOnFirstDragRenameAndUndo() throws {
    let editor = EditorSession("workflows")
    editor.draft["key"] = .string("a000000000000002")
    editor.draft["graph"]["nodes"] = .array([graphStep("audit"), graphStep("report", requires: ["audit"])])
    editor.draft["layout"] = .object(["audit": .array([.number(12), .number(48)]),
                                     "report": .array([.number(214), .number(48)])])
    let original = editor.draft
    let points = GraphCanvas.points(in: original)
    #expect(points[0].x == points[1].x && points[0].y < points[1].y)
    let drag = try #require(GraphCanvas.Drag(editor, index: 0))
    let delta = CGSize(width: -65, height: -30)
    #expect(drag.finish(editor, delta: delta))
    #expect(GraphCanvas.points(in: editor.draft) == [GraphCanvas.position(points[0], by: delta), points[1]])
    editor.undoEdit()
    #expect(editor.draft == original)
    editor.stageID("new-id", for: "audit")
    #expect(editor.commitID())
    #expect(GraphCanvas.points(in: editor.draft) == points)
    editor.undoEdit()
    #expect(editor.draft == original)
}
#endif
