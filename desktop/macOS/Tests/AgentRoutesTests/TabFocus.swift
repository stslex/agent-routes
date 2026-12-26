import AppKit
import SwiftUI
import Testing
@testable import AgentRoutes

extension PanelWindowTests {
    @MainActor @Test func tabChangesEndHiddenEditingAndKeepArrowNavigation() async throws {
        _ = NSApplication.shared
        let panel = Panel()
        panel.tab = 2
        panel.revision = .string("test")
        panel.workflows.editingWorkflow = true
        panel.workflows.load("", panel)
        panel.workflows.key = "workflow-fixture"
        let view = Dashboard().environment(panel).environmentObject(Updates())
        let host = NSHostingView(rootView: view)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 750),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        defer { window.close() }
        window.display()
        try await Task.sleep(for: .milliseconds(150))
        func fields(_ view: NSView) -> [NSTextField] {
            if let field = view as? NSTextField { return [field] }
            return view.subviews.flatMap { fields($0) }
        }

        // reveal(_:) can select Routes before the panel becomes key.
        let field = try #require(fields(host).first { $0.stringValue == "workflow-fixture" })
        try #require(window.makeFirstResponder(field))
        try await Task.sleep(for: .milliseconds(100))
        try #require(field.currentEditor() != nil && !window.isKeyWindow)
        panel.tab = 1
        try await Task.sleep(for: .milliseconds(150))
        #expect(field.currentEditor() == nil)

        // Enter the tab bar once, then navigate right, right, left.
        panel.tab = 0
        try await Task.sleep(for: .milliseconds(150))
        let search = try #require(fields(host).first { $0.placeholderString == panel.t("Search", "Поиск") })
        window.selectKeyView(following: search)
        try await Task.sleep(for: .milliseconds(100))
        let steps: [(String, UInt16, Int)] = [("\u{f703}", 124, 1), ("\u{f703}", 124, 2), ("\u{f702}", 123, 1)]
        for (key, code, target) in steps {
            let press = try #require(NSEvent.keyEvent(with: .keyDown, location: .zero,
                modifierFlags: [.function, .numericPad], timestamp: ProcessInfo.processInfo.systemUptime,
                windowNumber: window.windowNumber, context: nil, characters: key,
                charactersIgnoringModifiers: key, isARepeat: false, keyCode: code))
            window.sendEvent(press)
            try await Task.sleep(for: .milliseconds(100))
            #expect(panel.tab == target)
        }
    }
}
