"""Offline route scheduling through the same entry points as a local MCP host."""

import asyncio
import fcntl
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import (
    activity,
    config,
    history,
    jobs,
    panel,
    permissions,
    queueing,
    server,
)


class QueueTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = str(home / "project")
        (Path(self.project) / ".git").mkdir(parents=True)
        self.enterContext(patch.object(history, "RUNS", home / "runs"))
        self.enterContext(patch.multiple(config, HOME=home, CONFIG=home / "config.json"))
        self.keys = [f"member-{i}" for i in range(1, 9)]
        self.settings = config.Settings(
            projects={self.project: False},
            policies={self.project: config.ProjectPolicy(
                hosts=["codex"], workers={key: permissions.digest(key) for key in self.keys}
            )},
            targets={key: config.Target(name=key, kind="codex", model="fixture") for key in self.keys},
            routes={
                "team": config.Route(name="Team", members=self.keys, limit=2),
                "other": config.Route(name="Other", members=self.keys, limit=1),
            },
            tray=False,
        )
        self.secret = "initial"
        self.enterContext(patch.object(permissions, "resolve", self.resolve))
        self.enterContext(patch.object(permissions.discovery, "which", return_value="/fake/client"))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        self.enterContext(patch.object(jobs.workspace, "prepare", return_value="0" * 40))
        self.enterContext(patch.object(jobs, "launch_cli"))
        self.enterContext(patch.object(jobs, "execute", self.execute))
        self.started = []
        self.credentials = {}
        self.gates = {}
        self.active = set()
        self.peak = 0
        self.fail = set()

    def resolve(self, key, target, *, prepare=False):
        return permissions.Recipient("Fixture", "Fixture", fingerprint=permissions.digest(key),
                                     credentials=self.secret if prepare else None)

    def start(self, route="team", **kwargs):
        config.save(self.settings)
        args = {"route": route, "project": self.project, "phase": "review", "tasks": [jobs.Task(goal="check")]}
        args.update(kwargs)
        plan = server.routes_preview(**args)
        self.assertTrue(plan["allowed"], plan)
        self.assertEqual(plan["parallelism"], self.settings.routes[route].limit)
        run = server.routes_start(**args, preview_id=plan["preview_id"])
        self.assertEqual(run["parallelism"], plan["parallelism"])
        self.assertEqual(run["queued"], run["count"])
        return run["id"]

    async def execute(self, job, info):
        key = job.parent.name, int(job.name)
        self.started.append(key)
        self.credentials[key] = info["credentials"]
        self.active.add(key)
        self.peak = max(self.peak, len(self.active))
        try:
            (job / "workspace").mkdir()
            jobs.event(job, "ready")
            if gate := self.gates.get(key):
                await gate.wait()
            if key in self.fail:
                raise ValueError("fixture failure")
            jobs.event(job, "tool", tool="read", status="completed", files=["fixture.txt"])
            config.write_json(job / "result.json", {"report": "[]"})
        finally:
            self.active.remove(key)

    async def until(self, condition):
        async with asyncio.timeout(5):
            while not condition():
                await asyncio.sleep(0.01)

    async def test_cancel_waiting_and_running_failure_and_review_barrier(self):
        run = self.start(members=list(reversed(self.keys)))
        self.gates = {(run, i): asyncio.Event() for i in (1, 2)}
        self.fail.add((run, 3))
        work = asyncio.create_task(jobs.work(run))
        await self.until(lambda: len(self.active) == 2)
        self.assertEqual(self.active, {(run, 1), (run, 2)})
        self.assertEqual(history.status(run)["queued"], 6)
        server.routes_cancel(run, 8)
        await self.until(lambda: history.status(run)["workers"][7]["state"] == "cancelled")
        self.assertFalse((history.directory(run, 8) / "workspace").exists())
        self.secret = "renewed"
        server.routes_cancel(run, 1)
        await self.until(lambda: history.status(run)["workers"][6]["state"] == "done")
        self.assertFalse((history.directory(run, 1) / "workspace").exists())
        with self.assertRaises(jobs.ReviewLocked):
            jobs.result(run, 7)
        self.gates[run, 2].set()
        await asyncio.wait_for(work, timeout=5)
        self.assertEqual(self.peak, 2)
        self.assertEqual(self.started[2:], [(run, i) for i in range(3, 8)])
        self.assertEqual(self.credentials[run, 7], "renewed")
        self.assertEqual([w["state"] for w in history.status(run)["workers"]],
                         ["cancelled", "done", "failed", "done", "done", "done", "done", "cancelled"])
        self.assertTrue(server.routes_result(run, 7)["review_incomplete"])
        self.assertEqual(activity.event_window(run, 7)[1], 1)

    def test_legacy_catalog_accepts_numeric_string(self):
        config.save(self.settings)
        data = json.loads(config.CONFIG.read_text())
        data["routes"]["team"]["limit"] = "2"
        config.write_json(config.CONFIG, data)
        self.assertEqual(config.load().routes["team"].limit, 2)

    def test_later_caller_cannot_overtake_a_waiter_when_two_slots_open(self):
        claims = []
        for _ in range(3):
            batch = history.directory(self.start())
            running = self.enterContext((batch / "running").open("a"))
            fcntl.flock(running, fcntl.LOCK_EX)
            claims.append(self.enterContext(queueing.admission(batch, "team", 2)))
        holder, first, second = claims
        self.assertEqual(holder(0, 2), 2)
        self.assertEqual(first(0, 1), 0)
        self.assertEqual(second(0, 1), 0)
        holder(0, 0)
        self.assertEqual(second(0, 1), 0)
        self.assertEqual(first(0, 1), 1)
        self.assertEqual(second(0, 1), 1)

    def test_registration_order_survives_first_claim_lock_contention(self):
        self.settings.routes["team"].limit = 1
        a, b = [history.directory(self.start()) for _ in range(2)]
        for batch in (a, b):
            running = self.enterContext((batch / "running").open("a"))
            fcntl.flock(running, fcntl.LOCK_EX)
        first = self.enterContext(queueing.admission(a, "team", 1))
        with (history.RUNS / ".queues/team/lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(first(0, 1))
        second = self.enterContext(queueing.admission(b, "team", 1))
        self.assertEqual(second(0, 1), 0)
        self.assertEqual(first(0, 1), 1)
        first(0, 0)
        self.assertEqual(second(0, 1), 1)

    def test_old_supervisor_holds_capacity_until_exit(self):
        self.settings.routes["team"].limit = 1
        older, newer = [history.directory(self.start(members=self.keys[:1])) for _ in range(2)]
        data = history.read_json(older / "run.json")
        del data["parallelism"]
        config.write_json(older / "run.json", data)
        with (older / "running").open("a") as running:
            fcntl.flock(running, fcntl.LOCK_EX)
            claim = self.enterContext(queueing.admission(newer, "team", 1))
            self.assertEqual(claim(0, 1), 0)
        self.assertEqual(claim(0, 1), 1)

    async def test_changed_limit_releases_waiters_then_drains_without_interrupting(self):
        route = self.settings.routes["team"]
        route.limit = 1
        run = self.start(members=self.keys[:4])
        self.gates = {(run, i): asyncio.Event() for i in (1, 2, 3)}
        work = asyncio.create_task(jobs.work(run))
        await self.until(lambda: len(self.active) == 1)
        route.limit = 3
        config.save(self.settings)
        await self.until(lambda: len(self.active) == 3)
        self.assertEqual(self.active, {(run, i) for i in (1, 2, 3)})
        route.limit = 1
        config.save(self.settings)
        self.gates[run, 1].set()
        queue = history.RUNS / ".queues/team/runs.json"
        await self.until(lambda: history.read_json(queue).get(run) == [2, 1])
        self.assertEqual(len(self.started), 3)
        self.gates[run, 2].set()
        self.gates[run, 3].set()
        await asyncio.wait_for(work, timeout=5)
        self.assertEqual(history.status(run)["completed"], 4)

    async def test_access_revoked_before_initial_admission(self):
        run = self.start(members=self.keys[:1])
        lock_path = history.RUNS / ".queues/team/lock"
        lock_path.parent.mkdir(parents=True)
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            work = asyncio.create_task(jobs.work(run))
            await self.until(lambda: (history.directory(run, 1) / "identity.json").exists())
            del self.settings.policies[self.project].workers[self.keys[0]]
            config.save(self.settings)
        await asyncio.wait_for(work, timeout=5)
        self.assertEqual(self.started, [])
        self.assertEqual(history.status(run)["workers"][0]["state"], "failed")

    async def test_cancellation_precedes_snapshot_failure_and_does_not_count_as_runtime(self):
        run = self.start(members=self.keys[:2])
        server.routes_cancel(run, 2)
        with patch.object(jobs.workspace, "prepare", side_effect=ValueError("snapshot failed")):
            await jobs.work(run)
        result = history.status(run)
        self.assertEqual([w["state"] for w in result["workers"]], ["failed", "cancelled"])
        result["created"] -= 300
        self.assertEqual(panel.worker_row(result, result["workers"][1])["duration"], 0)

    async def test_cancel_before_slow_supervisor_acquires_lock(self):
        run = self.start(members=self.keys[:2])
        path = history.directory(run) / "run.json"
        data = history.read_json(path)
        data["created"] -= 30
        config.write_json(path, data)
        self.assertEqual(history.status(run)["workers"][1]["state"], "interrupted")
        server.routes_cancel(run, 2)
        await jobs.work(run)
        self.assertEqual(self.started, [(run, 1)])
        self.assertEqual(history.status(run)["workers"][1]["state"], "cancelled")

    async def test_cancelled_client_failure_does_not_block_sibling(self):
        run = self.start(members=self.keys[:2])
        server.routes_cancel(run, 2)

        def assess(key, target, *, prepare=False):
            item = self.resolve(key, target, prepare=prepare)
            if key == self.keys[1]:
                item.issue = "Missing client"
                item.fingerprint = ""
            return item

        with patch.object(permissions, "resolve", assess):
            await jobs.work(run)
        self.assertEqual(self.started, [(run, 1)])
        self.assertEqual(history.status(run)["workers"][1]["state"], "cancelled")

    async def test_cancelled_assignment_does_not_exempt_live_sibling_on_same_integration(self):
        run = self.start(phase="investigate", members=self.keys[:1], tasks=[jobs.Task(goal="check")] * 2)
        server.routes_cancel(run, 2)
        with patch.object(permissions, "resolve", return_value=permissions.Recipient("Other", "Changed")):
            await jobs.work(run)
        self.assertEqual(self.started, [])
        self.assertEqual([w["state"] for w in history.status(run)["workers"]], ["failed", "cancelled"])

    async def test_fifo_between_runs_reaps_dead_owner_and_leaves_other_routes_free(self):
        self.settings.routes["team"].limit = 1
        first = self.start(members=self.keys[:2])
        second = self.start(members=self.keys[2:4])
        other = self.start("other", members=self.keys[:1])
        dead = self.start()
        (history.directory(dead) / "running").touch()
        queue = history.RUNS / ".queues/team/runs.json"
        queue.parent.mkdir(parents=True)
        config.write_json(queue, {dead: [1, 7]})
        self.gates[first, 1] = gate = asyncio.Event()
        a = asyncio.create_task(jobs.work(first))
        await self.until(lambda: bool(self.started))
        b = asyncio.create_task(jobs.work(second))
        await self.until(lambda: second in history.read_json(queue))
        await asyncio.wait_for(jobs.work(other), timeout=5)
        self.assertEqual(self.started, [(first, 1), (other, 1)])
        self.assertEqual(history.status(second)["queued"], 2)
        gate.set()
        await asyncio.wait_for(asyncio.gather(a, b), timeout=5)
        self.assertEqual(self.started[2:], [(first, 2), (second, 1), (second, 2)])
        self.assertFalse(queue.exists())

    async def test_queued_worker_rechecks_project_grant(self):
        self.settings.routes["team"].limit = 1
        run = self.start(members=self.keys[:2])
        self.gates[run, 1] = gate = asyncio.Event()
        work = asyncio.create_task(jobs.work(run))
        await self.until(lambda: bool(self.started))
        del self.settings.policies[self.project].workers[self.keys[1]]
        config.save(self.settings)
        gate.set()
        await asyncio.wait_for(work, timeout=5)
        self.assertEqual(self.started, [(run, 1)])
        self.assertEqual(history.status(run)["workers"][1]["state"], "failed")

    async def test_split_work_repeats_in_order_beyond_route_size(self):
        self.settings.routes["team"].limit = 1
        tasks = [jobs.Task(goal="change", paths=[f"file-{i}"]) for i in range(10)]
        run = self.start(phase="implement", tasks=tasks)
        await asyncio.wait_for(jobs.work(run), timeout=5)
        result = history.status(run)
        self.assertEqual(result["completed"], 10)
        self.assertEqual([w["integration"] for w in result["workers"]], self.keys + self.keys[:2])
        self.assertEqual(self.peak, 1)

    async def test_cancel_whole_batch(self):
        run = self.start()
        self.gates = {(run, i): asyncio.Event() for i in (1, 2)}
        work = asyncio.create_task(jobs.work(run))
        await self.until(lambda: len(self.active) == 2)
        # A supervisor can observe the batch marker before any legacy per-worker markers.
        original = Path.touch

        def batch_only(path):
            if path.parent.name == run:
                original(path)

        with patch.object(Path, "touch", batch_only):
            server.routes_cancel(run)
        self.assertTrue((history.directory(run) / "cancel").exists())
        await asyncio.wait_for(work, timeout=5)
        self.assertEqual(len(self.started), 2)
        self.assertEqual({w["state"] for w in history.status(run)["workers"]}, {"cancelled"})
