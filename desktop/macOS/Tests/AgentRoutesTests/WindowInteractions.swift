#if DEBUG
import AppKit
import SwiftUI
import SlexUi
import Testing
@testable import AgentRoutes

@MainActor private final class RenderedWorkspace {
    var value = ""
}

extension PanelWindowTests {
    @MainActor private func descendants<T: NSView>(_ view: NSView, _: T.Type) -> [T] {
        let nested = view.subviews.flatMap { descendants($0, T.self) }
        guard let match = view as? T else { return nested }
        return [match] + nested
    }

    @MainActor @Test func switchingActivityStepsKeepsOneHighlightAndAStableLead() async throws {
        _ = NSApplication.shared
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency else { return }
        let panel = Panel()
        #if !AGENT_ROUTES_DEMO
        var rows = DemoFixtures.liveRows(frame: 0, russian: true)
        for index in rows.indices {
            rows[index]["workspace"] = .string("/tmp/workspace-step-\(index)")
        }
        panel.rows = rows
        let firstGroup = try #require(Activity.groups(rows, lead: "", status: "", query: "").first)
        let orderedSteps = Doc.orderedSteps(firstGroup)
        let firstPath = try #require(orderedSteps.first?["workspace"].str)
        let lastPath = try #require(orderedSteps.last?["workspace"].str)
        try #require(firstPath != lastPath)
        let firstWorkspace: String? = firstPath
        let lastWorkspace: String? = lastPath
        #else
        let rows = DemoFixtures.liveRows(frame: 0, russian: true)
        let firstWorkspace: String? = nil
        let lastWorkspace: String? = nil
        #endif
        let renderedWorkspace = RenderedWorkspace()
        let host = NSHostingView(rootView: Activity().environment(panel).slexTheme()
            .onPreferenceChange(ActivityWorkspaceKey.self) { value in
                MainActor.assumeIsolated { renderedWorkspace.value = value }
            })
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1020, height: 750),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        defer { window.close() }
        window.alphaValue = 0.01
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.orderBack(nil)
        window.display()
        try await Task.sleep(for: .milliseconds(350))

        func frame(_ view: NSView) -> NSRect { view.convert(view.bounds, to: host) }
        let history = try #require(descendants(host, NSScrollView.self).first {
            $0.bounds.height < 90 && $0.bounds.width > 250
        })
        let strip = frame(history)
        func controls() -> [NSVisualEffectView] {
            descendants(host, NSVisualEffectView.self).filter {
                !$0.isHiddenOrHasHiddenAncestor && $0.identifier?.rawValue == "SlexUi.controlMaterial"
                    && frame($0).minX >= strip.minX
            }
        }
        func highlights() -> [NSVisualEffectView] { controls().filter { strip.intersects(frame($0)) } }
        func leads() -> [NSVisualEffectView] { controls().filter { frame($0).height > 90 } }
        let highlight = try #require(highlights().first)
        let lead = try #require(leads().first)
        let initial = frame(lead)
        let last = frame(highlight).midX
        let first = strip.minX + 32
        if let lastWorkspace {
            #expect(renderedWorkspace.value == lastWorkspace)
        }

        func select(_ x: CGFloat, workspace expected: String? = nil) async throws {
            let point = host.convert(NSPoint(x: x, y: strip.midY), to: nil)
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, eventNumber: 1, clickCount: 1, pressure: type == .leftMouseUp ? 0 : 1)
                window.sendEvent(try #require(event))
            }
            try await Task.sleep(for: .milliseconds(60))
            #expect(highlights() == [highlight])
            #expect(leads() == [lead])
            #expect(frame(lead) == initial)
            if let expected {
                #expect(renderedWorkspace.value == expected)
            }
        }

        // Interrupt the transition, then reorder the list while inspecting an earlier step.
        try await select(first, workspace: firstWorkspace)
        try await select(last, workspace: lastWorkspace)
        try await select(first, workspace: firstWorkspace)
        var other = rows[0]
        other["run_id"] = .string("other-run")
        other["invocation_id"] = .string("other-invocation")
        panel.rows.insert(other, at: 0)
        try await Task.sleep(for: .milliseconds(500))
        #expect(highlights() == [highlight])
        #expect(frame(highlight).minX < first && frame(highlight).maxX > first)
        #expect(leads() == [lead])
        #expect(frame(lead) == initial)
        if let firstWorkspace {
            #expect(renderedWorkspace.value == firstWorkspace)
        }
    }

    @MainActor @Test func selectingActivityStepShowsSelectedWorkspace() throws {
        let template = try #require(DemoFixtures.liveRows(frame: 0, russian: true).first)
        var beta = template
        beta["run_id"] = .string("ws-beta")
        beta["invocation_id"] = .string("ws-inv")
        beta["invocation_index"] = .number(2)
        beta["step"] = .string("step-beta-check")
        beta["workspace"] = .string("/tmp/workspace-beta")
        beta["workers"] = .array([])
        var alpha = beta
        alpha["run_id"] = .string("ws-alpha")
        alpha["invocation_index"] = .number(1)
        alpha["step"] = .string("step-alpha-check")
        alpha["workspace"] = .string("/tmp/workspace-alpha")

        let group = try #require(Activity.groups([beta, alpha], lead: "", status: "", query: "").first)
        let initial = ActivitySelection(group: group, selectedRun: nil)
        #expect(initial.run.runID == "ws-beta")
        #expect(initial.workspace == "/tmp/workspace-beta")

        let alphaSelection = ActivitySelection(group: group, selectedRun: "ws-alpha")
        #expect(alphaSelection.run.runID == "ws-alpha")
        #expect(alphaSelection.workspace == "/tmp/workspace-alpha")

        let betaSelection = ActivitySelection(group: group, selectedRun: "ws-beta")
        #expect(betaSelection.run.runID == "ws-beta")
        #expect(betaSelection.workspace == "/tmp/workspace-beta")

        let fallback = ActivitySelection(group: group, selectedRun: "missing-run")
        #expect(fallback.run.runID == "ws-beta")
        #expect(fallback.workspace == "/tmp/workspace-beta")
    }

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
