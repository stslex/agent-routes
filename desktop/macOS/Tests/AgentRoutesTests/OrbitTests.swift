#if DEBUG
import AppKit
import SlexUi
import SwiftUI
import Testing
@testable import AgentRoutes

@Test func workflowHistoryDistinguishesReturnsAndPasses() throws {
    let rows = DemoFixtures.liveRows(frame: 0, russian: true)
    let matches = Activity.groups(rows, lead: "", status: "", query: "фокусу")
    let steps = Doc.orderedSteps(try #require(matches.first))
    #expect(steps.map { $0["workflow"].str } == ["android", "review", "android", "review"])
    #expect(steps.indices.map { Doc.isReturn(steps, at: $0) } == [false, false, true, false])
    #expect(steps[3]["workflow_pass"].int == 2)
    #expect(steps[0].invocationID == steps[3].invocationID)
    let states = Set((0..<5).flatMap { frame in
        DemoFixtures.liveRows(frame: frame, russian: true)[0]["workers"].list.map { $0["state"].str }
    })
    #expect(states == Set(["queued","running","failed","completed"]))
    #expect(Set(states.map { AgentState($0).symbol }).count == states.count)
}

@Test func stopRequiresBothLiveRunAndCancellableWorker() {
    var run = Doc.object(["state": .string("running")])
    let queued = Doc.object(["state": .string("queued")])
    #expect(run.canStop(worker: queued))
    #expect(run.canStop(worker: run))
    let lead = Doc.object(["state": .string("running"), "lead": .bool(true)])
    #expect(run.canStop(worker: lead))
    for state in ["completed", "accepted", "failed", "interrupted", "cancelled", "cancelling", "skipped"] {
        let terminal = Doc.object(["state": .string(state)])
        #expect(!run.canStop(worker: terminal))
        #expect(!terminal.canStop(worker: queued))
        #expect(!terminal.canStop(worker: lead))
    }
    for key in ["simulation", "legacy", "finished"] {
        run[key] = .bool(true)
        #expect(!run.canStop(worker: queued))
        run[key] = .null
    }
    run["decision"] = .string("accepted")
    #expect(!run.canStop(worker: queued))
}

extension PanelWindowTests {
    @MainActor @Test func systemThemeClearsTheWindowOverrideWithoutActivation() async throws {
        _ = NSApplication.shared
        let saved = UserDefaults.standard.object(forKey: "theme")
        defer { UserDefaults.standard.set(saved, forKey: "theme") }
        let panel = Panel()
        let root = Dashboard().environment(panel).environmentObject(Updates()).slexTheme()
        let host = NSHostingView(rootView: root)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1060, height: 750),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        defer { window.close() }
        window.display()
        let normal = NSApp.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua])
        for (setting, expected) in [("dark", NSAppearance.Name.darkAqua), ("light", .aqua), ("system", normal)] {
            panel.theme = setting
            try await Task.sleep(for: .milliseconds(130))
            #expect(window.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == expected)
            #expect(host.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == expected)
        }
        #expect(window.appearance == nil)
    }

    @MainActor @Test func sectionEntryAfterIdleAndDuringRedirection() async throws {
        _ = NSApplication.shared
        let panel = Panel()
        panel.tab = 0
        panel.rows = DemoFixtures.liveRows(frame: 0, russian: true)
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
        func moving(_ view: NSView) -> Bool {
            if view.layer?.animation(forKey: "sectionEntry") != nil { return true }
            return view.subviews.contains { moving($0) }
        }
        try await Task.sleep(for: .seconds(5))
        #expect(!moving(host))
        for next in [5, 1, 0] {
            panel.tab = next
            try await Task.sleep(for: .milliseconds(90))
            if !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
                #expect(moving(host))
            }
        }
        try await Task.sleep(for: .milliseconds(400))
        #expect(!moving(host))
    }
}
#endif
