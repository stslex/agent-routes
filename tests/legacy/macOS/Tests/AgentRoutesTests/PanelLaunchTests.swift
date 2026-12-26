import AppKit
import CoreGraphics
import XCTest

final class PanelLaunchTests: XCTestCase {
    // Requires a logged-in WindowServer session. Never launch someone's
    // installed panel or use their settings during ordinary unit tests.
    @MainActor
    func testPackagedTrayAndReopen() async throws {
        let env = ProcessInfo.processInfo.environment
        guard env["TEST_PANEL_UI"] == "1", let app = env["TEST_APP"] else {
            throw XCTSkip("Set TEST_PANEL_UI=1 and TEST_APP to exercise the packaged UI.")
        }
        let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let state = home.appendingPathComponent("state/agent-routes")
        try FileManager.default.createDirectory(at: state, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: home) }

        let panel = Process()
        panel.executableURL = URL(fileURLWithPath: app).appendingPathComponent("Contents/MacOS/AgentRoutes")
        // This test counts windows after a reveal, so run as a returning user.
        panel.arguments = ["--tray", "-automatic", "NO", "-setupAssistantSeen", "YES"]
        panel.environment = [
            "HOME": home.path, "PATH": "/usr/bin:/bin", "XDG_STATE_HOME": home.appendingPathComponent("state").path,
            "XDG_CONFIG_HOME": home.appendingPathComponent("config").path
        ]
        try panel.run()
        defer {
            if panel.isRunning { panel.terminate() }
            panel.waitUntilExit()
        }

        let flag = state.appendingPathComponent("show")
        func visibleWindowCount() -> Int? {
            guard let list = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)
                    as? [[String: Any]] else { return nil }
            return list.filter {
                ($0[kCGWindowOwnerPID as String] as? Int32) == panel.processIdentifier &&
                ($0[kCGWindowLayer as String] as? Int) == 0
            }.count
        }
        func waitForPolicy(_ policy: NSApplication.ActivationPolicy) async throws {
            for _ in 0..<150 {
                guard panel.isRunning else { return XCTFail("Panel exited unexpectedly") }
                if NSRunningApplication(processIdentifier: panel.processIdentifier)?.activationPolicy == policy,
                   visibleWindowCount() == (policy == .regular ? 1 : 0),
                   FileManager.default.fileExists(atPath: state.appendingPathComponent("panel.lock").path),
                   !FileManager.default.fileExists(atPath: flag.path) { return }
                try await Task.sleep(for: .milliseconds(100))
            }
            XCTFail("Timed out waiting for panel activation policy \(policy)")
        }
        try await waitForPolicy(.accessory)
        try Data("panel".utf8).write(to: flag, options: .atomic)
        try await waitForPolicy(.regular)
    }
}
