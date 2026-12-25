import Foundation
import Testing
@testable import AgentRoutes

private struct FakePanel {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("panel test " + UUID().uuidString)
    let pipe: PanelPipe
    let log: URL

    init(_ body: String, timeout: UInt64 = 2_000_000_000) throws {
        let script = dir.appendingPathComponent("agent-routes")
        log = script.appendingPathExtension("log")
        pipe = PanelPipe(executable: script, timeout: timeout)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        try """
        #!/bin/sh
        [ "$1" = _panel ] || exit 1
        while read -r line; do
            printf '%s\\n' "$line" >> "$0.log"
            \(body)
        done
        """.write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
    }
    func actions() throws -> [String] {
        try String(contentsOf: log, encoding: .utf8).split(separator: "\n").map {
            try JSONDecoder().decode(Doc.self, from: Data($0.utf8))["action"].str
        }
    }
    func remove() { try? FileManager.default.removeItem(at: dir) }
}

@MainActor @Test(arguments: ["save", "preferences"])
func staleRevisionRefreshesCatalogWithoutReplayingEdit(action: String) async throws {
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"\(action)"'*) echo '{"id":1,"version":2,"error":"catalog changed, reload before saving"}' ;;
      *'"action":"load"'*) echo '{"id":2,"version":2,"value":{"catalog":{"version":2},"revision":"new"}}' ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    panel.revision = .string("old")
    var saved = false
    await panel.call(action, ["revision": panel.revision]) { _ in saved = true }
    #expect(!saved)
    #expect(!panel.error.isEmpty)
    #expect(panel.revision == .string("new"))
    #expect(panel.catalog["version"].int == 2)
    #expect(try engine.actions() == [action, "load"])
}

@MainActor @Test func pollRecoversFromLostInitialLoad() async throws {
    let engine = try FakePanel("""
    if [ ! -f "$0.once" ]; then
        : > "$0.once"
        exit 1
    fi
    case "$line" in
      *'"action":"load"'*) echo '{"id":2,"version":2,"value":{"catalog":{"version":2},"revision":"loaded"}}' ;;
      *'"action":"activity"'*)
        case "$line" in
          *'"id":2'*) echo '{"id":2,"version":2,"value":[]}' ;;
          *) echo '{"id":3,"version":2,"value":[]}' ;;
        esac ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    await panel.call("load")
    await panel.call("activity")
    #expect(panel.revision == .string("loaded"))
    #expect(try engine.actions() == ["load", "load", "activity"])
}

@MainActor @Test func closingWindowCancelsBlockedPoll() async throws {
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"activity"'*) read -r again || exit 1 ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    let task = Task { await panel.poll() }
    defer { task.cancel() }
    for _ in 0..<100 where !FileManager.default.fileExists(atPath: engine.log.path) {
        try await Task.sleep(for: .milliseconds(10))
    }
    try #require(FileManager.default.fileExists(atPath: engine.log.path))
    let start = ContinuousClock.now
    task.cancel()
    await task.value
    #expect(start.duration(to: .now) < .seconds(1))
    #expect(panel.error.isEmpty)
    #expect(try engine.actions() == ["activity"])
}

@Test func unresponsivePanelDoesNotBlockReconnect() async throws {
    let engine = try FakePanel("""
    if [ ! -f "$0.once" ]; then
        : > "$0.once"
        trap '' TERM
        exec /bin/sleep 5
    fi
    echo '{"id":2,"version":2,"value":"loaded"}'
    """, timeout: 500_000_000)
    defer { engine.remove() }
    await #expect(throws: EngineDisconnected.self) { try await engine.pipe.send("activity", [:]) }
    let response = try await engine.pipe.send("load", [:])
    #expect(response == .string("loaded"))
    #expect(try engine.actions() == ["activity", "load"])
}
