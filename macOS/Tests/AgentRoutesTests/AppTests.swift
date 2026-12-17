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
