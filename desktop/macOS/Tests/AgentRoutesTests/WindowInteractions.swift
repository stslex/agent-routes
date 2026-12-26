#if DEBUG
import AppKit
import SwiftUI
import SlexUi
import Testing
@testable import AgentRoutes

extension PanelWindowTests {
    @MainActor @Test func routeRowsAndWorkflowInspectorRespondToPointerClicks() async throws {
        _ = NSApplication.shared
        let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        try DemoFixtures.seed(home: home)
        let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
        let pipe = PanelPipe(executable: root.appending(path: "target/debug/agent-routes"),
                             environment: ["HOME": home.path, "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1"])
        let panel = Panel(engine: pipe)
        await panel.call("load")
        await panel.call("activity")
        await panel.call("hosts")
        try #require(panel.error.isEmpty)
        #expect(panel.rows.count == 77)
        panel.tab = 1
        let view = Dashboard().environment(panel).environmentObject(Updates()).slexTheme()
        let host = NSHostingView(rootView: view)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 750),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        defer { window.close() }
        window.alphaValue = 0.01
        window.hasShadow = false
        window.orderBack(nil)
        window.display()

        func descendants<T: NSView>(_ view: NSView, _: T.Type) -> [T] {
            if let match = view as? T { return [match] }
            return view.subviews.flatMap { descendants($0, T.self) }
        }
        func click(_ point: NSPoint) async throws {
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                let event = try #require(NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, eventNumber: 1, clickCount: 1, pressure: type == .leftMouseUp ? 0 : 1))
                window.sendEvent(event)
                try await Task.sleep(for: .milliseconds(50))
            }
            try await Task.sleep(for: .milliseconds(150))
        }

        try await Task.sleep(for: .milliseconds(300))
        // Hit the empty trailing space, well outside both lines of the label.
        let sidebar = try #require(descendants(host, NSScrollView.self)
            .filter { !$0.isHiddenOrHasHiddenAncestor && $0.bounds.width > 150 }
            .map { $0.convert($0.bounds, to: nil) }.min { $0.minX < $1.minX })
        let ids = panel.catalog["routes"].fields.keys.sorted()
        let index = try #require(ids.firstIndex(of: "work-neon"))
        let offset = CGFloat(index) * (LibraryList.height + LibraryList.spacing) + LibraryList.height / 2
        try await click(NSPoint(x: sidebar.maxX - 25, y: sidebar.maxY - offset))
        #expect(panel.routes.original == "work-neon")

        panel.tab = 2
        try await Task.sleep(for: .milliseconds(150))
        #expect(descendants(host, NodeMouseView.self).isEmpty)
        panel.workflows.editingWorkflow = true
        try await Task.sleep(for: .milliseconds(200))
        let nodes = descendants(host, NodeMouseView.self)
        try #require(nodes.count == 6)
        let upper = try #require(nodes.max {
            $0.convert($0.bounds, to: nil).midY < $1.convert($1.bounds, to: nil).midY
        })
        let rect = upper.convert(upper.bounds, to: nil)
        try await click(NSPoint(x: rect.midX, y: rect.midY))
        #expect(descendants(host, NSTextField.self).contains { $0.stringValue == "research" })
        #expect(!panel.workflows.dirty)
        try await click(NSPoint(x: rect.midX, y: rect.midY))
        #expect(descendants(host, NSTextField.self).contains { $0.stringValue == "android" })
        window.setContentSize(NSSize(width: 800, height: 540))
        try await Task.sleep(for: .milliseconds(250))
        let cards = descendants(host, NodeMouseView.self)
        #expect(cards.count == 6)
        for card in cards {
            #expect(host.bounds.contains(card.convert(card.bounds, to: host)))
        }
        #expect(descendants(host, NSTextField.self).contains { $0.stringValue == "android" })
        #expect(!panel.workflows.dirty)
    }

    @MainActor @Test func demoSavesStayInDemoAndReopeningPreservesChanges() async throws {
        let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: home) }
        try DemoFixtures.seed(home: home)
        let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
        func session() -> Panel {
            Panel(engine: PanelPipe(executable: root.appending(path: "target/debug/agent-routes"),
                                    environment: ["HOME": home.path, "PATH": "/bin:/usr/bin"]))
        }
        let panel = session()
        await panel.call("load")
        try #require(panel.error.isEmpty)
        let editor = panel.workflows
        editor.load("", panel)
        editor.editingWorkflow = true
        let draft = editor.draft
        await panel.call("load")
        #expect(editor.original.isEmpty && editor.draft == draft && editor.editingWorkflow)
        editor.load("android", panel)
        var updated = editor.draft
        updated["name"] = .string("Acceptance")
        editor.edit(updated)
        await editor.save(panel, remove: false)
        try #require(panel.error.isEmpty)
        #expect(!editor.editingWorkflow && !editor.dirty)
        try DemoFixtures.seed(home: home)
        let reopened = session()
        await reopened.call("load")
        #expect(reopened.workflows.draft["name"].str == "Acceptance")
        #expect(reopened.workflows.draft["graph"]["nodes"].list.count == 6)
    }
}
#endif
