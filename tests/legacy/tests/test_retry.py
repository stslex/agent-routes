import asyncio
import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    accounting,
    analytics,
    config,
    history,
    jobs,
    permissions,
    relay,
    retry,
    workspace,
)


class RetryTest(unittest.TestCase):
    failed_worker = 2
    route = "work-mixed"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.project = root / "project"
        self.project.mkdir()
        workspace.git(self.project, "init", "--template=")
        self.tracked = self.project / "tracked.txt"
        self.tracked.write_text("original\n")
        workspace.git(self.project, "add", "--", self.tracked.name)
        workspace.git(
            self.project, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "fixture",
        )
        self.tracked.write_text("edited-a\n")

        self.task = jobs.Task(goal="private review goal marker", title="Review patch")
        self.recipient = permissions.Recipient(
            auth="Fake login",
            budget="Gemini API",
            fingerprint="b" * 64,
            destination="https://example.invalid/private-destination",
            credentials=b"fake-credential-marker",
        )
        self.recipients = {
            "glm": replace(self.recipient, fingerprint="a" * 64, budget="Fake budget"),
            "neon": self.recipient,
        }
        self.settings = config.defaults()
        self.settings.tray = False
        self.settings.projects[str(self.project)] = True
        self.settings.policies[str(self.project)] = config.ProjectPolicy(
            hosts=["codex", "opencode"],
            workers={key: item.fingerprint for key, item in self.recipients.items()},
        )
        route = self.settings.routes[self.route]
        route.review_mode = "specialized"
        route.review_roles = {"glm": "correctness", "neon": "testing"}

        self.executions = []
        self.enterContext(patch.object(history, "RUNS", root / "runs"))
        self.enterContext(patch.object(config, "load", return_value=self.settings))
        self.resolve_recipient = permissions.resolve
        self.enterContext(patch.object(permissions, "resolve", side_effect=self.resolve))
        which = permissions.discovery.which
        self.enterContext(patch.object(
            permissions.discovery, "which",
            side_effect=lambda name: "/fake/client" if name in ("hermes", "agy") else which(name),
        ))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        self.enterContext(patch.object(jobs, "execute", self.execute))
        self.launch = self.enterContext(patch.object(jobs, "launch_cli"))

    def resolve(self, key, target, *, prepare=False):
        return replace(self.recipients[key])

    async def execute(self, job, info):
        spec = info["spec"]
        run_id = job.parent.name
        diff = (job.parent / "changes.diff").read_bytes()
        self.executions.append(
            (run_id, spec["integration"], spec["review_role"], spec["task"], diff)
        )
        jobs.event(
            job, "tokens", turn=1, input_tokens=7 if run_id == self.parent_id else 13,
            output_tokens=3,
        )
        if run_id == self.parent_id and spec["integration"] == "neon":
            raise ValueError("Fixture reviewer failed")
        report = "[]" if run_id == self.parent_id else "[]\n"
        config.write_json(job / "result.json", {"report": report})

    def start_parent(self):
        args = (self.route, self.project, "review", [self.task])
        plan = jobs.preview(*args)
        self.assertTrue(plan["allowed"], plan)
        run = jobs.start(*args, preview_id=plan["preview_id"])
        self.parent_id = run["id"]
        self.assertEqual([w["integration"] for w in run["workers"]], ["glm", "neon"])
        self.launch.assert_called_once_with("_worker", self.parent_id)
        self.launch.reset_mock()
        return self.parent_id

    def settle_parent(self, *, cancel=False):
        run_id = self.start_parent()
        if cancel:
            jobs.cancel(run_id, self.failed_worker)
        asyncio.run(jobs.work(run_id))
        parent = jobs.status(run_id)
        self.assertTrue(parent["finished"])
        self.assertEqual(
            [w["state"] for w in parent["workers"]],
            ["done", "cancelled" if cancel else "failed"],
        )
        for worker in (1, 2):
            self.assertFalse((jobs.directory(run_id, worker) / "spec.json").exists())
        return parent

    def assert_private(self, response):
        serialized = json.dumps(response)
        for marker in (self.task.goal, self.recipient.destination, "fake-credential-marker"):
            self.assertNotIn(marker, serialized)

    def assert_no_retry(self):
        self.launch.assert_not_called()
        self.assertEqual([run["id"] for run in history.scan()], [self.parent_id])

    def assert_no_retained_goal(self):
        for path in history.RUNS.rglob("*"):
            if not path.is_symlink() and path.is_file():
                self.assertNotIn(self.task.goal.encode(), path.read_bytes(), str(path))

    def allowed_preview(self):
        preview = retry.preview(self.parent_id, self.failed_worker, self.task)
        self.assertIs(preview["allowed"], True, preview)
        self.assertIn("reason", preview)
        self.assertIsInstance(preview["preview_id"], str)
        self.assertTrue(preview["preview_id"])
        self.assert_private(preview)
        self.assert_no_retry()
        self.assert_no_retained_goal()
        return preview["preview_id"]

    def assert_denied_preview(self, worker, task, *, host="codex"):
        preview = retry.preview(self.parent_id, worker, task, host=host)
        self.assertIs(preview["allowed"], False, preview)
        self.assertIsInstance(preview["reason"], str)
        self.assertTrue(preview["reason"].strip(), preview)
        self.assertFalse(preview.get("preview_id"))
        self.assert_private(preview)
        self.assert_no_retry()

    def confirm(self, preview_id, **kwargs):
        return retry.confirm(self.parent_id, self.failed_worker, self.task, preview_id, **kwargs)

    def test_host_selected_model_and_effort_survive_retry(self):
        target = self.settings.targets["neon"]
        target.host_choice = True
        target.model = ""
        other = self.settings.targets["other"] = config.Target(name="Saved", kind="agy", model="selected")
        args = (self.route, self.project, "review", [self.task])
        kwargs = {"members": ["neon"], "choices": {"neon": {"model": other.model, "effort": "low"}}}
        self.settings.policies[str(self.project)].workers["neon@selected"] = self.recipient.fingerprint
        plan = jobs.preview(*args, **kwargs)
        self.assertTrue(plan["allowed"], plan)
        run = jobs.start(*args, **kwargs, preview_id=plan["preview_id"])
        self.parent_id = run["id"]
        self.failed_worker = 1
        self.launch.reset_mock()
        asyncio.run(jobs.work(self.parent_id))
        child = self.confirm(self.allowed_preview(), confirmed=True)
        asyncio.run(jobs.work(child["id"]))
        worker = jobs.status(child["id"])["workers"][0]
        self.assertEqual((worker["state"], worker["model"], worker["effort"]), ("done", "selected", "low"))

    def test_retry_ignores_catalog_drift_of_successful_sibling(self):
        from agent_routes import models

        self.settings.routes[self.route].host_choice = True
        args = (self.route, self.project, "review", [self.task])
        choices = {k: {"model": t.model, "effort": "high"} for k, t in self.settings.targets.items()}
        plan = jobs.preview(*args, choices=choices)
        self.assertTrue(plan["allowed"], plan)
        run = jobs.start(*args, choices=choices, preview_id=plan["preview_id"])
        self.parent_id = run["id"]
        self.launch.reset_mock()
        asyncio.run(jobs.work(self.parent_id))
        catalog = models.catalog(self.settings)
        catalog["glm"]["choices"] = []
        with patch.object(models, "catalog", return_value=catalog):
            child = self.confirm(self.allowed_preview(), confirmed=True)
            asyncio.run(jobs.work(child["id"]))
        self.assertEqual(jobs.status(child["id"])["completed"], 1)

    def test_retry_keeps_selected_reviewer_even_when_it_was_second_in_the_route(self):
        args = (self.route, self.project, "review", [self.task])
        plan = jobs.preview(*args, members=["neon"])
        run = jobs.start(*args, members=["neon"], preview_id=plan["preview_id"])
        self.parent_id = run["id"]
        self.failed_worker = 1
        self.launch.reset_mock()
        asyncio.run(jobs.work(self.parent_id))
        child = self.confirm(self.allowed_preview(), confirmed=True)
        asyncio.run(jobs.work(child["id"]))
        self.assertEqual([e[1:3] for e in self.executions], [("neon", "testing")] * 2)
        self.assertEqual(jobs.status(child["id"])["completed"], 1)

    def test_retry_rechecks_the_named_proxy_even_with_unrestricted_grants(self):
        self.settings.policies.clear()
        self.enterContext(patch.object(config, "HOME", self.project.parent))
        profile = permissions.discovery.hermes_profile(config.HOME, "work")
        config.write_json(profile / "config.yaml", {
            "model": {"provider": "custom:test", "default": "demo"},
            "providers": {"test": {"base_url": "https://office.invalid/v1", "key_env": "TEST_KEY"}},
        })
        self.enterContext(patch.dict(os.environ, {
            "TEST_KEY": "fixture", "AGENT_ROUTES_PROXY_WORK": "http://127.0.0.1:8120",
        }))
        target = config.Target(name="Relay", kind="hermes", model="demo", proxy="@work")
        self.settings.targets["neon"] = target
        self.recipients["neon"] = self.resolve_recipient("neon", target)
        self.settle_parent()
        preview = retry.preview(self.parent_id, self.failed_worker, self.task)
        self.assertTrue(preview["allowed"], preview)
        self.assertEqual(preview["network"], "Local proxy")
        self.assertNotIn("@work", json.dumps(preview))
        self.assertNotIn("127.0.0.1", json.dumps(preview))
        os.environ["AGENT_ROUTES_PROXY_WORK"] = "http://127.0.0.1:8121"
        self.recipients["neon"] = self.resolve_recipient("neon", target)
        with self.assertRaisesRegex(permissions.PlanError, "recipient"):
            self.confirm(preview["preview_id"], confirmed=True)
        self.assert_denied_preview(self.failed_worker, self.task)

    def test_confirm_retries_only_the_failed_reviewer(self):
        parent = self.settle_parent()
        original_report = jobs.result(self.parent_id, 1)
        original_diff = self.executions[0][-1]
        self.assertIn(b"+edited-a", original_diff)
        self.assert_denied_preview(1, self.task)
        preview_id = self.allowed_preview()

        with self.assertRaises(ValueError):
            self.confirm(preview_id)
        self.assert_no_retry()

        child = self.confirm(preview_id, confirmed=True)
        child_id = child["id"]
        self.assertNotEqual(child_id, self.parent_id)
        self.assertEqual(child, jobs.status(child_id))
        self.assertEqual(child["parent_run"], self.parent_id)
        self.assertEqual(child["parent_worker"], self.failed_worker)
        self.assertEqual(child["count"], 1)
        [queued] = child["workers"]
        failed = parent["workers"][self.failed_worker - 1]
        for field in ("integration", "model", "effort", "review_role", "budget"):
            self.assertEqual(queued[field], failed[field], field)
        self.assertEqual(queued["state"], "queued")
        self.assertIsNone(queued.get("tokens"))
        self.assertIsNone(queued.get("finished_at"))
        self.assert_private(child)
        self.assertEqual(self.confirm(preview_id, confirmed=True)["id"], child_id)
        self.launch.assert_called_once_with("_worker", child_id)

        asyncio.run(jobs.work(child_id))
        finished = jobs.status(child_id)
        [worker] = finished["workers"]
        self.assertEqual(worker["state"], "done")
        self.assertEqual(worker["tokens"]["input_tokens"], 13)
        self.assertGreaterEqual(worker["finished_at"], finished["created"])
        self.assertFalse((jobs.directory(child_id, 1) / "spec.json").exists())
        self.assert_no_retained_goal()
        task = self.task.model_dump()
        self.assertCountEqual(
            self.executions,
            [
                (self.parent_id, "glm", "correctness", task, original_diff),
                (self.parent_id, "neon", "testing", task, original_diff),
                (child_id, "neon", "testing", task, original_diff),
            ],
        )
        self.assertEqual(jobs.status(self.parent_id), parent)
        self.assertEqual(jobs.result(self.parent_id, 1), original_report)
        self.assertEqual(jobs.result(child_id, 1)["report"], "[]\n")
        self.assertEqual({run["id"] for run in history.scan()}, {self.parent_id, child_id})

        rate = accounting.Rate(
            integration="neon", model=worker["model"], budget="Gemini API",
            since=date(2000, 1, 1), input=Decimal(1000), output=Decimal(2000),
        )
        book = accounting.Accounting(rates=[rate])
        with patch.object(accounting, "load", return_value=(book, "")):
            totals = analytics.snapshot()["totals"]
        self.assertEqual(totals["timed_runs"], 2)
        self.assertEqual(totals["input_tokens"], 27)
        self.assertEqual(totals["priced"], 1)
        self.assertEqual(Decimal(totals["estimated_api_usd"]), Decimal("0.019"))

    def test_sanitized_relay_diagnostic_reaches_status_and_both_retry_previews(self):
        async def execute(job, info):
            if job.name == "2":
                raise relay.ProviderError(relay.RequestStatus(status=429).diagnostic("OpenAI API", "ACP failed"))
            await self.execute(job, info)

        with patch.object(jobs, "execute", execute):
            parent = self.settle_parent()
        preview = retry.preview(self.parent_id, self.failed_worker, self.task)
        error = parent["workers"][1]["error"]
        self.assertIn("HTTP 429", error)
        self.assertIn(error, retry.describe(parent, self.failed_worker))
        self.assertEqual(preview["previous_diagnostic"], error)
        self.assert_private(preview)
        self.assert_no_retry()

    def test_lost_confirmation_response_can_be_replayed_after_child_finishes(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        self.confirm(preview_id, confirmed=True)
        [child_id] = [run["id"] for run in history.scan() if run["id"] != self.parent_id]
        asyncio.run(jobs.work(child_id))

        resupplied_task = jobs.Task.model_validate(self.task.model_dump())
        replay = retry.confirm(
            self.parent_id, self.failed_worker, resupplied_task, preview_id, confirmed=True,
        )
        self.assertEqual(replay, jobs.status(child_id))
        self.assertEqual({run["id"] for run in history.scan()}, {self.parent_id, child_id})
        self.launch.assert_called_once_with("_worker", child_id)

    def test_interruption_before_publication_does_not_consume_retry(self):
        self.settle_parent()
        ticket = self.allowed_preview()
        original = jobs.write_json

        def fail_publication(path, data):
            if path.name == "run.json":
                raise OSError("fixture disk error")
            return original(path, data)

        with patch.object(jobs, "write_json", fail_publication), self.assertRaises(permissions.PlanError):
            self.confirm(ticket, confirmed=True)
        self.assert_no_retry()
        self.assert_no_retained_goal()
        child = self.confirm(ticket, confirmed=True)
        self.launch.assert_called_once_with("_worker", child["id"])
        self.assertEqual(self.confirm(ticket, confirmed=True)["id"], child["id"])

    def test_limit_only_change_before_and_after_confirmation(self):
        self.settle_parent()
        self.settings.routes[self.route].limit = 1
        ticket = self.allowed_preview()
        self.settings.routes[self.route].limit = 3
        child = self.confirm(ticket, confirmed=True)
        self.assertEqual(child["parallelism"], 3)
        self.settings.routes[self.route].limit = 4
        asyncio.run(jobs.work(child["id"]))
        self.assertEqual(jobs.status(child["id"])["completed"], 1)

    def test_launch_failure_allows_replay_without_retaining_task(self):
        self.settle_parent()
        ticket = self.allowed_preview()
        self.launch.side_effect = OSError("fixture spawn failure")
        with self.assertRaises(permissions.PlanError):
            self.confirm(ticket, confirmed=True)
        self.assert_no_retained_goal()
        self.launch.reset_mock(side_effect=True)
        self.assert_no_retry()
        child = self.confirm(ticket, confirmed=True)
        asyncio.run(jobs.work(child["id"]))
        self.assertEqual(jobs.status(child["id"])["completed"], 1)

    def test_replay_wins_race_against_unclaimed_supervisor(self):
        self.settle_parent()
        ticket = self.allowed_preview()
        self.launch.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.confirm(ticket, confirmed=True)
        original = history.status(self.launch.call_args.args[1])
        self.launch.reset_mock(side_effect=True)
        child = self.confirm(ticket, confirmed=True)
        self.assertFalse(retry.claim_child(original))
        self.assertFalse((history.RUNS / original["id"]).exists())
        asyncio.run(jobs.work(child["id"]))
        self.assertEqual(self.confirm(ticket, confirmed=True)["id"], child["id"])
        self.assert_no_retained_goal()

    def test_supervisor_claims_after_coordinator_exit(self):
        self.settle_parent()
        ticket = self.allowed_preview()
        original = jobs.write_json

        def interrupt(path, data):
            if path.name == "retry.json":
                raise KeyboardInterrupt
            return original(path, data)

        with patch.object(jobs, "write_json", interrupt), self.assertRaises(KeyboardInterrupt):
            self.confirm(ticket, confirmed=True)
        child = self.launch.call_args.args[1]
        asyncio.run(jobs.work(child))
        self.assertEqual(self.confirm(ticket, confirmed=True)["id"], child)
        self.assertEqual(jobs.status(child)["completed"], 1)
        self.launch.assert_called_once_with("_worker", child)
        self.assert_no_retained_goal()

    def test_database_auth_label_does_not_change_auth_mode(self):
        self.recipients["neon"].auth = "Provider API key"
        self.settle_parent()
        self.recipients["neon"].auth += " (unverified)"
        ticket = self.allowed_preview()
        child = self.confirm(ticket, confirmed=True)
        self.recipients["neon"].auth = "Provider API key"
        asyncio.run(jobs.work(child["id"]))
        self.assertEqual(jobs.status(child["id"])["completed"], 1)

    def test_unverifiable_google_account_blocks_retry(self):
        self.recipients["neon"].auth = "Antigravity Google login"
        self.settle_parent()
        self.assert_denied_preview(2, self.task)

    def test_changed_task_is_refused(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        for change in ({"goal": "different private review goal"}, {"title": "Another title"}):
            with self.subTest(field=next(iter(change))):
                other_task = jobs.Task.model_validate({**self.task.model_dump(), **change})
                self.assert_denied_preview(self.failed_worker, other_task)
                with self.assertRaises(ValueError) as refusal:
                    retry.confirm(
                        self.parent_id, self.failed_worker, other_task, preview_id, confirmed=True,
                    )
                self.assert_private(str(refusal.exception))
                self.assertNotIn(other_task.goal, str(refusal.exception))
                self.assert_no_retry()

    def test_revoked_worker_grant_after_preview_blocks_dispatch(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        del self.settings.policies[str(self.project)].workers["neon"]

        with self.assertRaises(ValueError):
            self.confirm(preview_id, confirmed=True)
        self.assert_no_retry()

    def test_changed_diff_after_preview_blocks_dispatch(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        self.tracked.write_text("edited-b\n")

        with self.assertRaises(ValueError):
            self.confirm(preview_id, confirmed=True)
        self.assert_no_retry()

    def test_legacy_failed_worker_without_identity_is_ineligible(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        (jobs.directory(self.parent_id, self.failed_worker) / "identity.json").unlink()

        self.assert_denied_preview(self.failed_worker, self.task)
        with self.assertRaises(ValueError):
            self.confirm(preview_id, confirmed=True)
        self.assert_no_retry()

    def test_failed_worker_with_an_active_sibling_is_ineligible(self):
        self.start_parent()

        async def check():
            release = asyncio.Event()

            async def execute(job, info):
                if job.name == "1":
                    jobs.event(job, "ready")
                    await release.wait()
                await self.execute(job, info)

            with patch.object(jobs, "execute", execute):
                work = asyncio.create_task(jobs.work(self.parent_id))
                try:
                    async with asyncio.timeout(10):
                        while True:
                            parent = jobs.status(self.parent_id)
                            if [w["state"] for w in parent["workers"]] == ["working", "failed"]:
                                break
                            await asyncio.sleep(0.01)
                    self.assertFalse(parent["finished"])
                    async with asyncio.timeout(5):
                        await asyncio.to_thread(
                            self.assert_denied_preview, self.failed_worker, self.task,
                        )
                finally:
                    release.set()
                    await work

        asyncio.run(check())

    def test_cancelled_worker_is_ineligible(self):
        self.settle_parent(cancel=True)
        self.assert_denied_preview(self.failed_worker, self.task)

    def test_other_project_authorized_host_cannot_preview_or_confirm(self):
        self.settle_parent()
        preview_id = self.allowed_preview()
        self.assertTrue(self.settings.host_allowed(str(self.project), "opencode"))
        self.assert_denied_preview(self.failed_worker, self.task, host="opencode")
        with self.assertRaises(ValueError):
            self.confirm(preview_id, host="opencode", confirmed=True)
        self.assert_no_retry()

    def test_parallel_confirmations_and_drift_before_supervisor(self):
        from concurrent.futures import ThreadPoolExecutor

        self.settle_parent()
        preview_id = self.allowed_preview()
        with ThreadPoolExecutor(max_workers=2) as pool:
            children = list(pool.map(lambda _: self.confirm(preview_id, confirmed=True), range(2)))
        self.assertEqual(children[0]["id"], children[1]["id"])
        self.launch.assert_called_once_with("_worker", children[0]["id"])
        self.tracked.write_text("changed-after-confirmation")
        asyncio.run(jobs.work(children[0]["id"]))
        self.assertEqual(len(self.executions), 2)
        self.assertEqual(jobs.status(children[0]["id"])["workers"][0]["state"], "failed")
