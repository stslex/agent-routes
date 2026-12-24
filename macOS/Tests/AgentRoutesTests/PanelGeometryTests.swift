import AppKit
import SwiftUI
import XCTest
@testable import AgentRoutes

final class PanelGeometryTests: XCTestCase {
    func testSixRowsFitTheSpaceBelowTheButtonOnASmallSecondaryScreen() {
        let visible = NSRect(x: -640, y: -400, width: 640, height: 480)
        let button = NSRect(x: -45, y: 80, width: 24, height: 24)
        let small = IndicatorLayout.contentSize(in: visible, below: button, rowCount: 6, hasUpdate: true)
        let tall = IndicatorLayout.contentSize(in: NSRect(x: 0, y: 0, width: 1440, height: 1000),
                                               below: NSRect(x: 1200, y: 1000, width: 24, height: 24),
                                               rowCount: 6, hasUpdate: true)
        XCTAssertEqual(small.width, 350)
        XCTAssertLessThan(small.height, 480)
        XCTAssertLessThan(small.height, tall.height)
    }

    func testButtonBelowVisibleTopAndNarrowScreenBoundBothAxes() {
        let visible = NSRect(x: 400, y: 100, width: 300, height: 800)
        let button = NSRect(x: 680, y: 315, width: 20, height: 20)
        let size = IndicatorLayout.contentSize(in: visible, below: button, rowCount: 12, hasUpdate: true)
        XCTAssertGreaterThan(size.width, 0)
        XCTAssertLessThanOrEqual(size.width + 26, visible.width)
        XCTAssertGreaterThan(size.height, 0)
        XCTAssertLessThan(size.height, button.minY - visible.minY)
    }

    @MainActor
    func testDashboardKeepsUserSizeWhenDetailMinimumChanges() async throws {
        _ = NSApplication.shared
        guard !NSScreen.screens.isEmpty else { throw XCTSkip("Requires WindowServer for AppKit layout.") }
        let navigation = Navigation()
        let window = PanelGeometry.dashboardWindow(Detail(navigation: navigation))
        defer { window.close() }
        let host = try XCTUnwrap(window.contentViewController as? NSHostingController<Detail>)
        XCTAssertTrue(host.sizingOptions.isEmpty)
        let minimum = window.contentMinSize
        XCTAssertEqual(minimum, NSSize(width: 890, height: 540))
        window.setContentSize(NSSize(width: 960, height: 575))
        let userFrame = window.frame
        XCTAssertEqual(window.contentRect(forFrameRect: userFrame).height, 575, accuracy: 1)

        for page in [Page.activity, .preferences, .activity] {
            navigation.page = page
            await Task.yield()
            host.view.layoutSubtreeIfNeeded()
            XCTAssertEqual(window.contentMinSize, minimum)
            XCTAssertEqual(window.frame, userFrame)
        }
    }

    @MainActor
    func testExplicitPopoverSizeCanGrowAndShrinkWithoutReplacingItsHost() async throws {
        _ = NSApplication.shared
        guard !NSScreen.screens.isEmpty else { throw XCTSkip("Requires WindowServer for AppKit layout.") }
        let popover = PanelGeometry.indicatorPopover(store: Store(), updates: Updates())
        let host = try XCTUnwrap(popover.contentViewController as? NSHostingController<Indicator>)
        XCTAssertTrue(host.sizingOptions.isEmpty)
        let visible = NSRect(x: 0, y: 0, width: 800, height: 450)
        let button = NSRect(x: 740, y: 450, width: 24, height: 24)
        func size(rows: Int, update: Bool = false) -> NSSize {
            PanelGeometry.sizeIndicator(popover, in: visible, below: button, rowCount: rows, hasUpdate: update)
            XCTAssertTrue(popover.contentViewController === host)
            return popover.contentSize
        }
        let empty = size(rows: 0)
        let one = size(rows: 1)
        let six = size(rows: 6)
        XCTAssertEqual(empty.width, 350)
        XCTAssertGreaterThan(one.height, empty.height)
        XCTAssertGreaterThan(six.height, one.height)
        XCTAssertLessThan(six.height, visible.height)
        XCTAssertEqual(size(rows: 18, update: true), six)
        XCTAssertGreaterThan(size(rows: 1, update: true).height, one.height)
        XCTAssertEqual(size(rows: 0), empty)
    }

