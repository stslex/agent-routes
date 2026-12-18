import XCTest
@testable import AgentRoutes

final class AppTests: XCTestCase {
    let emptyDigest = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    func testHermesCodexOptIn() throws {
        let legacy = Data("""
        {"name":"Hermes","kind":"hermes","profile":"work","model":"GLM","effort":"high","deep":"max"}
        """.utf8)
        var target = try JSONDecoder().decode(Integration.self, from: legacy)
        XCTAssertFalse(target.usesCodex)
        XCTAssertTrue(target.levels.contains("max"))
        target.codex_login = true
        let saved = try JSONEncoder().encode(target)
        XCTAssertTrue(try JSONDecoder().decode(Integration.self, from: saved).usesCodex)
        XCTAssertEqual(target.levels.last, "xhigh")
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
             "state":"working","used":0,"size":0,"started":0,"duration":2,"live":\(index < 9),
             "count":6,"completed":0,"locked":true,"steps":[]}
            """
        }
        let snapshot = try JSONDecoder().decode(Snapshot.self, from: Data("""
        {"workers":[\(values.joined(separator: ","))],"failed":false}
        """.utf8))
        XCTAssertEqual(snapshot.menu.count, 8)
        XCTAssertEqual(snapshot.menu.first?.origin, "Codex  →  Example  ·  Mixed")
        XCTAssertNil(snapshot.menu.first?.review_role)
        XCTAssertNil(snapshot.menu.first?.diff_bytes)
    }

    func testReviewWorkerDecodesActualScopeAndRole() throws {
        let data = Data("""
        {"key":"run/1","run":"run","worker":1,"host":"Codex","name":"Hermes",
         "project":"Example","route":"Mixed","task":"Check","phase":"review","effort":"high",
         "state":"done","used":10,"size":4000,"started":0,"duration":2,"live":false,
         "count":1,"completed":1,"locked":false,"steps":[],"review_role":"architecture","diff_bytes":1357}
        """.utf8)
        let worker = try JSONDecoder().decode(Worker.self, from: data)
        XCTAssertEqual(worker.review_role, "architecture")
        XCTAssertEqual(worker.diff_bytes, 1357)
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
        let catalog: Catalog = try await engine.call("load")
        XCTAssertTrue(catalog.tray)
        let snapshot: Snapshot = try await engine.call("activity")
        XCTAssertTrue(snapshot.workers.isEmpty)
        let hosts: [AgentRoutes.Host] = try await engine.call("hosts")
        XCTAssertEqual(hosts.count, 4)
        let version = try XCTUnwrap(Bundle(url: bundle)?.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
        try release("macos-v" + version).validate(bundle, installed: bundle)
        XCTAssertThrowsError(try release("macos-v99.0.0").validate(bundle, installed: bundle))
    }
}
