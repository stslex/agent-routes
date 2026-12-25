import XCTest
@testable import AgentRoutes

final class WorkflowTests: XCTestCase {
    func testAnyProjectIsScopedToAnInstalledCommand() {
        func item(_ id: String, draft: Bool = false, installed: Bool = true) -> WorkflowLibraryItem {
            WorkflowLibraryItem(id: id, key: "key", name: id, count: 1, version: "v1",
                                draft: draft, issue: nil, installed: installed, needsUpdate: false)
        }
        XCTAssertNil(item("draft", draft: true).anyProjectSelection)
        XCTAssertNil(item("local", installed: false).anyProjectSelection)
        XCTAssertEqual(item("first").anyProjectSelection, "@workflow:first")
        XCTAssertNotEqual(item("first").anyProjectSelection, item("second").anyProjectSelection)
        XCTAssertEqual(InterfaceCatalog.shared.ru["Any project"], "Любой проект")
    }

    func testHostPathsAreExplicitAndUndoRestoresFixedPaths() throws {
        let step = WorkflowStep(id: "build", phase: "implement", writes: ["src"])
        XCTAssertFalse(String(decoding: try JSONEncoder().encode(step), as: UTF8.self).contains("host_paths"))
        var history = WorkflowHistory(WorkflowDocument(graph: WorkflowGraph(nodes: [step])))
        history.edit { $0.graph.nodes[0].chooseHostPaths(true) }
        let selected = history.value.graph.nodes[0]
        XCTAssertEqual(selected.host_paths, true)
        XCTAssertTrue(selected.writes.isEmpty)
        XCTAssertEqual(try JSONDecoder().decode(WorkflowStep.self, from: JSONEncoder().encode(selected)), selected)
        history.undo()
        XCTAssertEqual(history.value.graph.nodes[0], step)
        var readOnly = WorkflowStep(id: "read")
        readOnly.chooseHostPaths(true)
        XCTAssertNil(readOnly.host_paths)
    }

    func testWorkflowPathsEffortAndSaveNormalization() throws {
        var step = WorkflowStep(id: "build")
        step.writes = ["src", " docs", ""]
        step.reads = [" ", " README "]
        step.effort = "fixed"
        step.levels = ["high"]
        step.reconcileAlternatives()
        XCTAssertEqual(step.effort, "inherit")
        XCTAssertTrue(step.levels.isEmpty)
        let graph = WorkflowGraph(id: "", nodes: [step]).prepared
        XCTAssertEqual(graph.nodes[0].writes, ["src", "docs"])
        XCTAssertEqual(graph.nodes[0].reads, ["README"])
        var history = WorkflowHistory(WorkflowDocument(graph: graph))
        var saved = history.value
        saved.graph.id = "build"
        history.saved(saved)
        XCTAssertTrue(history.past.isEmpty)
        XCTAssertEqual(history.value.graph.id, "build")
        let raw = Data("""
        {"nodes":[{"task":"step","state":"ready","missing":[],"members":["one"],"models":{},
                   "host_options":{"one":{"demo":["high"]}}}]}
        """.utf8)
        let row = try JSONDecoder().decode(WorkflowSimulation.self, from: raw).nodes[0]
        XCTAssertTrue(row.modelLabel("one").contains("demo"))
    }

    func testWorkflowModelPinsTrackExactIDChanges() {
        var step = WorkflowStep(id: "test")
        step.chooseModel("caf\u{00E9}", for: "agent")
        let initial = WorkflowDocument(graph: .init(nodes: [step]))
        var history = WorkflowHistory(initial)
        let edit = WorkflowLibraryEdit(name: "Check", document: initial)
        history.edit { $0.graph.nodes[0].chooseModel("cafe\u{0301}", for: "agent") }
        XCTAssertTrue(edit.isDirty(history.value))
        history.undo()
        XCTAssertFalse(edit.isDirty(history.value))
    }

    func testWorkflowLibraryDraftAndHistoryIsolation() throws {
        let value = WorkflowDocument(graph: .init(id: "alpha", nodes: [.init(id: "test")]))
        var history = WorkflowHistory(value)
        var edit = WorkflowLibraryEdit(name: "Первый", document: value)
        XCTAssertFalse(edit.isDirty(history.value))
        edit.name = "Второй"
        XCTAssertTrue(edit.isDirty(history.value))
        edit.name = "Первый"
        history.edit { $0.layout["test"] = [5, 6] }
        XCTAssertTrue(edit.isDirty(history.value))
        history.undo()
        XCTAssertFalse(edit.isDirty(history.value))
        XCTAssertTrue(WorkflowLibraryEdit(name: "Demo", document: nil).isDirty(value))
        let replacement = WorkflowHistory(WorkflowDocument())
        XCTAssertTrue(replacement.past.isEmpty && replacement.future.isEmpty)
        let catalog = InterfaceCatalog.shared
        for key in ["Install command", "New workflow", "Delete workflow?", "Run ID", "From route", "Pin"] {
            XCTAssertNotNil(catalog.ru[key])
        }
    }

