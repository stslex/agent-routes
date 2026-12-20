"""Preview advice is bounded by the policy and never feeds back into the plan."""

from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import config, coordinator, jobs, models, server
from agent_routes import coordination as co


class AdviceTest(CoordinationFixture):
    def test_risk_does_not_change_manual_or_required_review(self):
        co.approve(self.project, self.policy)
        self.args.update(
            node=self.node.model_copy(update={"writes": ["permissions.py"]}),
            tasks=[jobs.Task(goal="private task", paths=["permissions.py"])],
            phase="implement",
        )
        plan = server.routes_preview(**self.args)
        self.assertTrue(plan["recommendation"]["reasons"])
        self.assertFalse(plan["recommendation"]["effort"])
        self.assertFalse(plan["follow_up"])
        self.assertEqual(plan["workers"][0]["requested"], "inherit")
        self.settings.routes["team"].review_policy = "always"
        config.save(self.settings)
        co.approve(self.project, self.policy)
        plan = server.routes_preview(**self.args)
        self.assertEqual(len(plan["follow_up"]), 2)
        self.assertIn("mandatory", plan["recommendation"]["review"])

    def test_coverage_advice_only_suggests_selectable_levels(self):
        self.policy.targets["one"] = self.policy.targets["one"].model_copy(
            update={"mode": "choose", "levels": ["low", "high", "medium"]}
        )
        self.node.effort = "low"
        co.approve(self.project, self.policy)
        capabilities = ({"levels": ["low", "high", "max"]}, "fresh", "listed")
        with patch.object(models, "evidence", return_value=capabilities):
            before = server.routes_preview(**self.args)
            coordinator.local(
                self.project,
                "define",
                {
                    "workflow": "first",
                    "requirements": {
                        "intent": "Check access",
                        "criteria": [{"id": "grants", "text": "Deny access"}],
                    },
                },
            )
            plan = server.routes_preview(**self.args)
        self.assertEqual(before["preview_id"], plan["preview_id"])
        self.assertFalse(before["recommendation"]["reasons"])
        self.assertIn("coverage", plan["recommendation"]["reasons"][0])
        self.assertEqual(plan["recommendation"]["effort"], {"one": ["low", "high"]})
        self.assertEqual(plan["workers"][0]["computed"], "low")
