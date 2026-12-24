import XCTest
@testable import AgentRoutes

final class AppTests: XCTestCase {
    func testAllowAllRoundTripWithLegacyCatalog() throws {
        let decoder = JSONDecoder(), encoder = JSONEncoder()
        var saved = Catalog()
        saved.projects["/example"] = false
        saved.policies["/example"] = ProjectPolicy(hosts: [], workers: ["test": "pin"])
        var draft = try decoder.decode(Catalog.self, from: encoder.encode(saved))
        XCTAssertFalse(draft.allowAll)
        XCTAssertNil(draft.allow_all)
        for enabled in [true, false] {
            draft.allowAll = enabled
            let data = try encoder.encode(draft)
            let payload = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? [String: Any])
            XCTAssertEqual(payload["allow_all"] as? Bool, enabled)
            let decoded = try decoder.decode(Catalog.self, from: data)
            XCTAssertEqual(decoded.allowAll, enabled)
            XCTAssertEqual(decoded.projects, saved.projects)
            XCTAssertEqual(decoded.policies, saved.policies)
        }
        XCTAssertEqual(InterfaceCatalog.shared.ru["Allow all"], "Разрешить всё")
    }

    let emptyDigest = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    func testHermesCodexOptIn() throws {
        let legacy = Data("""
        {"name":"Hermes","kind":"hermes","profile":"work","model":"GLM","effort":"high","deep":"max"}
        """.utf8)
        var target = try JSONDecoder().decode(Integration.self, from: legacy)
        XCTAssertFalse(target.usesCodex)
        XCTAssertEqual(target.proxyMode, "default")
        XCTAssertTrue(target.levels.contains("max"))
        target.codex_login = true
        let saved = try JSONEncoder().encode(target)
        XCTAssertTrue(try JSONDecoder().decode(Integration.self, from: saved).usesCodex)
        XCTAssertEqual(target.levels.last, "xhigh")
    }

    func testIntegrationProxyRoundTrip() throws {
        var target = Integration()
        XCTAssertTrue(target.supportsProxy)
        for value in ["direct", "@work", "http://127.0.0.1:8080"] {
            target.proxy = value
            let data = try JSONEncoder().encode(target)
            let decoded = try JSONDecoder().decode(Integration.self, from: data)
            XCTAssertEqual(decoded.proxy, value)
            XCTAssertEqual(decoded.proxyMode, value == "direct" ? "direct" : "custom")
        }
        target.kind = "agy"
        XCTAssertFalse(target.supportsProxy)
    }

    func testAntigravityLoginOptIn() throws {
        let legacy = Data("""
        {"name":"Antigravity","kind":"agy","profile":"work","model":"gemini-4-neon","effort":"high","deep":"xhigh"}
        """.utf8)
        let decoder = JSONDecoder()
        let encoder = JSONEncoder()
        let saved = try decoder.decode(Integration.self, from: legacy)
        var draft = saved
        XCTAssertNil(saved.google_login)
        XCTAssertEqual(saved.antigravityLogin, .geminiAPIKey)
        XCTAssertEqual(saved.antigravityLogin.rawValue, "Gemini API key")
        XCTAssertEqual(saved.antigravityLogin.quotaSource, "Gemini API quota and billing")
        XCTAssertEqual(saved.levels.last, "max")
        let advertised = ModelChoice(id: saved.model, name: "Fixture", source: .listing, levels: ["max"])
        XCTAssertEqual(ModelRules.allowedLevels(for: saved, choice: advertised), ["max"])

        draft.name = "Renamed"
        let renamed = try decoder.decode(Integration.self, from: encoder.encode(draft))
        XCTAssertNil(renamed.google_login)

        draft.antigravityLogin = .google
        let google = try decoder.decode(Integration.self, from: encoder.encode(draft))
        XCTAssertEqual(google.google_login, true)
        XCTAssertEqual(google.antigravityLogin, .google)
        XCTAssertEqual(google.antigravityLogin.rawValue, "Google login (agy)")
        XCTAssertEqual(google.antigravityLogin.quotaSource, "Google account quota")
        XCTAssertNil(saved.google_login)

        draft.antigravityLogin = .geminiAPIKey
        let gemini = try decoder.decode(Integration.self, from: encoder.encode(draft))
        XCTAssertEqual(gemini.google_login, false)
        XCTAssertEqual(gemini.antigravityLogin, .geminiAPIKey)
    }

    func testLegacyRouteDefaultsToIndependentReviewAfterImplementation() throws {
        let data = Data("""
        {"name":"Mixed","members":["first","second"],"limit":2,"enabled":true}
        """.utf8)
        let route = try JSONDecoder().decode(Route.self, from: data)
        XCTAssertEqual(route.review_policy, "always")
        XCTAssertEqual(route.review_mode, "independent")
        XCTAssertTrue(route.review_roles.isEmpty)
        XCTAssertTrue(route.member_effort.isEmpty)
        XCTAssertEqual(route.public_instructions, "")
    }

    func testEditingImportedRoutePreservesPresetData() throws {
        let instructions = "Review migration safety.\nKeep API compatibility."
        let data = Data(#"""
        {"name":"Imported","members":["first","second"],"limit":2,"enabled":false,
         "member_effort":{"first":{"implement":"high","investigate":"medium","review":"xhigh"}},
         "public_instructions":"Review migration safety.\nKeep API compatibility."}
        """#.utf8)
        let decoder = JSONDecoder()
        var route = try decoder.decode(Route.self, from: data)
        route.name = "Renamed"
        route.members.swapAt(0, 1)
        let saved = try decoder.decode(Route.self, from: JSONEncoder().encode(route))
        XCTAssertEqual(saved.name, "Renamed")
        XCTAssertEqual(saved.members, ["second", "first"])
        XCTAssertFalse(saved.enabled)
        XCTAssertEqual(saved.member_effort, ["first": ["implement": "high", "investigate": "medium", "review": "xhigh"]])
        XCTAssertEqual(saved.public_instructions, instructions)
    }

    func testRouteMembershipChangesPreserveIndependentWorkerLimit() throws {
        var route = Route()
        XCTAssertEqual(route.limit, 2)
        let members = (1...9).map { "worker-\($0)" }
        for id in members {
            route.addMember(id)
        }
        route.addMember(members[0])
        XCTAssertEqual(route.members, members)
        XCTAssertEqual(route.limit, 2)

        route.limit = 1
        route.removeMember(members[0])
        let saved = try JSONDecoder().decode(Route.self, from: JSONEncoder().encode(route))
        XCTAssertEqual(saved.members, Array(members.dropFirst()))
        XCTAssertEqual(saved.limit, 1)
    }

    func testDuplicateMemberDraftUsesSeparateIDsAndPins() throws {
        var route = Route()
        let key = String(repeating: "a", count: 40)
        let prefix = String(key.prefix(38))
        let targets = [key: Integration(), prefix + "-2": Integration()]
        route.addMember(key)
        let second = route.duplicate(key, targets: targets)
        let third = route.duplicate(second, targets: targets)
        XCTAssertEqual(second, prefix + "-3")
        XCTAssertEqual(third, prefix + "-4")
        route.member_models = [key: "first", second: "second", third: "third"]
        route.removeMember(second)
        XCTAssertEqual(route.members, [key, third])
        XCTAssertEqual(route.member_models, [key: "first", third: "third"])
        let draft = try JSONSerialization.jsonObject(with: JSONEncoder().encode(route)) as? [String: Any]
        XCTAssertEqual(draft?["copies"] as? [String: String], [third: key])
        route.removeMember(third)
        XCTAssertNil(route.copies)
    }

    func testConcurrentWorkerLimitInputAndNumericRoundTrip() throws {
        XCTAssertEqual(Route.workerLimit(from: " 1 "), 1)
        let maximum = try XCTUnwrap(Route.workerLimit(from: "2147483647"))
        XCTAssertEqual(maximum, Int(Int32.max))
        for input in ["", "0", "-1", "1.5", "2e3", "2147483648", "99999999999999999999"] {
            XCTAssertNil(Route.workerLimit(from: input), "Accepted invalid limit \(input)")
        }

        var route = Route()
        route.limit = maximum
        let data = try JSONEncoder().encode(route)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(object["limit"] as? Int, maximum)
        XCTAssertEqual(try JSONDecoder().decode(Route.self, from: data).limit, maximum)
    }

    func testRemovingMemberDropsOnlyItsRouteEffortOverride() {
        let effort = ["implement": "high", "investigate": "medium", "review": "xhigh"]
        var route = Route()
        route.members = ["first", "second"]
        route.member_effort = ["first": effort, "second": effort]
        route.removeMember("first")
        XCTAssertEqual(route.members, ["second"])
        XCTAssertEqual(route.member_effort, ["second": effort])
    }

    func testDecodesSharedPortablePreview() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("tests/fixtures/portable-preview.json"))
        let preview = try JSONDecoder().decode(PresetPreview.self, from: data)
        XCTAssertEqual(preview.roles, ["correctness", "architecture"])
        XCTAssertFalse(preview.ready)
        XCTAssertTrue(preview.summary.contains("2. architecture → Unbound"))
        XCTAssertTrue(preview.summary.contains("implement high · investigate medium · review high"))
        XCTAssertTrue(preview.summary.hasSuffix("Check migration safety and backwards compatibility."))
    }

    func testRouteRoleRoundTripKeepsRolesByMemberID() throws {
        let data = Data("""
        {"name":"Mixed","members":["first","second","third"],"limit":3,"enabled":true,
         "review_policy":"manual","review_mode":"specialized",
         "review_roles":{"first":"security","second":"testing"}}
        """.utf8)
        let decoder = JSONDecoder()
        let encoder = JSONEncoder()
        var route = try decoder.decode(Route.self, from: data)
        XCTAssertEqual(route.review_mode, "specialized")
        route.members.swapAt(0, 2)
        route.review_mode = "independent"
        route = try decoder.decode(Route.self, from: encoder.encode(route))
        XCTAssertEqual(route.members, ["third", "second", "first"])
        XCTAssertEqual(route.review_policy, "manual")
        XCTAssertEqual(route.review_mode, "independent")
        XCTAssertEqual(route.review_roles, ["first": "security", "second": "testing"])
        route.review_mode = "specialized"
        route.removeMember("second")
        let saved = try decoder.decode(Route.self, from: encoder.encode(route))
        XCTAssertEqual(saved.members, ["third", "first"])
        XCTAssertEqual(saved.review_mode, "specialized")
        XCTAssertEqual(saved.review_roles, ["first": "security"])
    }

    func testPhaseEffortOverridesRoundTripWithoutReplacingLegacyFallbacks() throws {
        let legacy = Data("""
        {"name":"Hermes","kind":"hermes","profile":"work","model":"GLM","effort":"medium","deep":"max"}
        """.utf8)
        let decoder = JSONDecoder()
        var target = try decoder.decode(Integration.self, from: legacy)
        XCTAssertTrue(target.phase_effort.isEmpty)
        XCTAssertEqual(target.effectiveEffort(for: .implement), "medium")
        XCTAssertEqual(target.effectiveEffort(for: .investigate), "max")
        XCTAssertEqual(target.effectiveEffort(for: .review), "max")

        target.phase_effort = ["implement": "low", "review": "xhigh"]
        let saved = try decoder.decode(Integration.self, from: JSONEncoder().encode(target))
        XCTAssertEqual(saved.phase_effort, ["implement": "low", "review": "xhigh"])
        XCTAssertEqual(saved.effort, "medium")
        XCTAssertEqual(saved.deep, "max")
        XCTAssertEqual(saved.effectiveEffort(for: .implement), "low")
        XCTAssertEqual(saved.effectiveEffort(for: .investigate), "max")
        XCTAssertEqual(saved.effectiveEffort(for: .review), "xhigh")
    }

    func testNewOpenCodeIntegrationUsesProviderDefaults() {
        var target = Integration()
        target.kind = "opencode"
        target.resetUnsupportedEffort()
        XCTAssertEqual(Integration.Phase.allCases.map { target.effectiveEffort(for: $0) },
                       ["default", "default", "default"])
        target.phase_effort["review"] = "high"
        XCTAssertEqual(target.effectiveEffort(for: .review), "high")
    }

    func testChangingProviderResetsOnlyUnsupportedEffortLevels() {
        var target = Integration()
        target.phase_effort = ["implement": "low", "investigate": "max", "review": "medium"]
        target.codex_login = true
        target.resetUnsupportedEffort()
        XCTAssertEqual(target.phase_effort, ["implement": "low", "review": "medium"])
        XCTAssertEqual(target.deep, "xhigh")
        XCTAssertEqual(target.effectiveEffort(for: .investigate), "xhigh")

        target.codex_login = false
        target.kind = "zai"
        target.resetUnsupportedEffort()
        XCTAssertTrue(target.phase_effort.isEmpty)
        XCTAssertEqual(Integration.Phase.allCases.map { target.effectiveEffort(for: $0) },
                       ["default", "default", "default"])
    }

    func release(_ tag: String, host: String = "github.com", draft: Bool = false, preview: Bool = false) -> Release {
        let version = String(tag.dropFirst(7))
        let file = "AgentRoutes-\(version)-\(Release.arch).zip"
        let url = URL(string: "https://\(host)/stslex/agent-routes/releases/download/\(tag)/\(file)")!
        return Release(tag_name: tag, draft: draft, prerelease: preview, assets: [
            .init(name: file, browser_download_url: url, digest: emptyDigest)
        ])
    }

    func testReleaseChannelAndAuthenticity() throws {
        let list = [release("nix-v99.0.0"), release("macos-v2.0.0", draft: true),
                    release("macos-v1.2.10"), release("macos-v1.2.9"), release("macos-v1.2.12", preview: true),
                    release("macos-v3.0.0", host: "other.example"), release("macos-v1.2.12-rc")]
        let newest = try XCTUnwrap(Release.latest(list, after: "1.2.3"))
        XCTAssertEqual(newest.version, "1.2.10")
        XCTAssertNil(Release.latest(list, after: "1.2.10"))
        XCTAssertNil(Release.components("1.2.03"))
        XCTAssertNoThrow(try newest.verify(Data()))
        XCTAssertThrowsError(try newest.verify(Data([1])))
    }

    func testAtomicSwapAndRollback() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let a = directory.appendingPathComponent("Agent Routes.app")
        let b = directory.appendingPathComponent("Replacement.app")
        for app in [a, b] {
            try FileManager.default.createDirectory(at: app, withIntermediateDirectories: false)
        }
        try Data().write(to: a.appendingPathComponent("old"))
        try Release.swap(a, b)
        XCTAssertTrue(FileManager.default.fileExists(atPath: b.appendingPathComponent("old").path))
        try Release.swap(a, b)
        XCTAssertTrue(FileManager.default.fileExists(atPath: a.appendingPathComponent("old").path))
    }

    func testMenuRetainsEveryActiveWorker() throws {
        let values = (1...9).map { index in
            """
            {"key":"run/\(index)","run":"run","worker":\(index),"host":"Codex","name":"Hermes",
             "project":"Example","route":"Mixed","task":"Check","phase":"review","effort":"high",
             "state":"\(index < 7 ? "queued" : "working")","used":0,"size":0,"started":0,"duration":2,"live":\(index < 9),
             "count":9,"completed":0,"locked":true,"steps":[]}
            """
        }
        let snapshot = try JSONDecoder().decode(Snapshot.self, from: Data("""
        {"workers":[\(values.joined(separator: ","))],"failed":false}
        """.utf8))
        XCTAssertEqual(snapshot.menu.count, 8)
        XCTAssertTrue(snapshot.canStopRun(for: snapshot.workers[8]))
        XCTAssertNil(snapshot.workers[8].stopActionTitle)
        XCTAssertFalse(Snapshot(workers: [snapshot.workers[8]]).canStopRun(for: snapshot.workers[8]))
        XCTAssertEqual(snapshot.menu.map(\.worker), [7, 8, 1, 2, 3, 4, 5, 6])
        XCTAssertEqual(snapshot.menu.map(\.assignment).prefix(2), ["#7 · run", "#8 · run"])
        XCTAssertEqual(snapshot.statusTitle, " 2")
        XCTAssertEqual(snapshot.activitySummary, "2 running · 6 queued")
        XCTAssertEqual(snapshot.statusSymbol, "arrow.triangle.branch")
        XCTAssertEqual(snapshot.menu.first?.origin, "Codex  →  Example  ·  Mixed")
        XCTAssertNil(snapshot.menu.first?.review_role)
        XCTAssertNil(snapshot.menu.first?.diff_bytes)
    }

    func testQueuedWorkerStaysActiveAndOffersCancellation() throws {
        let data = Data("""
        {"workers":[
          {"key":"run/9","run":"run","worker":9,"host":"Codex","name":"Hermes",
           "project":"Example","route":"Mixed","task":"Check","phase":"review","effort":"high",
           "state":"queued","used":0,"size":0,"started":0,"duration":0,"live":true,
           "count":9,"completed":0,"locked":true,"steps":[]}
        ],"failed":false}
        """.utf8)
        let snapshot = try JSONDecoder().decode(Snapshot.self, from: data)
        let worker = try XCTUnwrap(snapshot.menu.first)
        XCTAssertEqual(snapshot.active, 1)
        XCTAssertTrue(worker.isQueued)
        XCTAssertEqual(snapshot.activitySummary, "0 running · 1 queued")
        XCTAssertEqual(snapshot.statusTitle, "")
        XCTAssertEqual(snapshot.statusSymbol, "clock")
        XCTAssertEqual(Snapshot().statusSymbol, "arrow.triangle.branch")
        XCTAssertEqual(Snapshot(workers: [worker], failed: true).statusSymbol, "exclamationmark.triangle")
        XCTAssertEqual(worker.symbol, "clock")
        XCTAssertEqual(worker.stopActionTitle, "Cancel queued task")
        XCTAssertEqual(worker.args["run"] as? String, "run")
        XCTAssertEqual(worker.args["worker"] as? Int, 9)
    }

    func testReviewWorkerDecodesActualScopeAndRole() throws {
        let data = Data("""
        {"key":"run/1","run":"run","worker":1,"host":"Codex","name":"Hermes",
         "project":"Example","route":"Mixed","task":"Check","phase":"review","effort":"high",
         "state":"done","used":10,"size":4000,"started":0,"duration":2,"live":false,
         "count":1,"completed":1,"locked":false,"steps":[],"review_role":"architecture","diff_bytes":1357,
         "blocked_requests":2,"guidance":{"title":"Worker timed out","action":"Check the connection","destination":"settings"}}
        """.utf8)
        let worker = try JSONDecoder().decode(Worker.self, from: data)
        XCTAssertEqual(worker.review_role, "architecture")
        XCTAssertEqual(worker.diff_bytes, 1357)
        XCTAssertEqual(worker.blockedRequestsCount, 2)
        XCTAssertEqual(worker.guidance?.actionLabelKey, "Open Settings")
        XCTAssertNil(worker.stopActionTitle)
    }

    func testPackagedEngine() async throws {
        guard let app = ProcessInfo.processInfo.environment["TEST_APP"] else {
            throw XCTSkip("Set TEST_APP to the packaged app")
        }
        let bundle = URL(fileURLWithPath: app)
        let cli = bundle.appendingPathComponent("Contents/Resources/engine/agent-routes")
        let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: home) }
        let engine = Engine(executable: cli, environment: ["HOME": home.path, "PATH": "/usr/bin:/bin"])
        let config = home.appendingPathComponent(".config/agent-routes/config.json")
        try FileManager.default.createDirectory(at: config.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("{broken".utf8).write(to: config)
        do {
            let _: Catalog = try await engine.call("load")
            XCTFail("The broken configuration should have failed to load")
        } catch is Problem {}
        let fallback: SetupOptions = try await engine.call("setupOptions")
        XCTAssertFalse(fallback.summaryAvailable)
        XCTAssertTrue(fallback.projects.isEmpty)
        let minimal = SetupSelection(host: "codex", includeSummary: false)
        let generic: String = try await engine.call("setupPrompt", minimal.arguments(for: "setup", language: "en"))
        XCTAssertTrue(generic.contains("agent-routes doctor --host codex"))
        XCTAssertTrue(generic.contains("Agent Routes.app"))
        XCTAssertFalse(generic.contains("Local summary"))
        do {
            let _: [AgentRoutes.Host] = try await engine.call("hosts")
            XCTFail("Setup must not create a writable session")
        } catch is EngineDisconnected {}
        XCTAssertEqual(try Data(contentsOf: config), Data("{broken".utf8))
        try FileManager.default.removeItem(at: config)
        let catalog: Catalog = try await engine.call("load")
        XCTAssertTrue(catalog.tray)
        let snapshot: Snapshot = try await engine.call("activity")
        XCTAssertTrue(snapshot.workers.isEmpty)
        let hosts: [AgentRoutes.Host] = try await engine.call("hosts")
        XCTAssertEqual(hosts.count, 4)
        let setup: SetupOptions = try await engine.call("setupOptions")
        XCTAssertTrue(setup.summaryAvailable)
        XCTAssertEqual(Set(setup.hosts.map(\.id)), Set(hosts.map(\.id)))
        XCTAssertEqual(setup.scenarios.map(\.id), ["setup", "routes", "workflow", "mcp"])
        for scenario in setup.scenarios {
            XCTAssertNotNil(InterfaceCatalog.shared.ru[scenario.title])
            XCTAssertNotNil(InterfaceCatalog.shared.ru[scenario.detail])
            let args = SetupSelection().arguments(for: scenario.id, language: "ru")
            let prompt: String = try await engine.call("setupPrompt", args)
            XCTAssertFalse(prompt.isEmpty)
            XCTAssertFalse(prompt.contains(home.path))
        }
        func library(_ operation: String, _ body: [String: Any]) async throws -> Data {
            let payload = String(decoding: try JSONSerialization.data(withJSONObject: body), as: UTF8.self)
            let response: String = try await engine.call("coordinate", [
                "project": "", "operation": "library-" + operation, "payload": payload
            ])
            return Data(response.utf8)
        }
        let decoder = JSONDecoder()
        let encoder = JSONEncoder()
        let graph = WorkflowGraph(id: "", nodes: [WorkflowStep(id: "check")])
        let saved = try await library("save", [
            "name": "Проверка", "graph": try JSONSerialization.jsonObject(with: encoder.encode(graph)),
            "layout": ["check": [98, 120]]
        ])
        let record = try decoder.decode(WorkflowLibraryRecord.self, from: saved)
        XCTAssertEqual(record.item.command, "$workflow-proverka")
        XCTAssertFalse(record.item.draft)
        XCTAssertFalse(record.item.installed)
        struct Listing: Decodable { let items: [WorkflowLibraryItem] }
        let listing = try await library("list", [:])
        let item = try XCTUnwrap(decoder.decode(Listing.self, from: listing).items.first)
        XCTAssertEqual(item.name, "Проверка")
        let reopened = try await library("load", ["id": item.id])
        let opened = try decoder.decode(WorkflowLibraryRecord.self, from: reopened)
        XCTAssertEqual(opened.document.layout["check"], [98, 120])
        XCTAssertEqual(opened.document.graph.nodes, graph.nodes)
        _ = try await library("delete", item.revision)
        let empty = try await library("list", [:])
        XCTAssertTrue(try decoder.decode(Listing.self, from: empty).items.isEmpty)
        let version = try XCTUnwrap(Bundle(url: bundle)?.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
        try release("macos-v" + version).validate(bundle, installed: bundle)
        XCTAssertThrowsError(try release("macos-v99.0.0").validate(bundle, installed: bundle))
    }
}
