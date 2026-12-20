import XCTest
@testable import AgentRoutes

final class WorkflowTests: XCTestCase {
    func testRouteAndNodeModelPinsAreLocalAndRemovable() throws {
        let old = #"{"name":"Team","members":["one"],"enabled":true,"limit":1}"#
        var route = try JSONDecoder().decode(Route.self, from: Data(old.utf8))
        XCTAssertTrue(route.member_models.isEmpty)
        route.member_models["one"] = "provider/model"
        let data = try JSONEncoder().encode(route)
        XCTAssertEqual(try JSONDecoder().decode(Route.self, from: data), route)
        route.removeMember("one")
        XCTAssertTrue(route.member_models.isEmpty)

        var step = WorkflowStep(id: "build")
        step.chooseModel("provider/model", for: "one")
        XCTAssertEqual(step.owners, ["self", "route"])
        XCTAssertEqual(step.alternatives, ["one"])
        let saved = try JSONEncoder().encode(step)
        XCTAssertEqual(try JSONDecoder().decode(WorkflowStep.self, from: saved), step)
        step.chooseModel("", for: "one")
        XCTAssertNil(step.models)
        step.chooseModel("another", for: "one")
        step.owners = ["self"]
        step.reconcileAlternatives()
        XCTAssertTrue(step.alternatives.isEmpty)
        XCTAssertNil(step.models)
    }

    func testDeliveryFixture() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../../tests/fixtures/delivery.json")
        let result = try JSONDecoder().decode(DeliverySummary.self, from: Data(contentsOf: file))
        XCTAssertEqual(result.rows.first?.canAccept, false)
        XCTAssertEqual(result.rows.first?.next, "Run unit (debug)")
        XCTAssertEqual(result.renew.first?.task, "review")
        let proposal = #"{"task":"api","handle":"old","generation":1,"proof":"exact","detail":"Review"}"#
        let plan = try JSONDecoder().decode(DeliverySummary.Replacement.self, from: Data(proposal.utf8))
        XCTAssertEqual(plan.acceptance["replacementProof"] as? String, "exact")
        XCTAssertEqual(plan.acceptance["handle"] as? String, "old")
        XCTAssertEqual(plan.acceptance["generation"] as? Int, 1)
        var selector = try XCTUnwrap(result.rows.first?.selectors.first)
        selector.test = "Suite.renamed"
        let data = try JSONSerialization.data(withJSONObject: selector.payload)
        let saved = try JSONDecoder().decode(DeliverySummary.Selector.self, from: data)
        XCTAssertEqual(saved.test, "Suite.renamed")
        XCTAssertEqual(saved.id, "example")
        XCTAssertEqual(saved.environment, "jdk17")
        selector.environment = ""
        XCTAssertTrue(selector.payload["environment"] is NSNull)
        var incomplete = selector.payload
        incomplete.removeValue(forKey: "environment")
        XCTAssertThrowsError(try JSONDecoder().decode(DeliverySummary.Selector.self,
            from: JSONSerialization.data(withJSONObject: incomplete)))
    }

    func testFixtureAndRewiring() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../../tests/fixtures/workflow.json")
        let initial = try JSONDecoder().decode(WorkflowDocument.self, from: Data(contentsOf: file))
        var history = WorkflowHistory()
        history.edit { $0 = initial }
        history.edit { $0.link("implementation", to: "tests") }
        XCTAssertEqual(history.value.graph.nodes[2].requires, ["contract", "implementation"])
        history.edit { $0.link("implementation", to: "race", replacing: "tests") }
        XCTAssertEqual(history.value.graph.nodes[2].requires, ["contract"])
        XCTAssertTrue(history.value.graph.nodes[4].requires.contains("implementation"))
        history.edit { $0.link("implementation", to: nil, replacing: "race") }
        XCTAssertEqual(history.value, initial)
        history.undo()
        XCTAssertNotEqual(history.value, initial)
        history.redo()
        let saved = try JSONEncoder().encode(history.value)
        XCTAssertEqual(try JSONDecoder().decode(WorkflowDocument.self, from: saved), initial)
    }

    func testRenameAndRemoveMaintainLayoutReviewAndDependencies() {
        let a = WorkflowStep(id: "build")
        let b = WorkflowStep(id: "check", phase: "review", requires: ["build"], reviews: "build")
        var doc = WorkflowDocument(graph: WorkflowGraph(nodes: [a, b]), layout: ["build": [71, 23]])
        doc.replace("build", with: WorkflowStep(id: "compile"))
        XCTAssertEqual(doc.graph.nodes.last?.requires, ["compile"])
        XCTAssertEqual(doc.graph.nodes.last?.reviews, "compile")
        XCTAssertEqual(doc.layout, ["compile": [71, 23]])
        doc.replace("compile", with: nil)
        XCTAssertTrue(doc.layout.isEmpty)
        XCTAssertNil(doc.graph.nodes.last?.reviews)
        XCTAssertEqual(doc.graph.nodes.last?.requires, [])
    }

    func testPolicyEditorKeepsSharedLimitsAndRoundTrips() throws {
        var policy = WorkflowPolicy()
        policy.set("one", recipient: WorkflowRecipient(group: "chatgpt"))
        policy.groups["chatgpt"] = 2
        policy.set("two", recipient: WorkflowRecipient(group: "chatgpt", model: "different"))
        policy.set("one", recipient: nil)
        XCTAssertEqual(policy.groups, ["chatgpt": 2])
        let data = try JSONEncoder().encode(policy)
        XCTAssertEqual(try JSONDecoder().decode(WorkflowPolicy.self, from: data), policy)
    }
}