    func testAppearancePersistsWithoutEditingTheWorkflow() throws {
        let suite = "WorkflowTests-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let settings = InterfaceSettings(defaults: defaults)
        XCTAssertEqual(settings.language, "en")
        XCTAssertEqual(settings.text("Node settings"), "Node settings")
        let catalog = settings.catalog
        XCTAssertEqual(catalog.colors.count, 20)
        XCTAssertEqual(Set(catalog.colors.map(\.light)).count, 20)
        XCTAssertEqual(Set(catalog.colors.map(\.dark)).count, 20)
        for label in catalog.labels.values { XCTAssertNotNil(catalog.ru[label], label) }
        let ids = ["self", "native", "route", "target:glm-slot", "target:qwen-slot"]
        XCTAssertEqual(ids.map(settings.colorIndex), [0, 1, 2, 19, 7])
        settings.assignColors(to: ["opencode", "claude", "hermes", "gemini"])
        XCTAssertEqual(settings.colorIndex("target:claude"), 3)
        XCTAssertEqual(settings.colorIndex("target:opencode"), 4)
        XCTAssertEqual(Set(settings.assigned.values).count, 4)
        settings.setColor("target:gemini", 3)
        XCTAssertNotEqual(settings.colorIndex("target:claude"), 3)
        settings.setColor("target:gemini", nil)
        XCTAssertEqual(settings.colorIndex("target:claude"), 3)
        settings.assignColors(to: ["claude"])
        settings.assignWorkflowColors(to: ["opencode", "claude", "opencode"])
        XCTAssertEqual(settings.colorIndex("target:claude"), 3)
        XCTAssertEqual(settings.colorIndex("target:opencode"), 4)
        settings.setColor("target:opencode", 3)
        XCTAssertEqual(settings.colorIndex("target:claude"), 3)
        settings.assignWorkflowColors(to: [])
        XCTAssertNil(settings.assigned["target:opencode"])
        XCTAssertEqual(settings.colorIndex("target:claude"), 3)
        settings.setColor("target:opencode", nil)
        settings.language = "ru"
        settings.setColor("self", 9)
        settings.setColor("target:glm-slot", 11)
        let again = InterfaceSettings(defaults: defaults)
        XCTAssertEqual(again.text("Node settings"), "Настройки узла")
        XCTAssertEqual(again.text("custom-id"), "custom-id")
        XCTAssertEqual(again.colorIndex("self"), 9)
        XCTAssertEqual(again.colorIndex("target:glm-slot"), 11)
        again.setColor("self", nil)
        XCTAssertEqual(again.colorIndex("self"), 0)
        again.setColor("self", 100)
        XCTAssertEqual(again.colorIndex("self"), 0)
    }

    func testEditHistoryKeepsRedoOnNoOpAndDropsInvalidSimulationChoices() {
        var history = WorkflowHistory()
        history.edit { $0.graph.nodes = [WorkflowStep(id: "test")] }
        history.edit { $0.graph.nodes[0].chooseModel("m", for: "remote") }
        let candidates = ["test": "remote", "missing": "self"]
        XCTAssertEqual(history.value.validChoices(candidates), ["test": "remote"])
        history.undo()
        history.edit { $0.layout = [:] }
        XCTAssertEqual(history.future.count, 1)
        XCTAssertTrue(history.value.validChoices(candidates).isEmpty)
        history.redo()
        for i in 0..<90 { history.edit { $0.layout["test"] = [i, 42] } }
        XCTAssertEqual(history.past.count, 80)
        history.undo()
        XCTAssertEqual(history.value.layout["test"], [88, 42])
    }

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

