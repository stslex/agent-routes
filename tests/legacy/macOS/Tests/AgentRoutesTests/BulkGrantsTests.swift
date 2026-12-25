import XCTest
@testable import AgentRoutes

final class BulkGrantsTests: XCTestCase {
    func testSharedProjectAccessPreview() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("tests/fixtures/grant-preview.json"))
        let review = try JSONDecoder().decode(GrantPreview.self, from: data)
        XCTAssertEqual(review.token, "test")
        XCTAssertEqual(review.changed, 1)
        XCTAssertTrue(review.summary.contains("Before · hosts · agy, codex, opencode"))
        XCTAssertTrue(review.summary.contains("workers · api, glm, neon"))
    }

    func testLegacyCatalogCanOmitLocalGroups() throws {
        let data = try JSONEncoder().encode(Catalog())
        XCTAssertNil(try JSONDecoder().decode(Catalog.self, from: data).grant_groups)
    }
}
