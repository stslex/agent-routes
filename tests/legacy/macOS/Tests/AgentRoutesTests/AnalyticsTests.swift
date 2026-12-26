import XCTest
@testable import AgentRoutes

final class AnalyticsTests: XCTestCase {
    func testAnalyticsPreservesEngineGroupsAndMultilineText() throws {
        let data = Data(#"""
        {"overview":"All history\nMissing readings are unknown.","sections":[
            {"title":"Routes","rows":[{"label":"$review","detail":"2 workers\nDuration · 40s\n1 confirmed"}]},
            {"title":"Integrations","rows":[]},
            {"title":"Budgets","rows":[]},
            {"title":"Models","rows":[]},
            {"title":"Coordinator and external measurements","rows":[{"label":"Unknown","detail":"No **host** readings"}]}
        ]}
        """#.utf8)
        let report = try JSONDecoder().decode(AnalyticsReport.self, from: data)
        XCTAssertEqual(report.overview, "All history\nMissing readings are unknown.")
        XCTAssertEqual(report.sections.map(\.title), ["Routes", "Integrations", "Budgets", "Models",
                                                      "Coordinator and external measurements"])
        XCTAssertEqual(report.sections.first?.rows.first?.label, "$review")
        XCTAssertEqual(report.sections.first?.rows.first?.detail, "2 workers\nDuration · 40s\n1 confirmed")
        XCTAssertEqual(report.sections.last?.rows.first?.detail, "No **host** readings")
    }

    func testEmptyAnalyticsIsDistinctFromMissingFields() throws {
        let decoder = JSONDecoder()
        let report = try decoder.decode(AnalyticsReport.self, from: Data(#"{"overview":"","sections":[]}"#.utf8))
        XCTAssertTrue(report.overview.isEmpty)
        XCTAssertTrue(report.sections.isEmpty)
        XCTAssertThrowsError(try decoder.decode(AnalyticsReport.self, from: Data(#"{"overview":""}"#.utf8)))
    }
}

final class FindingDecodingTests: XCTestCase {
    func testLegacyInspectionKeepsReportWithoutFindings() throws {
        let data = Data(#"{"locked":false,"report":"Original report text","reviewSummary":"1 finding"}"#.utf8)
        let details = try JSONDecoder().decode(Details.self, from: data)
        XCTAssertNil(details.findings)
        XCTAssertEqual(details.report, "Original report text")
        XCTAssertEqual(details.reviewSummary, "1 finding")
    }

    func testInspectionDecodesFindingIDsLabelsAndDecisions() throws {
        let data = Data(#"""
        {"locked":false,"report":"Full report text","findings":[
            {"id":"f1","label":"HIGH · a.swift:3 · Lost update\non retry","decision":"unchecked"},
            {"id":"f2","label":"HIGH · a.swift:5 · Race","decision":"confirmed"},
            {"id":"f3","label":"LOW · b.swift:2 · Redundant check","decision":"duplicate"},
            {"id":"f4","label":"LOW · b.swift:8 · Unreachable code","decision":"false_positive"}
        ]}
        """#.utf8)
        let details = try JSONDecoder().decode(Details.self, from: data)
        let findings = try XCTUnwrap(details.findings)
        XCTAssertEqual(findings.map(\.id), ["f1", "f2", "f3", "f4"])
        XCTAssertEqual(findings.first?.label, "HIGH · a.swift:3 · Lost update\non retry")
        XCTAssertEqual(findings.compactMap(\.savedDecision), [.unchecked, .confirmed, .duplicate, .falsePositive])
        XCTAssertEqual(FindingDecision.allCases.map(\.rawValue), ["unchecked", "confirmed", "duplicate", "false_positive"])
        XCTAssertEqual(FindingDecision.allCases.map(\.label), ["Unchecked", "Confirmed", "Duplicate", "False positive"])
    }

    func testLockedReviewCannotOfferFindingDecisions() throws {
        let decoder = JSONDecoder()
        func worker(locked: Bool) throws -> Worker {
            try decoder.decode(Worker.self, from: Data("""
            {"key":"run/1","run":"run","worker":1,"host":"Host","name":"Reviewer",
             "project":"Example","route":"Review","task":"Check","phase":"review","effort":"high",
             "state":"done","used":0,"size":0,"started":0,"duration":2,"live":false,
             "count":2,"completed":1,"locked":\(locked),"steps":[]}
            """.utf8))
        }
        func details(locked: Bool) throws -> Details {
            try decoder.decode(Details.self, from: Data("""
            {"locked":\(locked),"report":"Full report text","findings":[
                {"id":"f1","label":"HIGH · a.swift:3 · Lost update","decision":"unchecked"}
            ]}
            """.utf8))
        }
        let unlocked = try details(locked: false)
        let locked = try details(locked: true)
        let done = try worker(locked: false)
        XCTAssertNil(unlocked.editableFindings(for: try worker(locked: true)))
        XCTAssertNil(locked.editableFindings(for: done))
        XCTAssertEqual(unlocked.editableFindings(for: done)?.first?.id, "f1")
    }

    func testMissingOrUnknownDecisionDoesNotBecomeUnchecked() throws {
        let data = Data(#"""
        {"report":"Full report text","findings":[
            {"id":"f1","label":"HIGH · a.swift:3 · Lost update"},
            {"id":"f2","label":"HIGH · a.swift:5 · Race","decision":"future_decision"}
        ]}
        """#.utf8)
        let details = try JSONDecoder().decode(Details.self, from: data)
        let findings = try XCTUnwrap(details.findings)
        XCTAssertEqual(findings.count, 2)
        XCTAssertTrue(findings.allSatisfy { $0.savedDecision == nil })
        XCTAssertEqual(details.report, "Full report text")
    }
}
