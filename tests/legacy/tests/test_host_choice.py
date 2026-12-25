"""Exercise delegation through the same preview, grant and dispatch paths as MCP."""

from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    config,
    coordination,
    coordinator,
    jobs,
    models,
    panel,
    permissions,
    process,
    server,
)


class HostChoiceTest(CoordinationFixture):
    def setUp(self):
        super().setUp()
        self.target = self.settings.targets["one"]
        self.route = self.settings.routes["team"]
        self.ordinary = {k: v for k, v in self.args.items() if k != "node"}
        self.choice = {"one": {"model": "fixture-two", "effort": "medium"}}
        self.enterContext(patch.object(models, "discover", return_value={"choices": [], "reason": ""}))

    def test_blank_all_clients_no_implicit_model_or_grant(self):
        for kind in ("codex", "hermes", "agy", "opencode", "zai"):
            empty = config.Target(name="Later", kind=kind)
            self.assertEqual(empty.model, "")
            self.assertNotIn("host_choice", empty.model_dump())
            self.assertTrue(permissions.resolve("one", empty).denied)
            with self.assertRaises(ValueError):
                empty.with_model("bad model")
        self.target.model = ""
        config.save(self.settings)
        self.assertNotIn("", [c["id"] for c in models.catalog(config.load())["one"]["choices"]])
        self.assertNotIn("one", permissions.recipients(self.settings, self.project))
        self.assertFalse(server.routes_preview(**self.ordinary)["allowed"])
        with self.assertRaisesRegex(ValueError, "Choose a model"):
            jobs.plan(self.settings, self.project, "team", "investigate", self.args["tasks"], members=["one"])
        self.route.member_models = {"one": "pinned"}
        config.save(self.settings)
        self.assertEqual(server.routes_preview(**self.ordinary)["workers"][0]["model"], "pinned")
        self.assertEqual(self.target.with_model("a").with_model("b").grant_id("one"), "one@b")
        self.assertEqual(config.load().targets["one"].model, "")

    def test_choose_only_when_enabled_and_only_for_assigned_members(self):
        self.assertFalse(server.routes_preview(**self.ordinary, choices=self.choice)["allowed"])
        self.target.host_choice = True
        config.save(self.settings)
        self.assertNotIn("host_options", server.routes_list("/unregistered"))
        self.assertIn("fixture-two", server.routes_list(self.project)["host_options"]["one"])
        prompt = server.routes_preview(**self.ordinary)
        self.assertFalse(prompt["allowed"])
        self.assertEqual(prompt["host_options"]["choices"], ["one"])
        self.assertEqual(prompt["host_options"]["review_choices"], [])
        self.assertNotIn("max", prompt["host_options"]["models"]["one"]["fixture-one"])
        for bad in ({"two": self.choice["one"]}, {"one": {"model": "unknown", "effort": "high"}},
                    {"one": {"model": "fixture-one", "effort": "max"}}):
            self.assertFalse(server.routes_preview(**self.ordinary, choices=bad)["allowed"])
        self.route.member_models = {"one": "fixed"}
        config.save(self.settings)
        plan = server.routes_preview(**self.ordinary)
        self.assertTrue(plan["allowed"], plan)
        self.assertEqual(plan["workers"][0]["model"], "fixed")
        self.assertFalse(server.routes_preview(**self.ordinary, choices=self.choice)["allowed"])

    def test_route_override_dispatch_and_preview_binding(self):
        self.route.member_models = {"one": "dormant"}
        self.route.member_effort = {"one": {"investigate": "high"}}
        self.route.host_choice = True
        config.save(self.settings)
        plan = server.routes_preview(**self.ordinary, choices=self.choice)
        self.assertTrue(plan["allowed"], plan)
        self.assertEqual(plan["workers"][0]["effort"], "medium")
        with self.assertRaisesRegex(Exception, "preview_id"):
            server.routes_start(**self.ordinary, choices=self.choice)
        other = {"one": {"model": "fixture-two", "effort": "high"}}
        with self.assertRaisesRegex(Exception, "Plan changed"):
            server.routes_start(**self.ordinary, choices=other, preview_id=plan["preview_id"])
        handle = server.routes_start(**self.ordinary, choices=self.choice, preview_id=plan["preview_id"])
        done = self.work(handle)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(self.started, ["fixture-two"])
        self.assertEqual(done["effort"], "medium")
        self.assertEqual(config.load(), self.settings)
        self.route.host_choice = False
        config.save(self.settings)
        manual = server.routes_preview(**self.ordinary)["workers"][0]
        self.assertEqual((manual["model"], manual["effort"]), ("dormant", "high"))

    def test_restricted_variants_and_revoked_grant_during_queue(self):
        self.target.model = ""
        self.target.host_choice = True
        recipient = permissions.resolve("one", self.target.with_model("fixture-two"))
        policy = config.ProjectPolicy(hosts=["codex"], workers={"one": recipient.fingerprint})
        self.settings.policies[self.project] = policy
        config.save(self.settings)
        self.assertFalse(server.routes_preview(**self.ordinary, choices=self.choice)["allowed"])
        policy.workers["one@fixture-two"] = recipient.fingerprint
        config.save(self.settings)
        plan = server.routes_preview(**self.ordinary, choices=self.choice)
        self.assertTrue(plan["allowed"], plan)
        handle = server.routes_start(**self.ordinary, choices=self.choice, preview_id=plan["preview_id"])
        policy.workers.clear()
        config.save(self.settings)
        self.assertEqual(self.work(handle)["state"], "failed")
        self.assertFalse(self.started)

    def test_mandatory_review_choices_are_separate_and_bound(self):
        self.route.host_choice = True
        self.route.review_policy = "always"
        config.save(self.settings)
        args = {**self.ordinary, "phase": "implement", "tasks": [jobs.Task(goal="private task", paths=["tracked"])],
                "choices": self.choice}
        self.assertFalse(server.routes_preview(**args)["allowed"])
        review = {"one": {"model": "fixture-one", "effort": "high"},
                  "two": {"model": "fixture-two", "effort": "low"}}
        plan = server.routes_preview(**args, review_choices=review)
        self.assertTrue(plan["allowed"], plan)
        self.assertEqual(plan["workers"][0]["model"], "fixture-two")
        self.assertEqual([(r["model"], r["effort"]) for r in plan["follow_up"]["reviewers"]],
                         [("fixture-one", "high"), ("fixture-two", "low")])
        with self.assertRaisesRegex(Exception, "Plan changed"):
            server.routes_start(**args, review_choices={**review, **self.choice}, preview_id=plan["preview_id"])
        handle = server.routes_start(**args, review_choices=review, preview_id=plan["preview_id"])
        self.assertEqual(self.work(handle)["state"], "done")

    def test_unbound_codex_budget_group_remains_visible_without_grant(self):
        self.target.model = ""
        self.target.host_choice = True
        config.save(self.settings)
        config.write_json(self.home / "auth.json", {"tokens": {"account_id": "test", "access_token": "fixture"}})
        self.assertEqual(coordinator.local(self.project, "catalog", {})["integrations"][0]["budget"],
                         "ChatGPT account")
        self.assertFalse(permissions.resolve("one", self.target).fingerprint)

    def test_activation_upgrades_owned_skill_only(self):
        skill = self.home / ".agents/skills/team/SKILL.md"
        config.atomic(skill, config._skill_text("team", choices=False))
        self.route.host_choice = True
        config.save_catalog(self.settings, config.load())
        self.assertIn("host_options", skill.read_text())
        config.atomic(skill, skill.read_text() + "personal note")
        self.route.host_choice = False
        with self.assertRaisesRegex(ValueError, "edited"):
            config.save_catalog(self.settings, config.load())
        self.assertTrue(skill.read_text().endswith("personal note"))

    def test_fresh_listing_constrains_decisions(self):
        self.route.host_choice = True
        config.save(self.settings)
        listed = {"choices": [{"source": "listing", "id": "fixture-two", "levels": ["high"]}],
                  "cache": "fresh", "reason": ""}
        with patch.object(models, "discover", return_value=listed):
            plan = server.routes_preview(**self.ordinary, choices=self.choice)
            self.assertFalse(plan["allowed"])
            self.assertEqual(plan["host_options"]["models"], {"one": {"fixture-two": ["high"]}})

    def test_workflow_consent_and_explicit_choice(self):
        self.enterContext(patch.object(models, "evidence", return_value=(
            {"levels": ["medium", "high"]}, "fresh", "listed"
        )))
        self.target.host_choice = True
        config.save(self.settings)
        self.policy.routes = ["team"]
        step = process.Step(id=self.node.task_id, phase="investigate", owners=["route"],
                            alternatives=["one"], outcome=self.node.outcome, acceptance=self.node.acceptance)
        graph = process.Graph(version=1, id="plan", nodes=[step])
        process.save(self.project, graph, {})
        self.policy.graph = graph.id
        labels = {}
        coordination.seal(self.settings, self.project, self.policy, labels=labels)
        self.assertEqual(set(labels), {"one", "one@fixture-two"})
        coordination.approve(self.project, self.policy)
        caps = server.routes_capabilities(self.project, "investigate")["destinations"]
        self.assertTrue(all(d["host_choice"] and "medium" in d["selectable"] for d in caps))
        dry = server.routes_check_plan(self.project, graph, {step.id: "one"}, [])
        self.assertIn("fixture-two", dry["nodes"][0]["host_options"]["one"])
        with self.assertRaisesRegex(ValueError, "Choose models"):
            self.preview()
        self.node.models = {"one": "fixture-two"}
        self.node.effort = "medium"
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["fixture-two"])
        self.settings.targets["two"].model = "new-model"
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "consent"):
            self.preview()

    def test_expired_evidence_cannot_enable_host_effort_in_approved_workflow(self):
        self.target.host_choice = True
        config.save(self.settings)
        coordination.approve(self.project, self.policy)
        self.node.models = {"one": "fixture-one"}
        self.node.effort = "xhigh"
        with patch.object(models, "evidence", return_value=({}, "expired", "unknown")):
            cap = server.routes_capabilities(self.project, "investigate")
            self.assertEqual(cap["destinations"][0]["selectable"], [])
            with self.assertRaisesRegex(ValueError, "verified"):
                self.preview()

    def test_missing_followup_grant_is_advisory_for_current_assignment(self):
        self.route.review_policy = "always"
        self.settings.targets["two"].host_choice = True
        fingerprint = permissions.resolve("one", self.target).fingerprint
        self.settings.policies[self.project] = config.ProjectPolicy(hosts=["codex"], workers={"one": fingerprint})
        config.save(self.settings)
        args = {**self.ordinary, "phase": "implement", "tasks": [jobs.Task(goal="private task", paths=["tracked"])]}
        plan = server.routes_preview(**args)
        self.assertTrue(plan["allowed"], plan)
        review = plan["follow_up"]["reviewers"][1]
        self.assertTrue(review["blocked"])
        self.assertIsNone(review["model"])
        self.assertIsNone(review["effort"])
        handle = server.routes_start(**args, preview_id=plan["preview_id"])
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["fixture-one"])

    def test_desktop_rechecks_recipient_fingerprints_before_advertising_candidates(self):
        self.target.host_choice = True
        policy = config.ProjectPolicy(hosts=["codex"], workers={"one": "f" * 64})
        self.settings.policies[self.project] = policy
        config.save(self.settings)
        args = self.project, "team", "codex", "investigate"
        self.assertFalse(panel.preview(*args, members=["one"])["pending"])
        policy.workers["one"] = permissions.resolve("one", self.target).fingerprint
        config.save(self.settings)
        self.assertTrue(panel.preview(*args, members=["one"])["pending"])
        self.assertFalse(panel.preview(*args)["pending"])  # Unapproved manual sibling.

    def test_managed_follow_up_reuses_reserved_model_and_effort(self):
        self.enterContext(patch.object(models, "evidence", return_value=(
            {"levels": ["medium", "high"]}, "fresh", "listed"
        )))
        self.route.host_choice = True
        self.route.review_policy = "always"
        config.save(self.settings)
        self.policy.calls = 6
        coordination.approve(self.project, self.policy)
        review_models = {"one": "fixture-two", "two": "fixture-one"}
        levels = {"one": "medium", "two": "high"}
        self.args.update(node=self.node.model_copy(update={
            "writes": ["tracked"], "models": {"one": "fixture-one"}, "effort": "high",
            "review_models": review_models, "review_efforts": levels,
        }), phase="implement", tasks=[jobs.Task(goal="private task", paths=["tracked"])])
        plan = server.routes_preview(**self.args)
        self.assertEqual([(w["model"], w["computed"]) for w in plan["follow_up"]],
                         [("fixture-two", "medium"), ("fixture-one", "high")])
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.file.write_text("after\n")
        server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
        review = self.node.model_copy(update={
            "task_id": "check", "reviews": "research", "requires": ["research"],
            "models": {**review_models, "one": "fixture-one"}, "review_efforts": levels,
        })
        self.args.update(node=review, phase="review", members=None, tasks=[jobs.Task(goal="private task")])
        with self.assertRaisesRegex(ValueError, "mandatory review"):
            self.preview()
        review.models = review_models
        self.assertEqual(self.work(self.start(key="review"))["state"], "done")

    def test_host_selected_members_assign_in_call_order(self):
        self.route.host_choice = True
        config.save(self.settings)
        assignments = {"two": {"model": "fixture-one", "effort": "high"}, **self.choice}
        tasks = [jobs.Task(goal="first", paths=["tracked"]), jobs.Task(goal="second", paths=["new"])]
        plan = server.routes_preview("team", self.project, "implement", tasks,
                                     members=["two", "one"], choices=assignments)
        self.assertTrue(plan["allowed"], plan)
        self.assertEqual([(w["integration"], w["model"], w["effort"], w["paths"]) for w in plan["workers"]],
                         [("two", "fixture-one", "high", ["tracked"]), ("one", "fixture-two", "medium", ["new"])])

    def test_managed_pins_and_fixed_effort_take_precedence(self):
        self.route.host_choice = True
        self.policy.targets["one"].mode = "fixed"
        self.policy.targets["one"].levels = ["low"]
        config.save(self.settings)
        coordination.approve(self.project, self.policy)
        self.node.models = {"one": "fixture-two"}
        self.node.effort = "high"
        with self.assertRaisesRegex(ValueError, "fixed"):
            self.preview()
        self.node.effort = None
        self.assertEqual(server.routes_preview(**self.args)["workers"][0]["computed"], "low")
        self.policy.targets["one"].model = "pinned"
        coordination.approve(self.project, self.policy)
        with self.assertRaisesRegex(ValueError, "Choose models"):
            self.preview()
        self.node.models = {}
        self.assertEqual(server.routes_preview(**self.args)["workers"][0]["model"], "pinned")
