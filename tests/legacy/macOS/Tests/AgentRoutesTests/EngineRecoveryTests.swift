import Foundation
import XCTest
@testable import AgentRoutes

final class EngineRecoveryTests: XCTestCase {
    private func fixture() throws -> (Engine, URL) {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        addTeardownBlock { try? FileManager.default.removeItem(at: directory) }
        let client = directory.appendingPathComponent("panel")
        let catalog = String(decoding: try JSONEncoder().encode(Catalog()), as: UTF8.self)
        let script = """
        #!/bin/sh
        cd "$FIXTURE" || exit 1
        echo start >> sessions
        while IFS= read -r line; do
            case "$line" in
                *'"action":"load"'*)
                    echo load >> loads
                    if [ ! -f loaded ] || [ -f load-error ]; then
                        echo first > loaded
                        echo '{"error":"Cannot read settings"}'
                    else
                        echo '{"value":\(catalog)}'
                    fi ;;
                *'"action":"hosts"'*)
                    echo hosts >> host-reads
                    if [ -f hosts-disconnect ]; then exit 1; fi
                    if [ -f hosts-error ]; then echo '{"error":"Cannot read hosts"}'
                    else echo '{"value":[]}'
                    fi ;;
                *'"action":"activity"'*)
                    if [ -f disconnect ]; then exit 1
                    elif [ -f activity-error ]; then echo '{"error":"Cannot read activity"}'
                    elif [ -f failed ]; then
                        echo '{"value":{"workers":[{"key":"run/1","run":"run","worker":1,"host":"Codex","name":"Sample","project":"Example","route":"Mixed","task":"Check","phase":"implement","effort":"high","state":"failed","used":0,"size":0,"started":0,"duration":2,"live":false,"count":2,"completed":0,"locked":false,"steps":[]}],"failed":true}}'
                    elif [ -f worker ]; then
                        echo '{"value":{"workers":[{"key":"run/1","run":"run","worker":1,"host":"Codex","name":"Hermes","project":"Example","route":"Mixed","task":"Check","phase":"review","effort":"high","state":"done","used":0,"size":0,"started":0,"duration":2,"live":false,"count":1,"completed":1,"locked":false,"steps":[]}],"failed":false}}'
                    else echo '{"value":{"workers":[],"failed":false}}'
                    fi ;;
                *'"action":"models"'*)
                    touch probing
                    i=0
                    while [ "$i" -lt 100 ]; do
                        i=$((i + 1))
                        [ -f stopped ] && break
                        sleep 0.03
                    done
                    if [ -f stopped ]; then echo '{"value":true}'
                    else echo '{"value":false}'
                    fi ;;
                *'"action":"stop"'*) touch stopped; echo '{"value":true}' ;;
                *'"action":"inspect"'*)
                    if [ -f inspect-disconnect ]; then exit 1; fi
                    if [ -f failed ]; then cat retry-state; continue; fi
                    decision=unchecked
                    if [ -f finding-saved ]; then decision=confirmed; fi
                    printf '{"value":{"report":"Review","findings":[{"id":"f1","label":"Finding","decision":"%s"}]}}\\n' "$decision" ;;
                *'"action":"setFinding"'*) echo finding >> writes; echo saved > finding-saved; exit 1 ;;
                *'"action":"importPreset"'*) echo import >> writes; exit 1 ;;
                *'"action":"save"'*)
                    echo save >> writes
                    if [ -f malformed-save ]; then echo '{}'
                    elif [ -f save-conflict ]; then echo '{"error":"Settings changed in another process."}'
                    else exit 1
                    fi ;;
                *) echo '{"error":"unexpected request"}' ;;
            esac
        done
        """
        try Data(script.utf8).write(to: client)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: client.path)
        return (Engine(executable: client, environment: ["FIXTURE": directory.path]), directory)
    }

    @MainActor
    func testModelProbeDoesNotSerializeActivityAndStopBehindIt() async throws {
        let (engine, directory) = try fixture()
        for flag in ["loaded", "worker"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.load()
        let lookup = Task { try await store.probe("models", [:], session: store.session) as Bool }
        for _ in 0..<100 {
            if FileManager.default.fileExists(atPath: directory.appendingPathComponent("probing").path) { break }
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertTrue(FileManager.default.fileExists(atPath: directory.appendingPathComponent("probing").path))
        await store.refresh()
        XCTAssertEqual(store.selection, "run/1")
        store.perform("stop", ["run": "run", "worker": 1])
        let stopped = try await lookup.value
        XCTAssertTrue(stopped)
    }

    @MainActor
    func testFailedSelectionRefreshesWhenOnlyRetryEligibilityChanges() async throws {
        let (engine, directory) = try fixture()
        for flag in ["loaded", "failed"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.load()
        for state in ["Wait for sibling", "Eligible", "Already queued"] {
            let reply = try JSONSerialization.data(withJSONObject: ["value": ["retrySummary": state]])
            try (reply + Data([10])).write(to: directory.appendingPathComponent("retry-state"))
            await store.refresh()
            XCTAssertEqual(store.selection, "run/1")
            XCTAssertEqual(store.details?.retrySummary, state)
        }
    }

    @MainActor
    func testRefreshRecoversInitialLoadAndLostSession() async throws {
        let (engine, directory) = try fixture()
        let store = Store(engine: engine)
        store.page = .preferences
        await store.load()
        XCTAssertFalse(store.loaded)
        XCTAssertEqual(store.issue, "Cannot read settings")
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertNil(store.issue)

        let flag = directory.appendingPathComponent("disconnect")
        try Data().write(to: flag)
        await store.refresh()
        XCTAssertFalse(store.loaded)
        try FileManager.default.removeItem(at: flag)
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertNil(store.issue)
        XCTAssertEqual(store.page, .preferences)
    }

    @MainActor
    func testFailedReloadInvalidatesThePreviousWriteBaseline() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        let store = Store(engine: engine)
        await store.load()
        XCTAssertTrue(store.loaded)

        let flag = directory.appendingPathComponent("load-error")
        try Data().write(to: flag)
        await store.load()
        XCTAssertFalse(store.loaded)
        XCTAssertEqual(store.issue, "Cannot read settings")
        do {
            let _: Catalog = try await engine.call("save")
            XCTFail("A failed load must not leave the old baseline usable")
        } catch is EngineDisconnected {}
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.appendingPathComponent("writes").path))

        try FileManager.default.removeItem(at: flag)
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertNil(store.issue)
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("sessions"), encoding: .utf8), "start\n")
    }

    @MainActor
    func testHostsAndActivityRecoverIndependentlyWithoutReloadingSettings() async throws {
        let (engine, directory) = try fixture()
        let hostsError = directory.appendingPathComponent("hosts-error")
        let activityError = directory.appendingPathComponent("activity-error")
        for flag in [directory.appendingPathComponent("loaded"), hostsError, activityError] {
            try Data().write(to: flag)
        }
        let store = Store(engine: engine)
        await store.load()
        XCTAssertTrue(store.loaded)
        XCTAssertEqual(store.issue, "Cannot read hosts")
        await store.refresh()
        XCTAssertEqual(store.issue, "Cannot read hosts")

        try FileManager.default.removeItem(at: hostsError)
        await store.refresh()
        XCTAssertEqual(store.issue, "Cannot read activity")
        try FileManager.default.removeItem(at: activityError)
        await store.refresh()
        XCTAssertNil(store.issue)
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("loads"), encoding: .utf8), "load\n")
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("host-reads"), encoding: .utf8),
                       "hosts\nhosts\nhosts\n")

        try Data().write(to: activityError)
        await store.refresh()
        // A caller can publish an unrelated issue with the same text.
        store.issue = "Cannot read activity"
        try FileManager.default.removeItem(at: activityError)
        await store.refresh()
        XCTAssertEqual(store.issue, "Cannot read activity")
    }

    @MainActor
    func testInspectDisconnectInvalidatesDetailsAndPreservesAnActionIssue() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        try Data().write(to: directory.appendingPathComponent("worker"))
        let store = Store(engine: engine)
        await store.load()
        await store.refresh()
        XCTAssertEqual(store.details?.report, "Review")
        store.issue = "Could not save changes"

        let flag = directory.appendingPathComponent("inspect-disconnect")
        try Data().write(to: flag)
        await store.refresh(reloadDetails: true)
        XCTAssertFalse(store.loaded)
        XCTAssertNil(store.details)
        XCTAssertEqual(store.issue, "Could not save changes")

        try FileManager.default.removeItem(at: flag)
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertEqual(store.selection, "run/1")
        XCTAssertEqual(store.details?.report, "Review")
        XCTAssertEqual(store.issue, "Could not save changes")
    }

    @MainActor
    func testMalformedSaveReplyIsNotReplayedOrClearedByRecovery() async throws {
        let (engine, directory) = try fixture()
        for flag in ["loaded", "malformed-save"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.load()
        do {
            try await store.save("preferences", original: "", key: "", value: store.catalog)
            XCTFail("A missing write reply must invalidate the session")
        } catch is EngineDisconnected {}
        XCTAssertFalse(store.loaded)
        let message = try XCTUnwrap(store.issue)
        XCTAssertTrue(message.contains("reply"))

        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertEqual(store.issue, message)
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("writes"), encoding: .utf8), "save\n")
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("sessions"), encoding: .utf8), "start\nstart\n")
    }

    @MainActor
    func testSaveConflictIsNotTreatedAsADisconnectOrRetried() async throws {
        let (engine, directory) = try fixture()
        for flag in ["loaded", "save-conflict"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.load()
        do {
            try await store.save("preferences", original: "", key: "", value: store.catalog)
            XCTFail("Expected the save conflict to be reported")
        } catch let error as Problem {
            XCTAssertEqual(error.localizedDescription, "Settings changed in another process.")
        }
        XCTAssertTrue(store.loaded)
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("loads"), encoding: .utf8), "load\n")
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("writes"), encoding: .utf8), "save\n")
    }

    @MainActor
    func testLostFindingReplyRefreshesTheSavedDecisionWithoutWritingAgain() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        try Data().write(to: directory.appendingPathComponent("worker"))
        let store = Store(engine: engine)
        await store.load()
        await store.refresh()
        let worker = try XCTUnwrap(store.selected)
        let finding = try XCTUnwrap(store.details?.findings?.first)
        store.setFinding(.confirmed, for: finding, on: worker)
        let clock = ContinuousClock()
        let deadline = clock.now.advanced(by: .seconds(5))
        while !store.findingSaves.isEmpty, clock.now < deadline {
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertTrue(store.findingSaves.isEmpty)
        XCTAssertFalse(store.loaded)
        XCTAssertNil(store.details)
        let message = try XCTUnwrap(store.issue)

        await store.refresh()
        XCTAssertEqual(store.details?.findings?.first?.savedDecision, .confirmed)
        XCTAssertEqual(store.issue, message)
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("writes"), encoding: .utf8), "finding\n")
    }

    func testWriteFromAnOlderLoadIsRejectedBeforeSending() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        let previous = UUID(), current = UUID()
        let _: Catalog = try await engine.call("load", session: previous)
        let _: Catalog = try await engine.call("load", session: current)
        do {
            let _: Catalog = try await engine.call("save", session: previous)
            XCTFail("A queued write must not use a newer baseline")
        } catch is EngineDisconnected {}
        let _: Snapshot = try await engine.call("activity", session: current)
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.appendingPathComponent("writes").path))
    }

    @MainActor
    func testUnreadableCatalogStillAllowsActivityButBlocksChanges() async throws {
        let (engine, directory) = try fixture()
        for flag in ["load-error", "worker"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.refresh()
        XCTAssertFalse(store.loaded)
        XCTAssertFalse(store.hasCatalog)
        XCTAssertEqual(store.snapshot.workers.first?.key, "run/1")
        XCTAssertEqual(store.issue, "Cannot read settings")
        do {
            let _: Catalog = try await engine.call("save")
            XCTFail("No save is allowed until a successful load")
        } catch is EngineDisconnected {}
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.appendingPathComponent("writes").path))
    }

    @MainActor
    func testCatalogSurvivesImmediateHostsDisconnect() async throws {
        let (engine, directory) = try fixture()
        for flag in ["loaded", "hosts-disconnect"] { try Data().write(to: directory.appendingPathComponent(flag)) }
        let store = Store(engine: engine)
        await store.load()
        XCTAssertFalse(store.loaded)
        XCTAssertTrue(store.hasCatalog)
        XCTAssertNil(store.session)
    }

    @MainActor
    func testImportWithLostReplyPreservesWarningAndIsNotRepeated() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        let store = Store(engine: engine)
        await store.load()
        let session = try XCTUnwrap(store.session)
        do {
            try await store.writeCatalog("importPreset", [:], session: session)
            XCTFail("Expected to lose the reply")
        } catch is EngineDisconnected {}
        await store.refresh()
        XCTAssertTrue(store.loaded)
        XCTAssertTrue(store.issue?.contains("confirm the route was created") == true)
        do {
            try await store.writeCatalog("importPreset", [:], session: session)
            XCTFail("An expired preview must not authorize another write")
        } catch is Problem {}
        XCTAssertEqual(try String(contentsOf: directory.appendingPathComponent("writes"), encoding: .utf8), "import\n")
    }

    func testLostWriteReplyRequiresReloadAndNeverReplays() async throws {
        let (engine, directory) = try fixture()
        try Data().write(to: directory.appendingPathComponent("loaded"))
        let _: Catalog = try await engine.call("load")
        for _ in 0..<2 {
            do {
                let _: Catalog = try await engine.call("save")
                XCTFail("Expected a lost reply or a disconnected session")
            } catch is EngineDisconnected {}
        }
        let _: Catalog = try await engine.call("load")
        let _: Snapshot = try await engine.call("activity")
        let log = try String(contentsOf: directory.appendingPathComponent("writes"), encoding: .utf8)
        XCTAssertEqual(log, "save\n")
    }
}