    func testPrerequisitesDoNotChooseTheReviewSubject() {
        var node = WorkflowStep(id: "review", phase: "review")
        node.setPrerequisite("prepare", enabled: true)
        XCTAssertNil(node.reviews)
        node.setPrerequisite("code", enabled: true)
        node.reviews = "code"
        node.setPrerequisite("prepare", enabled: false)
        XCTAssertEqual(node.reviews, "code")
        node.setPrerequisite("code", enabled: false)
        XCTAssertNil(node.reviews)
        XCTAssertTrue(node.requires.isEmpty)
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

    func testWorkflowWorkerAccessIsOptionalAndScoped() throws {
        var policy = WorkflowPolicy()
        policy.set("first", recipient: WorkflowRecipient())
        let legacy = try JSONEncoder().encode(policy)
        let text = String(decoding: legacy, as: UTF8.self)
        XCTAssertFalse(text.contains("keyring_account"))
        XCTAssertFalse(text.contains("profile_skills"))
        XCTAssertEqual(try JSONDecoder().decode(WorkflowPolicy.self, from: legacy), policy)

        policy.set("first", recipient: WorkflowRecipient(profile_skills: true))
        let digest = String(repeating: "a", count: 64)
        policy.set("second", recipient: WorkflowRecipient(keyring_account: digest))
        let encoded = try JSONEncoder().encode(policy)
        let restored = try JSONDecoder().decode(WorkflowPolicy.self, from: encoded)
        XCTAssertEqual(restored, policy)
        XCTAssertNil(restored.targets["first"]?.keyring_account)
        XCTAssertNil(restored.targets["second"]?.profile_skills)
    }

    func testPolicyEditorKeepsSharedLimitsAndRoundTrips() throws {
        var policy = WorkflowPolicy()
        policy.host = "opencode"
        policy.set("one", recipient: WorkflowRecipient(group: "chatgpt"))
        policy.groups["chatgpt"] = 2
        policy.set("two", recipient: WorkflowRecipient(group: "chatgpt", model: "different"))
        policy.set("one", recipient: nil)
        XCTAssertEqual(policy.groups, ["chatgpt": 2])
        let data = try JSONEncoder().encode(policy)
        XCTAssertEqual(try JSONDecoder().decode(WorkflowPolicy.self, from: data), policy)
        for host in ["codex", "agy", "opencode", "zcode"] {
            var variant = WorkflowPolicy(host: host)
            variant.mode = "manual"
            variant.workflow = "small-fix"
            let encoded = try JSONEncoder().encode(variant)
            XCTAssertEqual(try JSONDecoder().decode(WorkflowPolicy.self, from: encoded).host, host)
        }
        let overviewRaw = Data("""
        {"status":"manual","host":"opencode",
         "hosts":[{"id":"opencode","name":"OpenCode 2","allowed":true,"capabilities":{"mcp":true,"native":false}}],
         "policy":{"version":1,"host":"opencode","mode":"manual","workflow":"small-fix","native":"managed",
                   "routes":[],"targets":{},"groups":{},"parallel":2,"calls":4,"recipes":[]},
         "catalog":[],"runs":[{"title":"OpenCode 2 · reserved","detail":"Attempt 2","host":"opencode",
                              "handle":"0123456789abcdef","generation":2,"state":"reserved"}],
         "workflows":[],"proposals":[]}
        """.utf8)
        let overview = try JSONDecoder().decode(WorkflowOverview.self, from: overviewRaw)
        XCTAssertEqual(overview.host, "opencode")
        XCTAssertEqual(overview.hosts?.first?.name, "OpenCode 2")
        XCTAssertEqual(overview.policy.host, "opencode")
        XCTAssertEqual(overview.runs.first?.host, "opencode")

        let emptyOverviewRaw = Data("""
        {"status":"off","host":null,
         "hosts":[{"id":"codex","name":"Codex","allowed":true,"capabilities":{"mcp":true,"native":true}},
                  {"id":"opencode","name":"OpenCode 2","allowed":true,"capabilities":{"mcp":true,"native":false}}],
         "policy":{"version":1,"host":"","mode":"commands","workflow":null,"native":"managed",
                   "routes":[],"targets":{},"groups":{},"parallel":2,"calls":4,"recipes":[]},
         "catalog":[],"runs":[],"workflows":[],"proposals":[]}
        """.utf8)
        let emptyOverview = try JSONDecoder().decode(WorkflowOverview.self, from: emptyOverviewRaw)
        XCTAssertNil(emptyOverview.host)
        XCTAssertEqual(emptyOverview.policy.host, "")

        let inspectionRaw = Data("""
        {"project":"/tmp/example","stamp":"abc","scope":"Local project","recipients":{},
         "text":"Host · OpenCode 2 -> Codex",
         "host_change":{"from":"opencode","to":"codex","active_reservations":[
             {"host":"opencode","handle":"0123456789abcdef","generation":2,"state":"reserved"}]},
         "current":{"version":1,"host":"opencode","mode":"manual","workflow":"w","native":"managed",
                    "routes":[],"targets":{},"groups":{},"parallel":2,"calls":4,"recipes":[]},
         "proposed":{"version":1,"host":"codex","mode":"manual","workflow":"w","native":"managed",
                     "routes":[],"targets":{},"groups":{},"parallel":2,"calls":4,"recipes":[]}}
        """.utf8)
        let inspection = try JSONDecoder().decode(WorkflowInspection.self, from: inspectionRaw)
        XCTAssertEqual(inspection.current?.host, "opencode")
        XCTAssertEqual(inspection.proposed.host, "codex")
        let change = try XCTUnwrap(inspection.host_change)
        XCTAssertEqual(change.from, "opencode")
        XCTAssertEqual(change.to, "codex")
        let reservation = try XCTUnwrap(change.active_reservations.first)
        XCTAssertEqual(reservation.host, "opencode")
        XCTAssertEqual(reservation.handle, "0123456789abcdef")
        XCTAssertEqual(reservation.generation, 2)
        XCTAssertEqual(reservation.state, "reserved")

        let catalog = InterfaceCatalog.shared
        for key in [
            "Coordinating host",
            "Active reservations will remain after the host change.",
            "Host instructions",
            "not granted",
            "Choose one coordinating host.",
            "Managed coordination is off for this host and project.",
        ] {
            XCTAssertNotNil(catalog.ru[key], key)
        }
    }
}