    @MainActor
    private final class Navigation: ObservableObject {
        @Published var page: Page = .preferences
    }

    private struct Detail: View {
        @ObservedObject var navigation: Navigation
        var body: some View {
            Text(navigation.page.rawValue)
                .frame(minHeight: navigation.page == .activity ? 592 : 540)
        }
    }
}

extension PanelGeometryTests {
    @MainActor
    func testDashboardSettingsAndSidebar() async throws {
        let env = ProcessInfo.processInfo.environment
        guard let app = env["TEST_APP"] else {
            throw XCTSkip("Set TEST_APP to test the dashboard against the packaged engine.")
        }
        if let root = env["TEST_DASHBOARD_HOME"] {
            let home = URL(fileURLWithPath: root)
            try await exerciseDashboard(app: app, home: home)
            try Data().write(to: home.appendingPathComponent("completed"))
            return
        }

        // Isolate the window, AppKit event loop and defaults from the rest of the
        // suite. A stalled UI must fail this test without blocking the CI runner.
        let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: home) }
        let test = Process()
        test.executableURL = URL(fileURLWithPath: "/usr/bin/xcrun")
        test.arguments = ["xctest", "-XCTest", "\(String(reflecting: Self.self))/\(#function.dropLast(2))",
                          Bundle(for: Self.self).bundlePath]
        test.environment = ["HOME": home.path, "CFFIXED_USER_HOME": home.path, "PATH": "/usr/bin:/bin",
                            "TEST_APP": app, "TEST_DASHBOARD_HOME": home.path]
        let exited = XCTestExpectation(description: "Dashboard XCTest exited")
        test.terminationHandler = { _ in exited.fulfill() }
        try test.run()
        defer { if test.isRunning { test.terminate() } }
        guard await XCTWaiter.fulfillment(of: [exited], timeout: 60) == .completed else {
            await reportStalledDashboard(test, in: home)
            return XCTFail("Dashboard XCTest timed out after 60 seconds.")
        }
        XCTAssertEqual(test.terminationStatus, 0)
        // An unmatched XCTest selector can also exit successfully.
        XCTAssertTrue(FileManager.default.fileExists(atPath: home.appendingPathComponent("completed").path))
    }

    // A blocked AppKit main thread cannot report its own stack. Limit diagnostics
    // to the failing child and the first part of its call graph.
    private func reportStalledDashboard(_ test: Process, in home: URL) async {
        guard test.isRunning else { return }
        let report = home.appendingPathComponent("dashboard.sample")
        let sample = Process()
        sample.executableURL = URL(fileURLWithPath: "/usr/bin/sample")
        sample.arguments = [String(test.processIdentifier), "1", "10", "-file", report.path]
        let done = XCTestExpectation(description: "Sample collected")
        sample.terminationHandler = { _ in done.fulfill() }
        do { try sample.run() } catch { return }
        defer { if sample.isRunning { sample.terminate() } }
        guard await XCTWaiter.fulfillment(of: [done], timeout: 5) == .completed,
              let text = try? String(contentsOf: report, encoding: .utf8),
              let graph = text.range(of: "Call graph:") else { return }
        FileHandle.standardError.write(Data(text[graph.lowerBound...].prefix(16000).utf8))
    }

    @MainActor
    private func exerciseDashboard(app: String, home: URL) async throws {
        func step(_ label: String) {
            FileHandle.standardError.write(Data("Dashboard test: \(label)\n".utf8))
        }
        step("create window")
        _ = NSApplication.shared
        let helper = URL(fileURLWithPath: app).appendingPathComponent("Contents/Resources/engine/agent-routes")
        let engine = Engine(executable: helper, environment: [
            "HOME": home.path, "PATH": "/usr/bin:/bin", "XDG_STATE_HOME": home.path, "XDG_CONFIG_HOME": home.path
        ])
        let store = Store(engine: engine), updates = Updates()
        store.page = .preferences
        let window = PanelGeometry.dashboardWindow(Dashboard(store: store, updates: updates))
        window.setContentSize(NSSize(width: 930, height: 575))
        // The shortcut goes straight to the window. Layout needs no keyboard focus.
        window.orderBack(nil)
        defer { window.close() }
        try await Task.sleep(for: .milliseconds(350))
        let original = window.frame
        let layout = window.contentLayoutRect
        func descendants<T: NSView>(_ type: T.Type, in view: NSView) -> [T] {
            view.subviews.compactMap { $0 as? T } + view.subviews.flatMap { descendants(type, in: $0) }
        }
        let content = try XCTUnwrap(window.contentView)
        func sidebar() throws -> NSTableView {
            try XCTUnwrap(descendants(NSTableView.self, in: content)
                .filter { $0.selectedRow >= 0 }
                .min { $0.convert($0.bounds, to: nil).minX < $1.convert($1.bounds, to: nil).minX })
        }
        let initialSidebar = try sidebar()
        let settingsRow = initialSidebar.selectedRow
        let settingsFrame = initialSidebar.convert(initialSidebar.rect(ofRow: settingsRow), to: nil)

        XCTAssertFalse(store.hasCatalog)
        XCTAssertEqual(window.toolbar?.isVisible, true)
        step("load settings")
        await store.load()
        XCTAssertTrue(store.hasCatalog)
        step("display settings")
        try await Task.sleep(for: .milliseconds(350))
        XCTAssertEqual(window.contentLayoutRect, layout)

        // Locate the bound control by its response to a catalog change, without
        // relying on its title, position, or the user's login item status.
        step("toggle Allow all")
        let switches = descendants(NSSwitch.self, in: content)
        let initiallyOff = switches.filter { $0.state == .off }
        store.catalog.allowAll = true
        try await Task.sleep(for: .milliseconds(200))
        let changed = initiallyOff.filter { $0.state == .on }
        let toggle = try XCTUnwrap(changed.count == 1 ? changed.first : nil)
        store.catalog.allowAll = false
        try await Task.sleep(for: .milliseconds(200))
        XCTAssertEqual(toggle.state, .off)
        // Exercise the real control binding without mouse tracking on a CI desktop.
        XCTAssertTrue(toggle.isEnabled)
        let action = try XCTUnwrap(toggle.action)
        toggle.state = .on
        XCTAssertTrue(toggle.sendAction(action, to: toggle.target))
        try await Task.sleep(for: .milliseconds(150))
        XCTAssertEqual(toggle.state, .on)
        XCTAssertFalse(store.catalog.allowAll)
        step("save settings")
        let save = try XCTUnwrap(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: 0, windowNumber: window.windowNumber, context: nil, characters: "s",
            charactersIgnoringModifiers: "s", isARepeat: false, keyCode: 1))
        XCTAssertTrue(window.performKeyEquivalent(with: save))
        for _ in 0..<100 {
            if store.notice != nil || store.issue != nil { break }
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertNil(store.issue)
        XCTAssertTrue(store.catalog.allowAll)
        step("reload settings")
        await store.load()
        XCTAssertTrue(store.loaded)
        XCTAssertNil(store.issue)
        XCTAssertTrue(store.catalog.allowAll)
        store.notice = nil
        try await Task.sleep(for: .milliseconds(350))
        XCTAssertEqual(window.contentLayoutRect, layout)

        for page in [Page.activity, .routes, .targets, .preferences, .projects, .hosts, .preferences, .activity] {
            step(page.rawValue)
            store.page = page
            try await Task.sleep(for: .milliseconds(350))
            step("measure \(page.rawValue)")
            XCTAssertEqual(window.frame, original)
            XCTAssertEqual(window.frame.height, 575, accuracy: 1)
            XCTAssertEqual(window.title, ui(page.rawValue))
            // Removing the unified toolbar shifts every sidebar row without resizing the window.
            XCTAssertEqual(window.toolbar?.isVisible, true, page.rawValue)
            XCTAssertEqual(window.contentLayoutRect, layout, page.rawValue)
            let list = try sidebar()
            XCTAssertEqual(list.convert(list.rect(ofRow: settingsRow), to: nil), settingsFrame, page.rawValue)
            if page == .preferences { XCTAssertEqual(list.selectedRow, settingsRow) }
        }
        step("present setup assistant")
        let suite = "SetupPresentation-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertNil(window.attachedSheet)
        store.showSetupAssistant(automatically: true, defaults: defaults)
        for _ in 0..<100 {
            if window.attachedSheet?.isVisible == true { break }
            try await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertEqual(window.attachedSheet?.isVisible, true)
        store.showsSetupAssistant = false
        for _ in 0..<100 {
            if window.attachedSheet == nil { break }
            try await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertNil(window.attachedSheet)
        store.showSetupAssistant(automatically: true, defaults: defaults)
        XCTAssertFalse(store.showsSetupAssistant)
        XCTAssertEqual(window.frame, original)
        step("close window")
    }

    @MainActor
    func testRealStatusButton() async throws {
        guard ProcessInfo.processInfo.environment["TEST_PANEL_UI"] == "1" else {
            throw XCTSkip("Set TEST_PANEL_UI to measure the real popover.")
        }
        _ = NSApplication.shared
        let store = Store(), updates = Updates()
        func sample(_ index: Int, state: String) throws -> Worker {
            let live = state != "done"
            let row = """
            {"key":"run/\(index)","run":"run","worker":\(index),"host":"Codex","name":"Example",
             "project":"Sample","route":"Mixed","task":"Check","phase":"review","effort":"high",
             "state":"\(state)","used":0,"size":0,"started":0,"duration":2,"live":\(live),
             "count":\(live ? 3 : 6),"completed":\(live ? 0 : 6),"locked":\(live),"steps":[]}
            """
            return try JSONDecoder().decode(Worker.self, from: Data(row.utf8))
        }
        let workers = try (1...6).map { try sample($0, state: "done") }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        defer { NSStatusBar.system.removeStatusItem(item) }
        let button = try XCTUnwrap(item.button)
        button.imagePosition = .imageLeading
        button.displayActivity(Snapshot(failed: true), name: "Test", hasUpdate: false)
        XCTAssertEqual(button.toolTip, "Test · 0 active · Failed")
        button.displayActivity(store.snapshot, name: "Test", hasUpdate: false)
        try await Task.sleep(for: .milliseconds(500))
        let bar = try XCTUnwrap(button.window)
        let visible = try XCTUnwrap(bar.screen?.visibleFrame)
        let anchor = bar.convertToScreen(button.convert(button.bounds, to: nil))
        let popover = PanelGeometry.indicatorPopover(store: store, updates: updates)
        popover.animates = false
        store.snapshot.workers = workers
        let lifetime = try XCTUnwrap(PanelGeometry.showIndicator(
            popover, below: button, store: store, updates: updates, activate: false
        ))
        defer { lifetime.cancel(); popover.close() }
        for count in [6, 0, 1, 3, 6] {
            if count == 3 {
                store.snapshot.workers = try (1...3).map { try sample($0, state: $0 == 3 ? "queued" : "working") }
                button.displayActivity(store.snapshot, name: "Test", hasUpdate: true)
                XCTAssertEqual(button.title, " 2 ↑")
                XCTAssertEqual(button.toolTip, "Test · 2 running · 1 queued")
                XCTAssertEqual(button.accessibilityLabel(), button.toolTip)
                XCTAssertEqual(store.snapshot.menu.map(\.worker), [1, 2, 3])
            } else {
                store.snapshot.workers = Array(workers.prefix(count))
            }
            button.displayActivity(store.snapshot, name: "Test", hasUpdate: false)
            XCTAssertNotNil(button.image)
            XCTAssertEqual(button.title, count == 3 ? " 2" : "")
            try await Task.sleep(for: .milliseconds(300))
            XCTAssertEqual(popover.contentSize, IndicatorLayout.contentSize(
                in: visible, below: anchor, rowCount: count, hasUpdate: false
            ))
            let view = try XCTUnwrap(popover.contentViewController?.view)
            let panel = try XCTUnwrap(view.window)
            let frame = panel.frame
            let content = panel.convertToScreen(view.convert(view.bounds, to: nil))
            print("Indicator", count, frame, "content", content, "screen", visible)
            XCTAssertGreaterThanOrEqual(frame.minY, visible.minY)
            // AppKit draws the arrow into the menu bar. All controls must be below it.
            XCTAssertTrue(visible.contains(content))
            XCTAssertLessThanOrEqual(frame.maxY, bar.screen!.frame.maxY)
            XCTAssertGreaterThanOrEqual(frame.minX, visible.minX)
            XCTAssertLessThanOrEqual(frame.maxX, visible.maxX)
        }
    }
}
