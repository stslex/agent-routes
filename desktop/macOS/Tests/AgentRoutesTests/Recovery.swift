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

// Creating a SwiftUI window can occupy the main actor during a timed
// cancellation. Run the window and deadline checks one at a time.
@Suite(.serialized)
struct PanelWindowTests {
    @MainActor @Test func antigravityDiscoveryFinishesIndependentlyOfSaves() async throws {
        let engine = try FakePanel("""
        case "$line" in
          *'"action":"models"'*)
            case "$line" in *'"refresh":true'*) ;; *) exit 1 ;; esac
            until [ -f "$0.saved" ]; do
                [ -f "$0" ] || exit 1
                /bin/sleep 0.02
            done
            echo '{"id":1,"version":2,"value":{"models":["first"]}}' ;;
          *'"action":"save"'*)
            : > "$0.saved"
            echo '{"id":1,"version":2,"value":"saved"}' ;;
          *) exit 1 ;;
        esac
        """)
        defer { engine.remove() }
        let panel = Panel(engine: engine.pipe)
        let task = Task {
            try await panel.integrationModels(for: .object(["kind": .string("agy")]), refresh: true)
        }
        for _ in 0..<100 where !FileManager.default.fileExists(atPath: engine.log.path) {
            try await Task.sleep(for: .milliseconds(10))
        }
        let started = try engine.actions()
        try #require(started == ["models"])
        // Closing the integration should not kill an in-flight catalog lookup.
        task.cancel()
        let saved = try await panel.engine.send("save", [:])
        let models = try await task.value
        #expect(saved.str == "saved")
        #expect(models["models"][0].str == "first")
        #expect(try engine.actions() == ["models", "save"])
    }

