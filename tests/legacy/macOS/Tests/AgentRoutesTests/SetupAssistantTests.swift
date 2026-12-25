import Foundation
import XCTest
@testable import AgentRoutes

final class SetupAssistantTests: XCTestCase {
    @MainActor
    func testOnlyFirstRevealOffersSetupButSettingsCanReopenIt() async throws {
        let suite = "SetupAssistantTests-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = Store()
        XCTAssertFalse(store.showsSetupAssistant)
        store.showSetupAssistant(automatically: true, defaults: defaults)
        XCTAssertTrue(store.showsSetupAssistant)
        XCTAssertFalse(store.loaded)

        store.showsSetupAssistant = false
        store.showSetupAssistant(automatically: true, defaults: defaults)
        XCTAssertFalse(store.showsSetupAssistant)

        let reopened = Store()
        reopened.showSetupAssistant(automatically: true, defaults: defaults)
        XCTAssertFalse(reopened.showsSetupAssistant)
        reopened.showSetupAssistant(defaults: defaults)
        XCTAssertTrue(reopened.showsSetupAssistant)
        XCTAssertEqual(reopened.catalog, Catalog())
    }

    func testSetupOptionsDecodeWithoutHostPathsAndFallbackForNewStates() throws {
        let data = Data("""
        {"hosts":[{"id":"codex","name":"Codex","state":"installed"},
                  {"id":"other","name":"Other","state":"new-status"}],
         "projects":["/local/example"], "summaryAvailable":true,
         "scenarios":[{"id":"mcp","title":"Connect MCP hosts","detail":"Check access."}]}
        """.utf8)
        let options = try JSONDecoder().decode(SetupOptions.self, from: data)
        XCTAssertEqual(options.hosts.map(\.status), ["MCP installed", "Unknown"])
        XCTAssertEqual(options.projects, ["/local/example"])
        XCTAssertTrue(options.summaryAvailable)
        XCTAssertEqual(options.scenarios.first?.id, "mcp")
        XCTAssertEqual(options.scenarios.first?.title, "Connect MCP hosts")
        XCTAssertEqual(options.scenarios.first?.detail, "Check access.")
    }

    func testPromptArgumentsKeepProjectLocalWhenSummaryIsOff() {
        var selection = SetupSelection()
        let initial = selection.arguments(for: "setup", language: "en")
        XCTAssertEqual(Set(initial.keys), ["scenario", "language", "host", "project", "includeSummary"])
        XCTAssertEqual(initial["host"] as? String, "")
        XCTAssertEqual(initial["project"] as? String, "")
        XCTAssertEqual(initial["includeSummary"] as? Bool, true)

        selection.host = "codex"
        selection.project = "/local/example"
        let scoped = selection.arguments(for: "workflow", language: "ru")
        XCTAssertEqual(scoped["project"] as? String, selection.project)
        selection.includeSummary = false
        let minimal = selection.arguments(for: "workflow", language: "ru")
        XCTAssertEqual(minimal["scenario"] as? String, "workflow")
        XCTAssertEqual(minimal["language"] as? String, "ru")
        XCTAssertEqual(minimal["host"] as? String, "codex")
        XCTAssertEqual(minimal["project"] as? String, "")
        XCTAssertEqual(minimal["includeSummary"] as? Bool, false)
    }
}
