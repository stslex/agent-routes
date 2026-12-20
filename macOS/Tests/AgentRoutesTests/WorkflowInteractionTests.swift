import AppKit
import SwiftUI
import XCTest
@testable import AgentRoutes

private final class InteractionFixture: ObservableObject {
    @Published var history = WorkflowHistory()
    @Published var selected = "a"
    @Published var rename = "a"
    @Published var source = ""
    @Published var replacing: String?
    @Published var section = 0
}

@MainActor private struct BoardTestHost: View {
    @ObservedObject var model: InteractionFixture
    let controls: BoardControls
    var body: some View {
        WorkflowBoard(document: $model.history, selected: $model.selected, rename: $model.rename, source: $model.source,
                      replacing: $model.replacing, section: $model.section, opened: 0, controls: controls)
    }
}

final class WorkflowInteractionTests: XCTestCase {
    @MainActor func testNativeCardAndConnectionEvents() async throws {
        // The archive verification suite sets TEST_APP on both Mac architectures.
        // This fixture only needs a hosting window, without launching another app.
        let env = ProcessInfo.processInfo.environment
        guard env["TEST_APP"] != nil || env["TEST_PANEL_UI"] == "1" else {
            throw XCTSkip("Set TEST_APP or TEST_PANEL_UI=1 to exercise native workflow gestures.")
        }
        _ = NSApplication.shared
        let model = InteractionFixture()
        model.history.edit { $0.graph.nodes = [WorkflowStep(id: "a"), WorkflowStep(id: "b")] }
        let controls = BoardControls()
        let host = NSHostingController(rootView: BoardTestHost(model: model, controls: controls))
        host.sizingOptions = []
        let win = NSWindow(contentViewController: host)
        win.isReleasedWhenClosed = false
        win.setContentSize(NSSize(width: 750, height: 640))
        win.orderBack(nil)
        defer { win.close() }
        func surface(_ node: NSView) -> NSView? {
            if node.identifier?.rawValue == "workflow-canvas" { return node }
            for child in node.subviews { if let match = surface(child) { return match } }
            return nil
        }
        try await Task.sleep(for: .milliseconds(350))
        let view = try XCTUnwrap(surface(host.view))
        func send(_ type: NSEvent.EventType, _ dx: CGFloat, _ dy: CGFloat) throws {
            let at = view.convert(CGPoint(x: view.bounds.midX + dx, y: view.bounds.midY + dy), to: nil)
            let event = try XCTUnwrap(NSEvent.mouseEvent(
                with: type, location: at, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                windowNumber: win.windowNumber, context: nil, eventNumber: 1, clickCount: 1, pressure: 1
            ))
            if type == .leftMouseDown {
                let hit = win.contentView?.superview?.hitTest(at)
                XCTAssertTrue(hit === view)
                view.mouseDown(with: event)
            } else if type == .leftMouseUp { view.mouseUp(with: event) }
            else { view.mouseDragged(with: event) }
        }
        func wait() async throws { try await Task.sleep(for: .milliseconds(80)) }

        // Two independent nodes are centered one column apart at 100%.
        try send(.leftMouseDown, 136, 0)
        try send(.leftMouseUp, 136, 0)
        try await wait()
        XCTAssertEqual(model.selected, "b")
        XCTAssertTrue(model.history.value.layout.isEmpty)

        // Connect the lower port of a to the upper port of b.
        try send(.leftMouseDown, -136, 54)
        try await wait()
        XCTAssertEqual(model.source, "a")
        try send(.leftMouseDragged, 0, 100)
        try send(.leftMouseDragged, 136, -54)
        try send(.leftMouseUp, 136, -54)
        try await wait()
        XCTAssertEqual(model.history.value.graph.nodes[1].requires, ["a"])
        XCTAssertTrue(model.source.isEmpty)
        XCTAssertEqual(model.history.past.count, 2)
        model.history.undo()
        try await wait()

        // Pan on empty space, then move one node in two events. One edit must be recorded.
        try send(.leftMouseDown, -300, -200)
        try send(.leftMouseDragged, -260, -165)
        try send(.leftMouseUp, -260, -165)
        try await wait()
        try send(.leftMouseDown, -96, 35)
        try send(.leftMouseDragged, -96, 65)
        try send(.leftMouseDragged, -42, 105)
        try send(.leftMouseUp, -42, 105)
        try await wait()
        XCTAssertEqual(model.selected, "a")
        XCTAssertEqual(model.history.value.layout["a"], [86, 102])
        XCTAssertEqual(model.history.past.count, 2)

        // After Fit, B and C are closer than a port's minimum hit radius.
        // A drop directly on C must beat the selected card B.
        model.history.edit {
            $0.graph.nodes = ["a", "b", "c", "d"].map { WorkflowStep(id: $0) }
            $0.layout = ["a": [0, 0], "b": [1000, 0], "c": [1000, 160], "d": [1000, 32768]]
        }
        model.selected = "b"
        try await wait()
        controls.fit()
        try await wait()
        let scene = try XCTUnwrap(WorkflowGeometry.build(.init(model.history.value, horizontal: false)))
        var camera = WorkflowCamera()
        camera.fit(scene.bounds, in: view.bounds.size)
        func at(_ type: NSEvent.EventType, _ x: CGFloat, _ y: CGFloat) throws {
            try send(type, (x - scene.bounds.midX) * camera.scale, (y - scene.bounds.midY) * camera.scale)
        }
        try at(.leftMouseDown, 108, 108)
        try await wait()
        try at(.leftMouseDragged, 1108, 160)
        try at(.leftMouseUp, 1108, 160)
        try await wait()
        XCTAssertEqual(model.history.value.graph.nodes[1].requires, [])
        XCTAssertEqual(model.history.value.graph.nodes[2].requires, ["a"])

        // Even a small card has a draggable body between its two ports.
        try at(.leftMouseDown, 1108, 70)
        try await wait()
        XCTAssertTrue(model.source.isEmpty)
        try at(.leftMouseDragged, 2108, 70)
        try at(.leftMouseUp, 2108, 70)
        try await wait()
        XCTAssertGreaterThan(try XCTUnwrap(model.history.value.layout["b"]?.first), 1500)
    }
}
