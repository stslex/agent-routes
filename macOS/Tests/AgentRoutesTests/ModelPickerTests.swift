import XCTest
@testable import AgentRoutes

final class ModelPickerTests: XCTestCase {
    func testOptionalDefaultsAndHostChoiceRoundTrip() throws {
        for kind in Integration.kinds {
            var target = Integration()
            target.kind = kind
            target.resetUnsupportedEffort()
            XCTAssertTrue(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
            target.model = "not valid"
            XCTAssertFalse(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
        }
        let legacy = #"{"name":"Agent","kind":"codex","profile":"work","effort":"high","deep":"xhigh"}"#
        var target = try JSONDecoder().decode(Integration.self, from: Data(legacy.utf8))
        XCTAssertEqual(target.model, "")
        XCTAssertFalse(target.host_choice)
        var route = Route()
        route.addMember("one")
        target.host_choice = true
        XCTAssertTrue(route.delegates("one", to: target))
        route.member_models["one"] = "fixed"
        XCTAssertFalse(route.delegates("one", to: target))
        route.host_choice = true
        route.member_effort["one"] = ["review": "high"]
        let saved = try JSONDecoder().decode(Route.self, from: JSONEncoder().encode(route))
        XCTAssertTrue(saved.delegates("one", to: target))
        XCTAssertEqual(saved.member_models["one"], "fixed")
        XCTAssertEqual(saved.member_effort["one"]?["review"], "high")
        XCTAssertTrue(try JSONDecoder().decode(Integration.self, from: JSONEncoder().encode(target)).host_choice)
        XCTAssertNil(ModelRules.routeIssue(saved, member: "one", integration: target,
                                           choices: [choice("fixed", levels: ["low"])]))
        route.host_choice = false
        XCTAssertNotNil(ModelRules.routeIssue(route, member: "one", integration: target,
                                              choices: [choice("fixed", levels: ["low"])]))
    }

    func testSharedPickerFixtureAndLongIDRoundTrip() throws {
        let fixture = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../../tests/fixtures/model-choices.json")
        let listing = try JSONDecoder().decode(ModelDiscovery.self, from: Data(contentsOf: fixture))
        var target = Integration()
        target.codex_login = true
        target.deep = "xhigh"
        var state = ModelPickerState()
        let lookup = ModelLookup(target: target, session: UUID(), revision: UUID())
        let request = state.begin(lookup, refresh: false)
        state.finish(request, result: .success(listing))
        XCTAssertEqual(state.choices.count, 3)
        XCTAssertEqual(state.choices.prefix(2).map(\.name), ["Same name", "Same name"])
        target.model = "local/other"
        XCTAssertFalse(ModelRules.canSave(target, choice: state.choice(for: target.model), routes: [:], member: nil))
        target.model = try XCTUnwrap(state.choices.last?.id)
        XCTAssertGreaterThan(target.model.count, 90)
        XCTAssertTrue(ModelRules.canSave(target, choice: state.choice(for: target.model), routes: [:], member: nil))
        let reopened = try JSONDecoder().decode(Integration.self, from: JSONEncoder().encode(target))
        XCTAssertEqual(reopened.model, target.model)
    }

    private func choice(_ id: String, source: ModelChoice.Source = .listing, levels: [String] = []) -> ModelChoice {
        ModelChoice(id: id, name: "Same name", source: source, levels: levels)
    }

    private func discovery(_ choices: ModelChoice...) -> ModelDiscovery {
        ModelDiscovery(choices: choices, reason: "")
    }

    func testDecodesChoicesAndLabelsDuplicateNamesWithExactIDsAndSources() throws {
        let data = Data(#"""
        {"choices":[{"id":"vendor/Exact:One","name":"Same name","source":"saved","levels":[]},
                    {"id":"vendor/exact:one","name":"Same name","source":"confirmed","levels":["high"]},
                    {"id":"Example","name":"Example","source":"example","levels":[]}],"reason":"Local list"}
        """#.utf8)
        let reply = try JSONDecoder().decode(ModelDiscovery.self, from: data)
        XCTAssertEqual(reply.reason, "Local list")
        XCTAssertEqual(reply.choices.map(\.id), ["vendor/Exact:One", "vendor/exact:one", "Example"])
        XCTAssertEqual(reply.choices.map { $0.label(savedLocally: false) }, [
            "Same name · vendor/Exact:One · Saved locally",
            "Same name · vendor/exact:one · Confirmed by discovery",
            "Example · Example"
        ])
        XCTAssertEqual(reply.choices.map(\.levels), [[], ["high"], []])
    }

    func testRequestSendsOnlyDiscoveryFieldsIncludingBothLoginFlags() {
        var target = Integration()
        target.profile = "default"
        target.codex_login = true
        target.model = "Never send the draft"
        let session = UUID(), revision = UUID()
        let lookup = ModelLookup(target: target, session: session, revision: revision)
        var state = ModelPickerState()
        let local = state.begin(lookup, refresh: false)
        XCTAssertEqual(Set(local.args.keys), ["kind", "profile", "codex_login", "google_login", "refresh"])
        XCTAssertEqual(local.args["kind"] as? String, "hermes")
        XCTAssertEqual(local.args["profile"] as? String, "default")
        XCTAssertEqual(local.args["codex_login"] as? Bool, true)
        XCTAssertEqual(local.args["google_login"] as? Bool, false)
        XCTAssertEqual(local.args["refresh"] as? Bool, false)

        target.kind = "agy"
        target.codex_login = false
        target.google_login = true
        let google = ModelLookup(target: target, session: session, revision: UUID())
        XCTAssertEqual(state.begin(google, refresh: false).args["google_login"] as? Bool, true)
        let refresh = state.begin(google, refresh: true)
        XCTAssertEqual(refresh.args["refresh"] as? Bool, true)
        XCTAssertEqual(refresh.args["codex_login"] as? Bool, false)
    }

    func testOlderRepliesCannotReplaceNewRequestsEvenWhenReturningToSameContext() {
        var target = Integration()
        let session = UUID()
        let first = ModelLookup(target: target, session: session, revision: UUID())
        var state = ModelPickerState()
        let local = state.begin(first, refresh: false)
        let refresh = state.begin(first, refresh: true)
        state.finish(local, result: .success(discovery(choice("Old"))))
        XCTAssertEqual(state.pending, refresh)
        XCTAssertNil(state.reply)

        target.profile = "test-profile"
        let second = ModelLookup(target: target, session: session, revision: UUID())
        let profileRequest = state.begin(second, refresh: false)
        target.profile = first.profile
        let returning = ModelLookup(target: target, session: session, revision: UUID())
        let newLocal = state.begin(returning, refresh: false)
        state.finish(refresh, result: .success(discovery(choice("Stale refresh"))))
        state.finish(profileRequest, result: .failure(Problem("Stale error")))
        XCTAssertEqual(state.pending, newLocal)
        XCTAssertNil(state.error)
        state.finish(newLocal, result: .success(discovery(choice("Current"))))
        XCTAssertNil(state.pending)
        XCTAssertEqual(state.choices.map(\.id), ["Current"])
    }

    func testRefreshKeepsDraftAndLocalDefaultsAndDoesNotMatchNormalizedIDs() {
        var target = Integration()
        target.model = "SavedModel"
        let session = UUID(), revision = UUID()
        let lookup = ModelLookup(target: target, session: session, revision: revision)
        var state = ModelPickerState()
        let local = state.begin(lookup, refresh: false)
        state.finish(local, result: .success(discovery(choice("SavedModel", source: .saved), choice("LocalOnly", source: .saved))))
        let refresh = state.begin(lookup, refresh: true)
        XCTAssertEqual(target.model, "SavedModel")
        target.model = "Manual:Exact+1"
        XCTAssertEqual(lookup, ModelLookup(target: target, session: session, revision: revision))
        let refreshed = choice("SavedModel", source: .confirmed, levels: ["medium"])
        state.finish(refresh, result: .success(discovery(refreshed, choice("café"), choice("cafe\u{301}"))))
        XCTAssertEqual(target.model, "Manual:Exact+1")
        XCTAssertNil(state.choice(for: target.model))
        XCTAssertNil(state.choice(for: "savedmodel"))
        XCTAssertEqual(state.choices.count, 4)
        XCTAssertEqual(state.choice(for: "cafe\u{301}").map { Data($0.id.utf8) }, Data("cafe\u{301}".utf8))
        XCTAssertEqual(state.choice(for: "SavedModel"), refreshed)
        XCTAssertTrue(state.isSavedLocally("SavedModel"))
        XCTAssertNotNil(state.choice(for: "LocalOnly"))
    }

    func testEmptyAndFailedRefreshStillAllowManualEntry() {
        var target = Integration()
        target.model = "Manual"
        let lookup = ModelLookup(target: target, session: UUID(), revision: UUID())
        var state = ModelPickerState()
        let local = state.begin(lookup, refresh: false)
        state.finish(local, result: .success(ModelDiscovery(choices: [], reason: "No local list")))
        XCTAssertTrue(state.choices.isEmpty)
        XCTAssertEqual(state.reply?.reason, "No local list")
        let refresh = state.begin(lookup, refresh: true)
        state.finish(refresh, result: .failure(Problem("Model list unavailable")))
        XCTAssertNil(state.pending)
        XCTAssertEqual(state.error, "Model list unavailable")
        XCTAssertTrue(ModelRules.canSave(target, choice: state.choice(for: target.model), routes: [:], member: nil))
    }

    func testKnownModelLevelsRejectUnsupportedEffortsInAllThreePhases() {
        var target = Integration()
        target.model = "Exact"
        target.effort = "high"
        target.deep = "high"
        let known = choice("Exact", levels: ["high", "invalid"])
        let levels = ModelRules.allowedLevels(for: target, choice: known)
        XCTAssertEqual(levels, ["high"])
        for phase in Integration.Phase.allCases {
            target.phase_effort = [phase.rawValue: "medium"]
            XCTAssertEqual(ModelRules.unsupportedPhases(for: target, levels: levels), [phase])
            XCTAssertFalse(ModelRules.canSave(target, choice: known, routes: [:], member: nil))
        }
        target.phase_effort = ["implement": "high", "investigate": "high", "review": "high"]
        XCTAssertTrue(ModelRules.canSave(target, choice: known, routes: [:], member: nil))
        target.effort = "low"
        target.deep = "max"
        XCTAssertTrue(ModelRules.unsupportedPhases(for: target, levels: levels).isEmpty)
        XCTAssertFalse(ModelRules.canSave(target, choice: known, routes: [:], member: nil), "Validate masked fallbacks too")

        XCTAssertTrue(ModelRules.canSave(target, choice: choice("Exact"), routes: [:], member: nil), "Unknown levels use client rules")
        target.model = "exact"
        XCTAssertTrue(ModelRules.canSave(target, choice: known, routes: [:], member: nil), "Old model metadata cannot constrain another ID")
    }

    func testRouteOverridesBlockIntegrationSaveWithoutChangingTheRoute() {
        var target = Integration()
        target.model = "Exact"
        target.deep = "high"
        var route = Route()
        route.enabled = false
        route.members = ["worker", "another"]
        route.member_effort = ["worker": ["implement": "low", "investigate": "medium", "review": "max"],
                               "another": ["review": "max"]]
        let known = choice(target.model, levels: ["high"])
        let routes = ["disabled": route]
        XCTAssertEqual(ModelRules.unsupportedRouteEfforts(in: routes, member: "worker", levels: ["high"]), [
            "$disabled · Implementation: low", "$disabled · Investigation: medium", "$disabled · Review: max"
        ])
        XCTAssertFalse(ModelRules.canSave(target, choice: known, routes: routes, member: "worker"))
        XCTAssertTrue(ModelRules.canSave(target, choice: known, routes: routes, member: "not-a-member"))
        route.member_effort["worker"] = ["review": "high"]
        XCTAssertTrue(ModelRules.canSave(target, choice: known, routes: ["disabled": route], member: "worker"))
        XCTAssertEqual(route.member_effort["another"], ["review": "max"])
    }

    func testProviderRulesAndLiteralProfileAndModelIDs() {
        XCTAssertTrue(ModelRules.profileIsValid("default"))
        XCTAssertTrue(ModelRules.profileIsValid("named-profile"))
        XCTAssertFalse(ModelRules.profileIsValid("../default"))
        XCTAssertFalse(ModelRules.profileIsValid("default\n"))
        var target = Integration()
        target.kind = "opencode"
        for id in ["provider/Exact:1+test", "provider/vendor/Exact-2"] {
            target.model = id
            XCTAssertNil(ModelRules.modelIssue(target))
        }
        for id in [" provider/Exact", "provider//Exact", "provider/Exact\n", "/Exact", "Exact", "zai/Exact", "zai-coding-plan/Exact"] {
            target.model = id
            XCTAssertNotNil(ModelRules.modelIssue(target), id)
        }
        target.model = "provider/Exact"
        XCTAssertEqual(ModelRules.allowedLevels(for: target, choice: choice(target.model, levels: ["high"])), ["default", "high"])
        target.kind = "zai"
        target.effort = "default"
        target.deep = "default"
        XCTAssertNotNil(ModelRules.modelIssue(target))
        for provider in ["zai", "zai-coding-plan"] {
            target.model = "\(provider)/Exact"
            let known = choice(target.model, levels: ["high"])
            XCTAssertTrue(ModelRules.canSave(target, choice: known, routes: [:], member: nil))
            XCTAssertEqual(ModelRules.allowedLevels(for: target, choice: known), ["default"])
        }
        target.kind = "hermes"
        target.codex_login = true
        target.model = "Exact"
        XCTAssertEqual(ModelRules.allowedLevels(for: target, choice: choice(target.model, levels: ["max", "xhigh"])), ["xhigh"])
        target.effort = "high"
        target.deep = "xhigh"
        XCTAssertTrue(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
        target.google_login = true
        XCTAssertFalse(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
        target.kind = "agy"
        target.codex_login = false
        XCTAssertTrue(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
        target.kind = "codex"
        XCTAssertFalse(ModelRules.canSave(target, choice: nil, routes: [:], member: nil))
    }

    func testCacheRefreshDropsRemovedModelsAndOldLevels() {
        let lookup = ModelLookup(target: Integration(), session: UUID(), revision: UUID())
        var state = ModelPickerState()
        let local = state.begin(lookup, refresh: false)
        state.finish(local, result: .success(ModelDiscovery(
            choices: [choice("old"), choice("same", levels: ["low"])], reason: "", cache: "fresh")))
        let refresh = state.begin(lookup, refresh: true)
        state.finish(refresh, result: .success(ModelDiscovery(
            choices: [choice("same")], reason: "Timeout", cache: "expired")))
        XCTAssertNil(state.choice(for: "old"))
        XCTAssertEqual(state.choice(for: "same")?.levels, [])
    }
}
