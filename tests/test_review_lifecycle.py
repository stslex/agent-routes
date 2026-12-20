"""Cross-process review, acceptance and integration regressions on a real Git tree."""

import json
import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from unittest.mock import patch

import test_delivery

from agent_routes import config, history, jobs, ownership, server
from agent_routes import coordination as co

API = {"id": "api", "text": "API works", "tasks": ["research"], "reviews": ["check"]}
UNIT = dict(API, checks=[{"name": "unit"}])


class ReviewLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.r = r = test_delivery.DeliveryTest()
        self.addCleanup(r.doCleanups)
        r.setUp()
        config.CONFIG = r.home / "agent-routes/config.json"
        history.RUNS = r.home / "agent-routes/runs"
        self.edit = r.file.parent / "followup"

    def cli(self, op, **data):
        r = self.r
        home = str(r.home)
        env = dict(
            os.environ,
            HOME=home,
            CODEX_HOME=home,
            XDG_CONFIG_HOME=home,
            XDG_STATE_HOME=home,
        )
        cmd = [
            sys.executable,
            "-m",
            "agent_routes",
            "coordinate",
            op,
            "--project",
            r.project,
            "--workflow",
            "first",
            "--json",
            json.dumps(data),
        ]
        return json.loads(subprocess.check_output(cmd, env=env))

    def manual(self, criteria):
        r = self.r
        config.save(r.settings)
        co.approve(r.project, r.policy)
        r.define(criteria)
        r.args.update(
            node=r.node.model_copy(update={"owner": "self"}),
            route="coordinator",
            members=None,
        )
        h = r.start()
        for state in ("ready", "accepted"):
            server.routes_decide(r.project, h["id"], 1, "self", state)
        self.edit.write_text("A")
        r.args.update(
            node=r.node.model_copy(
                update={
                    "task_id": "check",
                    "requires": ["research"],
                    "reviews": "research",
                    "outcome": "Review public API",
                }
            ),
            phase="review",
            route="team",
        )
        return h

    def decide(self, h, state="accepted"):
        return server.routes_decide(
            self.r.project, h["id"], h["generation"], "route", state
        )

    def accept(self, **args):
        return self.r.local(
            "decision", proof=self.r.local("delivery")["proof"], action="accept", **args
        )

    def renew(self, h):
        return self.r.local("renew-review", handle=h["id"], generation=h["generation"])

    def later(self):
        return dict(
            self.r.args, phase="investigate", node=self.r.later, members=["one"]
        )

    def rollback(self):
        self.r.file.write_text("before\n")
        self.edit.write_text("unrelated")

    def test_missing_and_invalid_twenty_first_report(self):
        r = self.r
        r.implementation()
        h = r.review_attempt()
        path = history.directory(h["id"], 3) / "result.json"
        path.rename(path.with_suffix(".saved"))
        finding = {
            "severity": "high",
            "path": "tracked",
            "line": 1,
            "risk": "loss",
            "evidence": "missing",
            "reproduction": "run",
        }
        for issue in ("missing_report", "invalid_report"):
            if issue == "invalid_report":
                config.write_json(path, {"report": json.dumps([finding] * 20 + [{}])})
            group = r.local("delivery")["groups"][0]
            self.assertEqual((group["completed"], group["valid"]), (3, 2))
            self.assertIn(issue, group["reasons"])
            with self.assertRaises(ValueError):
                self.decide(h)
        self.decide(h, "rejected")
        r.local("retry", handle=h["id"], generation=1)
        second = r.review_attempt("corrected")
        group = r.local("delivery")["groups"][0]
        self.assertEqual((group["valid"], group["acceptance"]), (3, "awaiting_host"))
        self.decide(second)

    def test_removed_executable_bit_is_not_integrated(self):
        r = self.r
        original = r.fake

        @asynccontextmanager
        async def change_mode(job, target, level, editable, emit, **kwargs):
            async with original(job, target, level, editable, emit, **kwargs) as proc:
                if editable:
                    path = job / "workspace/tracked"
                    path.write_text("before\n")
                    path.chmod(0o755)
                yield proc

        with patch.object(jobs.sandbox, "launch", change_mode):
            impl = r.implementation(criteria=[UNIT])
        patch_bytes = (history.directory(impl["id"], 1) / "changes.patch").read_bytes()
        self.assertIn(b"new mode 100755", patch_bytes)
        h = r.review_attempt()
        self.decide(h)
        r.file.chmod(0o644)
        self.edit.write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "integrat"):
            self.renew(h)

    def test_green_check_needs_new_required_review(self):
        r = self.r
        r.implementation(calls=9, criteria=[UNIT])
        r.verify("pass")
        h = r.review_attempt()
        self.decide(h)
        self.assertEqual(self.accept()["status"], "confirmed")
        self.edit.write_text("B")
        self.assertEqual(r.verify("pass")["state"], "passed")
        self.assertEqual(
            r.local("delivery")["criteria"][0]["reason"], "review_required"
        )
        with self.assertRaises(ValueError):
            self.accept(criterion="api")
        with self.assertRaises(ValueError):
            server.routes_preview(**self.later())
        self.renew(h)
        self.decide(r.review_attempt("B"))
        self.assertEqual(r.local("delivery")["criteria"][0]["reason"], "host_decision")
        self.assertEqual(self.accept()["status"], "confirmed")

    def test_manual_renew_checks_mapping_and_consent(self):
        r = self.r
        self.manual([API])
        h = r.review_attempt()
        self.decide(h)
        self.edit.write_text("B")
        self.renew(h)
        preview = r.preview()
        r.define([dict(API, required=False)])
        with self.assertRaises(ValueError):
            r.preview()
        with self.assertRaises(server.ToolError):
            r.start(preview, "B")
        r.local("pause")
        with self.assertRaises(ValueError):
            self.renew(h)
        r.local("resume")
        r.local("revoke")
        co.approve(r.project, r.policy)
        with self.assertRaises(ValueError):
            self.renew(h)
        self.assertEqual(len(r.started), 2)

    def test_removed_implementation_after_rejection(self):
        r = self.r
        r.implementation(criteria=[UNIT])
        h = r.review_attempt()
        self.decide(h, "rejected")
        r.local("retry", handle=h["id"], generation=1)
        self.rollback()
        with self.assertRaisesRegex(ValueError, "integrat"):
            r.preview()

    def test_removed_implementation_after_acceptance(self):
        r = self.r
        r.implementation(criteria=[UNIT])
        h = r.review_attempt()
        self.decide(h)
        self.rollback()
        self.assertEqual(r.verify("pass")["state"], "passed")
        with self.assertRaisesRegex(ValueError, "integrat"):
            self.renew(h)
        with self.assertRaises(ValueError):
            r.preview()
        with self.assertRaises(ValueError):
            self.accept(criterion="api")
        with self.assertRaises(ValueError):
            server.routes_preview(**self.later())
        self.assertIn(
            "integration_required", r.local("delivery")["groups"][0]["reasons"]
        )

    def test_rollback_between_preview_and_dispatch(self):
        r = self.r
        r.implementation()
        first = r.review_attempt()
        self.decide(first)
        self.edit.write_text("B")
        self.renew(first)
        preview = r.preview()
        self.rollback()
        with self.assertRaisesRegex(server.ToolError, "integrat"):
            r.start(preview, "B")
        self.assertEqual(len(ownership.load(r.project)["attempts"]), 2)
        r.file.write_text("after\n")
        self.renew(first)
        second = r.start(key="second")
        self.rollback()
        self.assertNotEqual(r.work(second)["state"], "done")
        self.assertEqual(len(r.started), 4)

    def test_patch_anchor_at_review_acceptance_and_dependency(self):
        r = self.r
        impl = r.implementation(calls=10, criteria=[UNIT])
        r.verify("pass")
        h = r.review_attempt()
        folder = history.directory(impl["id"], 1)
        patch = folder / "changes.patch"
        original = patch.read_bytes()
        patch.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "integrat"):
            self.decide(h)
        patch.write_bytes(original)
        self.decide(h)
        self.assertEqual(self.accept()["status"], "confirmed")
        patch.write_bytes(b"")
        with self.assertRaises(ValueError):
            server.routes_preview(**self.later())
        self.assertEqual(r.local("delivery")["status"], "blocked")

    def test_manual_review_task_is_evidence(self):
        r = self.r
        criterion = {
            "id": "api",
            "text": "Verify review outcome",
            "tasks": ["check"],
            "condition": "host",
        }
        self.manual([criterion])
        h = r.review_attempt()
        self.decide(h)
        self.assertEqual(self.accept()["status"], "confirmed")
        self.edit.write_text("B")
        with self.assertRaises(ValueError):
            self.accept(criterion="api")
        self.assertEqual(
            r.local("delivery")["criteria"][0]["reason"], "review_required"
        )
        self.renew(h)
        second = r.review_attempt("B")
        self.decide(second)
        self.assertEqual(self.accept()["status"], "confirmed")
        r.define([dict(criterion, reviews=["check"])])
        self.assertEqual(self.accept()["status"], "confirmed")
        self.edit.write_text("C")
        self.assertEqual(
            r.local("delivery")["criteria"][0]["reason"], "review_required"
        )

    def test_self_review_task_can_be_renewed(self):
        r = self.r
        self.manual(
            [
                {
                    "id": "api",
                    "text": "Inspect API",
                    "tasks": ["check"],
                    "condition": "host",
                }
            ]
        )
        r.args.update(
            node=r.args["node"].model_copy(update={"owner": "self"}),
            route="coordinator",
        )

        def confirm(key):
            h = r.start(key=key)
            for state in ("ready", "accepted"):
                server.routes_decide(r.project, h["id"], h["generation"], "self", state)
            self.assertEqual(self.accept()["status"], "confirmed")
            return h

        h = confirm("review")
        self.edit.write_text("B")
        self.assertEqual(
            r.local("delivery")["criteria"][0]["reason"], "review_required"
        )
        self.renew(h)
        self.assertEqual(r.local("delivery")["obligations"][0]["review_task"], "check")
        with self.assertRaises(ValueError):
            server.routes_preview(
                **dict(
                    r.args,
                    node=r.args["node"].model_copy(update={"owner": "route"}),
                    route="team",
                )
            )
        self.assertEqual(confirm("reviewB")["generation"], 2)
        self.assertEqual(r.started, [])

    def test_manual_renew_one_generation(self):
        r = self.r
        r.policy.calls = 4
        impl = self.manual([API])
        original = r.preview()
        h = r.review_attempt()
        self.decide(h)
        self.assertEqual(self.accept()["status"], "confirmed")
        self.edit.write_text("B")
        self.assertEqual(
            r.local("delivery")["criteria"][0]["reason"], "review_required"
        )
        self.cli("renew-review", handle=h["id"], generation=1)
        self.assertEqual(r.local("delivery")["obligations"][0]["review_task"], "check")
        preview = r.preview()
        self.assertEqual(len(r.started), 2)
        self.assertNotEqual(original, preview)
        self.assertEqual(r.start(original, "review"), h)
        with self.assertRaises(server.ToolError):
            r.start(original, "old-preview")
        with self.assertRaises(server.ToolError):
            r.start(preview, "review")
        barrier = threading.Barrier(2)

        def start(key):
            barrier.wait(timeout=10)
            try:
                return r.start(preview, key)
            except server.ToolError:
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(start, ("B1", "B2")))
        (second,) = [x for x in outcomes if x]
        self.assertEqual(second["generation"], 2)
        self.assertEqual(r.work(second)["state"], "done")
        self.assertEqual(len(r.started), 4)
        self.assertEqual(r.start(original, "review"), h)
        with self.assertRaisesRegex(ValueError, "Superseded"):
            self.decide(h)
        self.decide(second)
        self.assertEqual(self.accept()["status"], "confirmed")
        rows = server.routes_workflow(r.project)["attempts"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]["implementation"]["handle"], impl["id"])
        self.assertEqual(rows[-1]["previous"]["handle"], h["id"])
        self.edit.write_text("C")
        with self.assertRaisesRegex(ValueError, "limit"):
            self.renew(second)

    def test_historical_dependency_survives_edit(self):
        r = self.r
        r.implementation(calls=10, criteria=[UNIT])
        h = r.review_attempt()
        self.decide(h)
        args = self.later()
        p = server.routes_preview(**args)
        later = server.routes_start(
            **args, request_id="later", preview_id=p["preview_id"]
        )
        self.assertEqual(r.work(later)["state"], "done")
        self.decide(later)
        self.edit.write_text("B")
        for work in (server.routes_workflow(r.project), self.cli("show")["work"]):
            self.assertEqual([x["state"] for x in work["attempts"]], ["accepted"] * 3)
            self.assertTrue(work["attempts"][0]["review_due"])
            self.assertIn("tree_changed", work["attempts"][1]["review"]["reasons"])
            self.assertEqual(
                [s["state"] for s in work["stages"]["first"]],
                ["accepted", "stale", "accepted"],
            )
        self.renew(h)
        b = r.review_attempt("B")
        self.assertEqual(len(server.routes_workflow(r.project)["attempts"]), 4)
        self.decide(b)
        self.assertFalse(self.cli("show")["work"]["attempts"][0]["review_due"])

    def test_proof_survives_readers_and_restart(self):
        r = self.r
        other = {
            "id": "other",
            "text": "Inspect interface",
            "tasks": ["research"],
            "condition": "host",
        }
        self.manual([UNIT, other])
        h = r.review_attempt()
        r.verify("pass")
        barrier = threading.Barrier(2)

        def read(_):
            barrier.wait(timeout=10)
            return self.cli("delivery")["proof"]

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(read, range(2))
        self.assertEqual(first, second)
        self.assertEqual(
            server.routes_delivery(r.project, "first")["groups"][0]["state"], "ready"
        )
        self.assertEqual(first, r.local("delivery")["proof"])
        self.assertEqual(
            self.cli("decision", proof=first, action="accept", criterion="other")[
                "criteria"
            ][1]["status"],
            "confirmed",
        )
        server.routes_workflow(r.project)
        self.assertEqual(self.cli("delivery")["proof"], r.local("delivery")["proof"])
        self.decide(h)

        def rejects(change):
            proof = r.local("delivery")["proof"]
            change()
            with self.assertRaisesRegex(ValueError, "Evidence changed"):
                r.local("decision", proof=proof, action="accept", criterion="api")

        rejects(lambda: r.verify("pass"))
        rejects(lambda: r.define([dict(UNIT, text="New API"), other]))
        rejects(lambda: self.edit.write_text("B"))
        self.renew(h)
        rejects(lambda: r.start(key="B"))

    def test_review_only_does_not_replace_tests(self):
        r = self.r
        r.implementation(calls=9, criteria=[UNIT])
        r.verify("pass")
        h = r.review_attempt()
        self.decide(h)
        self.assertEqual(self.accept()["status"], "confirmed")
        self.edit.write_text("B")
        with self.assertRaises(ValueError):
            server.routes_preview(**self.later())
        self.renew(h)
        self.decide(r.review_attempt("B"))
        self.assertEqual(r.local("delivery")["criteria"][0]["reason"], "tree_changed")
        args = self.later()
        p = server.routes_preview(**args)
        server.routes_start(**args, preview_id=p["preview_id"], request_id="later")
        r.verify("pass")
        self.assertEqual(r.local("delivery")["criteria"][0]["reason"], "host_decision")
        self.assertEqual(self.accept()["status"], "confirmed")
        r.verify("raise SystemExit(1)")
        self.assertEqual(r.local("delivery")["status"], "blocked")
        self.assertEqual(len(r.local("history")["decisions"]), 2)
