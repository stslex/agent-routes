import Foundation
import Testing
@testable import AgentRoutes

@Test func usageKeepsTokenDirectionsAndContextSeparate() throws {
    let counts = UsageCounters(.object([
        "input": .number(100), "input_tokens": .number(12), "prompt_tokens": .number(3),
        "cached_input_tokens": .number(41), "cache": .object(["read": .number(18), "write": .number(4)]),
        "output_tokens": .number(6), "completion_tokens": .number(8), "reasoning": .number(3),
        "size": .number(300), "used": .number(40)
    ]))
    #expect(counts.input == 115)
    #expect(counts.output == 14)
    #expect(counts.extraKeys == ["cache.read", "cache.write", "cached_input_tokens", "reasoning", "size", "used"])
    let unreported = UsageCounters(.object(["output": .number(0), "size": .number(40)]))
    #expect(unreported.input == nil && unreported.output == 0)
    #expect(throws: Problem.self) { try UsageReport(.object(["breakdown": .array([]), "runs": .number(0)])) }
}

@Test func usagePeriodUsesLocalCalendarDays() throws {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try #require(TimeZone(identifier: "America/New_York"))
    let now = try #require(calendar.date(from: DateComponents(year: 2026, month: 3, day: 9, hour: 10)))
    let week = UsagePeriod.week.arguments(now: now, calendar: calendar)
    let start = Date(timeIntervalSince1970: Double(week["since"]!.int) / 1000)
    #expect(calendar.component(.day, from: start) == 3)
    #expect(calendar.component(.hour, from: start) == 0)
    #expect(week["until"] == .number(Int(now.timeIntervalSince1970 * 1000) + 1))
    #expect(UsagePeriod.all.arguments() == ["details": .bool(true)])
}

#if DEBUG
@Test func usageFromDemoHistoryIncludesAllGroupsAndPreservesMainPipe() async throws {
    let home = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: home) }
    try DemoFixtures.seed(home: home)
    let root = (0..<5).reduce(URL(fileURLWithPath: #filePath)) { dir, _ in dir.deletingLastPathComponent() }
    let engine = PanelPipe(executable: root.appending(path: "target/debug/agent-routes"),
                           environment: ["HOME": home.path, "PATH": "/bin:/usr/bin", "AGENT_ROUTES_PATH_ONLY": "1"])
    let initial = try await engine.send("load", [:])
    let report = try await UsageView.load(engine, period: .all)
    #expect(report.total.workers == 77 && report.total.observed == 77 && report.runs == 77)
    #expect(report.price == nil)
    #expect(report.total.counters.input == 127512 && report.total.counters.output == 29491)
    for group in UsageGroup.allCases {
        let rows = try #require(report.groups[group.rawValue])
        #expect(rows.reduce(0) { $0 + $1.workers } == 77)
    }
    #expect(report.groups["command"]?.first?.id == "work-mixed")
    #expect(report.groups["model"]?.count == 2)
    let empty = try await engine.usage(["details": .bool(true), "since": .number(1), "until": .number(2)])
    #expect(try UsageReport(empty).total.workers == 0)
    let current = try await engine.send("load", [:])
    #expect(initial["revision"] == current["revision"])
}
#endif
