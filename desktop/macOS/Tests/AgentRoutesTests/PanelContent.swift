import Foundation
import AppKit
import Testing
@testable import AgentRoutes

@MainActor @Test func activityUsesInvocationCountsAndFiltersEntireGroups() {
    let panel = Panel()
    let first = Doc.object(["invocation_id": .string("flow"), "host": .string("Lab"),
                            "state": .string("completed"), "step": .string("review")])
    var earlier = first
    earlier["state"] = .string("failed")
    earlier["step"] = .string("scan")
    let old = Doc.object(["legacy": .bool(true), "invocation_id": .string("archive"),
                          "created": .number(125500), "state": .string("completed")])
    panel.rows = [first, old, earlier]
    panel.hosts = [.object(["host": .string("Lab")])]
    panel.catalog = .object(["routes": .object(["one": .null, "two": .null]),
                             "workflows": .object(["audit": .null]), "targets": .object(["lab": .null])])
    #expect(panel.tabCounts == [2, 2, 1, 1, 0, 1])
    #expect(Activity.groups(panel.rows, lead: "Lab", status: "failed", query: "SCAN") == [[first, earlier]])
    #expect(Activity.groups(panel.rows, lead: "0.x", status: "completed", query: "") == [[old]])
    #expect(old.createdAt == Date(timeIntervalSince1970: 125.5))
    #expect(old.activityHeading(phase: "") == "0.x")
    #expect(first.createdAt == nil)
}

@MainActor @Test func undoingStepCreationKeepsTheInspectorAvailable() {
    let initial: [Doc] = [.object(["id": .string("a")]), .object(["id": .string("b")])]
    let appended = initial + [.object(["id": .string("c")])]
    #expect(Workflow.selectedStep(2, in: appended) == 2)
    #expect(Workflow.selectedStep(2, in: initial) == 0)
    #expect(Workflow.selectedStep(1, in: initial) == 1)
}

@MainActor @Test func menuBarKeepsPanelAvailableAndHidesOnlyAtLaunch() {
    let panel = Panel()
    let lifecycle = PanelLifecycle()
    lifecycle.panel = panel
    panel.catalog = .object(["tray": .bool(true)])
    #expect(!lifecycle.applicationShouldTerminateAfterLastWindowClosed(.shared))
    #expect(lifecycle.shouldHideOnLaunch(requested: true))
    #expect(!lifecycle.shouldHideOnLaunch(requested: true))
    #expect(lifecycle.applicationShouldTerminate(.shared) == .terminateNow)
    panel.routes.busy = true
    #expect(lifecycle.applicationShouldTerminate(.shared) == .terminateCancel)
    #expect(!lifecycle.applicationShouldTerminateAfterLastWindowClosed(.shared))
    panel.routes.busy = false
    panel.catalog["tray"] = .bool(false)
    #expect(lifecycle.applicationShouldTerminateAfterLastWindowClosed(.shared))
}

#if DEBUG
@Test func demoEnablesMenuBarOnlyForStockCatalogs() throws {
    let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: home) }
    let config = home.appending(path: ".config/agent-routes/config.json")
    try DemoFixtures.seed(home: home)
    let current = try String(contentsOf: config, encoding: .utf8)
    #expect(try JSONDecoder().decode(Doc.self, from: Data(current.utf8))["tray"].yes)
    let previous = current.replacingOccurrences(of: #""tray": true"#, with: #""tray": false"#)
    try previous.write(to: config, atomically: true, encoding: .utf8)
    try DemoFixtures.seed(home: home)
    #expect(try String(contentsOf: config, encoding: .utf8) == current)

    let edited = previous.replacingOccurrences(of: "Android", with: "My workflow")
    try edited.write(to: config, atomically: true, encoding: .utf8)
    try DemoFixtures.seed(home: home)
    #expect(try String(contentsOf: config, encoding: .utf8) == edited)
}
#endif
