"""Local manual successor, receipt replay and full-team acceptance."""

import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_integration import CASES, CRITERION, ORIGINAL, SettingsFixture, src

from agent_routes import coordinator, jobs, ownership, panel, server


class ReplacementTest(SettingsFixture):
    def begin(self, calls=8):
        self.initial(calls=calls)
        self.old = {"task": "research", "handle": self.impl["id"], "generation": 1}
        self.path.write_text(CASES["E"])
        self.assertEqual(self.delivery()["criterion"]["reason"], "integration_required")

    def bridge(self, mode="open", **data):
        return json.loads(
            panel.Session().handle(
                {
                    "action": "coordinate",
                    "operation": "delivery-panel",
                    "project": self.r.project,
                    "payload": json.dumps({"mode": mode, "workflow": "first", **data}),
                }
            )
        )

    def preview(self):
        return self.r.local("preview-replacement", **self.old)

    def commit(self, proof):
        return self.r.local("accept-replacement", **self.old, proof=proof)

    def test_manual_generation_and_restart(self):
        self.begin()
        r = self.r
        self.verify()
        before = self.cli("delivery")
        self.assertEqual(before["criteria"][0]["evidence"][0]["status"], "passed")
        plan = self.cli("preview-replacement", **self.old)
        self.assertEqual(plan["paths"], ["Settings.kt"])
        self.assertEqual(
            (plan["calls_used"], plan["calls_required"], plan["calls_limit"]), (4, 3, 8)
        )
        for value in [
            "setEnabled(false)",
            "setEnabled(true)",
            "setEnabled(isAllowed())",
            "check #1",
            "unit@default",
            "setting",
            self.old["handle"],
        ]:
            self.assertIn(value, plan["detail"])
        self.assertEqual(self.cli("delivery")["proof"], before["proof"])
        payload = dict(self.old, proof=plan["proof"])
        new = self.cli("accept-replacement", **payload)
        self.assertEqual(self.cli("accept-replacement", **payload), new)
        self.assertEqual(
            (new["generation"], new["origin"], new["state"]), (2, "manual", "accepted")
        )
        rows = server.routes_workflow(r.project)["attempts"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            rows[2]["previous"], {"handle": self.impl["id"], "generation": 1}
        )
        self.assertTrue(rows[2]["review_due"])
        self.assertEqual(rows[2]["workers"], [])
        self.assertEqual(rows[2]["follow_up"], rows[0]["follow_up"])
        self.assertEqual(rows[2]["inputs"]["base"], rows[0]["inputs"]["base"])
        self.assertEqual(len(r.started), 4)
        after = self.cli("delivery")
        self.assertEqual(after["criteria"][0]["reason"], "attempt_changed")
        self.assertIn("implementation_changed", after["groups"][0]["reasons"])
        self.assertNotIn(
            "isAllowed()",
            json.dumps([rows, self.delivery(), ownership.load(r.project)]),
        )
        with self.assertRaisesRegex(ValueError, "Evidence changed"):
            self.cli("decision", proof=before["proof"], action="accept")
        with self.assertRaisesRegex(ValueError, "mandatory review"):
            server.routes_preview(**self.later)
        with self.assertRaisesRegex(ValueError, "Superseded"):
            self.preview()
        self.verify()
        self.assertEqual(self.delivery()["criterion"]["reason"], "review_required")
        self.cli("renew-review", handle=self.first["id"], generation=1)
        plan = server.routes_preview(**r.args)
        self.assertEqual(plan["calls_used"], 4)
        self.assertEqual(plan["workers"], rows[0]["follow_up"])
        self.assertEqual(plan["implementation"]["handle"], new["id"])
        second = r.review_attempt("second")
        self.assertEqual(self.delivery()["groups"][0]["valid"], 3)
        self.decide(second)
        self.assertEqual(self.delivery()["criterion"]["reason"], "host_decision")
        self.assertEqual(
            self.cli(
                "decision",
                proof=self.cli("delivery")["proof"],
                action="accept",
                criterion="setting",
            )["status"],
            "confirmed",
        )
        self.dependent()
        self.assertEqual(len(r.started), 8)
        self.assertEqual(self.path.read_text(), CASES["E"])
        self.assertEqual(self.artifact.read_bytes(), self.raw)
        self.assertEqual(self.cli("accept-replacement", **payload), new)
        self.path.write_text(CASES["A"])
        self.assertEqual(self.delivery()["criterion"]["reason"], "integration_required")

    def test_reject_stale_noop_and_unrelated(self):
        self.begin()
        proof = self.preview()["proof"]
        self.path.write_text(src("different()", "true"))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.commit(proof)
        for text in [ORIGINAL, *[CASES[k] for k in "ABCDFG"], CASES["alternate"]]:
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                self.preview()
        self.path.write_text(CASES["E"])
        self.r.file.write_text("outside")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.commit(proof)
        self.assertEqual(self.preview()["paths"], ["Settings.kt"])
        for bad in [{"workflow": "other"}, {"task": "other"}, {"generation": 2}]:
            with self.assertRaises(ValueError):
                coordinator.local(
                    self.r.project,
                    "accept-replacement",
                    dict(self.old, workflow="first", proof=proof) | bad,
                )
        self.r.local("pause")
        with self.assertRaisesRegex(ValueError, "paused"):
            self.commit(proof)
        self.assertEqual(len(ownership.load(self.r.project)["attempts"]), 2)

    def test_another_owner_blocks_confirmation(self):
        self.begin()
        proof = self.preview()["proof"]
        r = self.r
        args = dict(
            r.args,
            phase="implement",
            members=["one"],
            node=r.build.model_copy(update={"workflow_id": "other"}),
            tasks=[jobs.Task(goal="private task", paths=["Settings.kt"])],
        )
        plan = server.routes_preview(**args)
        server.routes_start(**args, preview_id=plan["preview_id"], request_id="other")
        with self.assertRaisesRegex(ValueError, "overlapping writes"):
            self.commit(proof)
        self.assertEqual(len(r.started), 4)

    def test_unstarted_required_review_consumes_budget(self):
        def extra(graph):
            graph.nodes.append(
                graph.nodes[1].model_copy(
                    update={
                        "id": "additional",
                        "requires": ["research", "check"],
                        "outcome": "Extra review",
                    }
                )
            )

        h = self.r.implementation(
            calls=7, criteria=[CRITERION], name=self.path.name, configure=extra
        )
        self.old = {"task": "research", "handle": h["id"], "generation": 1}
        self.decide(self.r.review_attempt())
        self.assertEqual(len(self.r.started), 4)
        self.path.write_text(CASES["E"])
        with self.assertRaisesRegex(ValueError, "call limit"):
            self.preview()

    def test_active_transitive_owner(self):
        def indirect(graph):
            graph.nodes[2].requires = ["check"]
            self.r.later.requires = ["check"]

        self.initial(configure=indirect)
        self.old = {"task": "research", "handle": self.impl["id"], "generation": 1}
        plan = server.routes_preview(**self.later)
        h = server.routes_start(
            **self.later, request_id="later", preview_id=plan["preview_id"]
        )
        self.assertEqual(self.r.work(h)["state"], "done")
        self.path.write_text(CASES["E"])
        with self.assertRaisesRegex(ValueError, "active dependent"):
            self.preview()

    def test_limit_before_confirmation(self):
        self.begin(6)
        with self.assertRaisesRegex(ValueError, "call limit"):
            self.preview()
        self.assertEqual(len(ownership.load(self.r.project)["attempts"]), 2)
        self.assertEqual(len(self.r.started), 4)

    def test_fault_and_parallel_acceptance(self):
        self.begin()
        proof = self.preview()["proof"]
        journal = ownership.load(self.r.project)
        folder = ownership.folder(self.r.project) / "images"
        files = set(folder.iterdir())
        with (
            patch.object(ownership, "save", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            self.commit(proof)
        self.assertEqual(ownership.load(self.r.project), journal)
        self.assertEqual(set(folder.iterdir()), files)
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(self.commit, [proof, proof])
        self.assertEqual(first, second)
        self.assertEqual(len(ownership.load(self.r.project)["attempts"]), 3)
        self.assertEqual(self.path.read_text(), CASES["E"])

    def test_panel_and_active_review(self):
        self.initial()
        self.old = {"task": "research", "handle": self.impl["id"], "generation": 1}
        self.path.write_text(CASES["C"])
        self.authorize(False)
        review = self.r.start(key="next")
        self.path.write_text(CASES["E"])
        with self.assertRaisesRegex(ValueError, "active dependent"):
            self.preview()
        self.assertEqual(self.r.work(review)["state"], "failed")
        model = self.bridge()
        self.assertEqual(model["replacements"], [self.old])
        plan = self.bridge("preview-replacement", **self.old)["replacement"]
        result = self.bridge(
            "accept-replacement", **self.old, replacementProof=plan["proof"]
        )
        self.assertFalse(result["replacements"])
        self.assertIsNone(result["replacement"])
        self.assertIn("blocked", result["title"])
        self.assertEqual(self.path.read_text(), CASES["E"])
        self.assertEqual(len(self.r.started), 4)
