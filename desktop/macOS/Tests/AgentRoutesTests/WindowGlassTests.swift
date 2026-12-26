import AppKit
import SlexUi
import SwiftUI
import Testing
@testable import AgentRoutes

extension PanelWindowTests {
    @MainActor @Test func dashboardGlassStaysActiveAcrossFocusChanges() async throws {
        _ = NSApplication.shared
        let panel = Panel()
        let host = NSHostingView(rootView: GlassDashboard().environment(panel).environmentObject(Updates()).slexTheme())
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 750),
                              styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        let other = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 100, height: 80),
                             styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = host
        defer {
            window.close()
            other.close()
        }
        for item in [window, other] {
            item.isReleasedWhenClosed = false
            item.ignoresMouseEvents = true
            item.hasShadow = false
            item.alphaValue = 0.01
            item.orderBack(nil)
        }

        func effects(in view: NSView) -> [NSVisualEffectView] {
            guard !view.isHiddenOrHasHiddenAncestor else { return [] }
            if let effect = view as? NSVisualEffectView, !effect.visibleRect.isEmpty,
               effect.identifier?.rawValue.hasPrefix("SlexUi.") == true { return [effect] }
            return view.subviews.flatMap { effects(in: $0) }
        }

        var firstBackdrop: NSVisualEffectView?
        // SwiftPM can run without becoming the foreground application. Drive
        // SwiftUI's focus appearance too, without stealing the user's focus.
        for key in [window, other, window] {
            key.makeKey()
            panel.windowActive = key === window
            try await Task.sleep(for: .milliseconds(130))
            window.display()
            if NSApp.isActive { #expect(window.isKeyWindow == panel.windowActive) }
            let visible = effects(in: host)
            if NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency {
                #expect(visible.isEmpty)
                #expect(window.isOpaque)
                continue
            }
            #expect(!window.isOpaque)
            #expect(window.backgroundColor.alphaComponent == 0)
            #expect(window.titlebarAppearsTransparent)
            let backdrop = visible.filter { $0.identifier?.rawValue == "SlexUi.windowMaterial" }
            let controls = visible.filter { $0.identifier?.rawValue == "SlexUi.controlMaterial" }
            #expect(backdrop.count == 1)
            let surface = try #require(backdrop.first)
            #expect(surface.blendingMode == .behindWindow)
            if let firstBackdrop {
                #expect(surface === firstBackdrop)
            } else {
                firstBackdrop = surface
            }
            #expect(!controls.isEmpty)
            #expect(controls.allSatisfy { $0.blendingMode == .withinWindow })
            #expect(visible.allSatisfy { $0.state == .active })
            #expect(visible.allSatisfy { $0.hitTest(NSPoint(x: $0.frame.midX, y: $0.frame.midY)) == nil })
        }
    }
}

private struct GlassDashboard: View {
    @Environment(Panel.self) var panel

    var body: some View {
        Dashboard().environment(\.appearsActive, panel.windowActive)
    }
}