    @MainActor @Test func activePanelRefreshesWithoutNavigation() async throws {
        let engine = try FakePanel("""
        case "$line" in
          *'"id":1,'*|*'"id":1}'*) echo '{"id":1,"version":2,"value":[{"state":"running"}]}' ;;
          *) echo '{"id":2,"version":2,"value":[{"state":"completed"}]}' ;;
        esac
        """)
        defer { engine.remove() }
        let panel = Panel(engine: engine.pipe)
        panel.tab = 0
        var seen: [String] = []
        let task = Task {
            await panel.poll { seen.append(panel.rows.first?["state"].str ?? "") }
        }
        defer { task.cancel() }
        for _ in 0..<250 where seen.count < 2 {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(seen.prefix(2) == ["running", "completed"])
        #expect(try engine.actions().prefix(2) == ["activity", "activity"])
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
        case "$line" in
          *'"action":"warm"'*) echo '{"id":1,"version":2,"value":"ready"}' ;;
          *'"action":"activity"'*) trap '' TERM; exec /bin/sleep 5 ;;
          *'"action":"load"'*) echo '{"id":3,"version":2,"value":"loaded"}' ;;
          *) exit 1 ;;
        esac
        """)
        defer { engine.remove() }
        // Measure a stalled reply separately from the first launch of a fresh executable.
        let ready = try await engine.pipe.send("warm", [:])
        try #require(ready == .string("ready"))
        let start = ContinuousClock.now
        await #expect(throws: EngineDisconnected.self) {
            try await engine.pipe.send("activity", [:], deadlineAfter: 500_000_000)
        }
        #expect(start.duration(to: .now) < .seconds(1))
        let response = try await engine.pipe.send("load", [:])
        #expect(response == .string("loaded"))
        #expect(try engine.actions() == ["warm", "activity", "load"])
    }
}

@MainActor @Test func draftSurvivesDisconnectWithOneSave() async throws {
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"save"'*) exit 1 ;;
      *'"action":"load"'*) echo '{"id":2,"version":2,"value":{"catalog":{"routes":{"team":{"name":"original"}}},"revision":"next"}}' ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    panel.catalog["routes"]["team"]["name"] = .string("original")
    panel.revision = .string("start")
    let editor = panel.routes
    editor.load("team", panel)
    editor.draft["name"] = .string("draft")
    await editor.save(panel, remove: false)
    #expect(panel.hasDraft && !panel.canRestart)
    #expect(editor.draft["name"].str == "draft")
    #expect(try engine.actions() == ["save", "load"])
    #expect(editor.revision == .string("next"))
    panel.revision = .string("rollback")
    panel.migrationPending = true
    editor.refresh(panel)
    #expect(editor.revision == .string("next"))
    panel.migrationPending = false
    panel.catalog["routes"]["team"]["name"] = .string("other editor")
    editor.refresh(panel)
    #expect(editor.revision == .string("next"))
    editor.load("team", panel)
    #expect(editor.draft["name"].str == "other editor")
}

@MainActor @Test func conflictAllowsExplicitRetryOfUnchangedEntry() async throws {
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"save"'*)
        case "$line" in
          *'"revision":"next"'*) echo '{"id":3,"version":2,"value":{"catalog":{"routes":{"team":{"name":"draft"}}},"revision":"saved"}}' ;;
          *) echo '{"id":1,"version":2,"error":"catalog changed, reload before saving"}' ;;
        esac ;;
      *'"action":"load"'*) echo '{"id":2,"version":2,"value":{"catalog":{"routes":{"team":{"name":"original"}}},"revision":"next"}}' ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    panel.catalog["routes"]["team"]["name"] = .string("original")
    panel.revision = .string("start")
    let editor = panel.routes
    editor.load("team", panel)
    editor.draft["name"] = .string("draft")
    await editor.save(panel, remove: false)
    #expect(try engine.actions() == ["save", "load"])
    #expect(editor.dirty && editor.revision == .string("next"))
    await editor.save(panel, remove: false)
    #expect(try engine.actions() == ["save", "load", "save"])
    #expect(!editor.dirty && editor.revision == .string("saved"))
}

@MainActor @Test(arguments: [false, true])
func cleanDeleteRefreshesAfterConflictOrLostReply(committed: Bool) async throws {
    let save = committed ? "exit 1" : #"echo '{"id":1,"version":2,"error":"catalog changed, reload before saving"}'"#
    let routes = committed ? "{}" : #"{"team":{"name":"original"}}"#
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"save"'*) \(save) ;;
      *'"action":"load"'*) echo '{"id":2,"version":2,"value":{"catalog":{"routes":\(routes)},"revision":"next"}}' ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    panel.catalog["routes"]["team"]["name"] = .string("original")
    panel.revision = .string("start")
    let editor = panel.routes
    editor.load("team", panel)
    #expect(!editor.dirty)
    await editor.save(panel, remove: true)
    #expect(try engine.actions() == ["save", "load"])
    #expect(!editor.dirty && editor.revision == .string("next"))
    #expect(editor.original == (committed ? "" : "team"))
}

@MainActor @Test func preferencesGateWritesBeforeLoadAndDuringCommit() async throws {
    let engine = try FakePanel("""
    case "$line" in
      *'"action":"preferences"'*) echo '{"id":1,"version":2,"value":{"catalog":{"tray":true},"revision":"next"}}' ;;
      *'"action":"sync"'*'"revision":"next"'*|*'"revision":"next"'*'"action":"sync"'*) echo '{"id":2,"version":2,"value":{"catalog":{"tray":true},"revision":"saved"}}' ;;
      *) exit 1 ;;
    esac
    """)
    defer { engine.remove() }
    let panel = Panel(engine: engine.pipe)
    #expect(panel.writePreferences() == nil)
    panel.revision = .string("start")
    let write = try #require(panel.writePreferences(["tray":.bool(true)]))
    #expect(!panel.canWritePreferences && !panel.canRestart)
    #expect(panel.writePreferences(["timeout_minutes":.number(5)]) == nil)
    await write.value
    #expect(panel.canWritePreferences && panel.revision == .string("next"))
    await panel.writePreferences()?.value
    #expect(try engine.actions() == ["preferences", "sync"])
    #expect(panel.revision == .string("saved") && panel.error.isEmpty)
}

extension PanelWindowTests {
    @MainActor @Test func stoppedChildIsReapedOnWindowClose() async throws {
        let engine = try FakePanel("""
        case "$line" in
          *'"action":"activity"'*) echo $$ > "$0.pid"; kill -STOP $$ ;;
          *'"action":"load"'*) echo '{"id":2,"version":2,"value":"reopened"}' ;;
        esac
        """)
        defer { engine.remove() }
        let panel = Panel(engine: engine.pipe)
        let lifecycle = PanelLifecycle()
        lifecycle.panel = panel
        lifecycle.setPolling(true)
        defer { lifecycle.setPolling(false) }
        let pidFile = engine.dir.appendingPathComponent("agent-routes.pid")
        for _ in 0..<200 where !FileManager.default.fileExists(atPath: pidFile.path) {
            try await Task.sleep(for: .milliseconds(10))
        }
        let pid = try #require(Int32(String(contentsOf: pidFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)))
        // Hiding in the menu bar must leave the outstanding read alone.
        lifecycle.setPolling(true)
        try await Task.sleep(for: .milliseconds(350))
        #expect(kill(pid, 0) == 0)
        #expect(try engine.actions() == ["activity"])
        let start = ContinuousClock.now
        lifecycle.setPolling(false)
        let response = try await engine.pipe.send("load", [:])
        #expect(start.duration(to: .now) < .seconds(1))
        #expect(response.str == "reopened")
        #expect(kill(pid, 0) == -1 && errno == ESRCH)
        #expect(try engine.actions() == ["activity", "load"])
    }
}
