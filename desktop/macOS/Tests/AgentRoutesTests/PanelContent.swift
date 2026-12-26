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
    #expect(panel.tabCounts == [2, 2, 1, 1, 1])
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
    panel.catalog["tray"] = .bool(false)
    #expect(lifecycle.applicationShouldTerminateAfterLastWindowClosed(.shared))
}
