import asyncio
import json
import os
import shutil
import tempfile
import time
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history, jobs, workspace
from agent_routes.acp import Agent, ProtocolError
from agent_routes.cli_events import Decoder
from agent_routes.jobs import Task


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.home = home
        self.repo = home / "project"
        self.repo.mkdir()
        self.batch = home / "batch"
        self.batch.mkdir()
        self.enterContext(
            patch.multiple(config, HOME=home, CONFIG=home / "config.json")
        )
        self.enterContext(patch.multiple(history, STATE=home / "state", RUNS=home / "runs"))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(home / ".codex")}))
        self.settings = config.defaults()
        self.settings.tray = False
        self.settings.projects[str(self.repo)] = True
        config.save(self.settings)

    def plan(self, route, phase="review", tasks=None, competing=False):
        return jobs.plan(
            self.settings, self.repo, route, phase, tasks or [Task(goal="review")], competing
        )

    def test_single_routes_pin_effort(self):
        self.assertEqual(self.plan("work-glm")[0]["level"], "max")
        self.assertEqual(self.plan("work-neon")[0]["level"], "xhigh")
        self.assertEqual(
            self.plan("work-glm", "implement", [Task(goal="fix", paths=["one"])])[0]["level"], "high"
        )

    def test_mixed_review_is_blind(self):
        self.assertEqual([j["level"] for j in self.plan("work-mixed")], ["max", "xhigh"])
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-mixed", self.repo, "review", [Task(goal="Review the changes")])
        worker = jobs.directory(run["id"], 1)
        jobs.event(worker, "state", state="done")
        config.write_json(worker / "result.json", {"report": "x" * 16000 + "example"})
        self.assertFalse(jobs.status(run["id"])["review_incomplete"])
        with self.assertRaises(ValueError):
            jobs.result(run["id"], 1, 16000)
        with self.assertRaises(ValueError):
            jobs.result(run["id"], 2)
        jobs.event(jobs.directory(run["id"], 2), "state", state="failed")
        summary = {"review_incomplete": True, "completed": 1, "count": 2}
        first = jobs.result(run["id"], 1)
        self.assertEqual(first, {"report": "x" * 16000, "next_offset": 16000, **summary})
        self.assertEqual(
            jobs.result(run["id"], 1, first["next_offset"]),
            {"report": "example", "next_offset": None, **summary},
        )
        failed = jobs.result(run["id"], 2)
        self.assertEqual(failed["state"], "failed")
        self.assertEqual({key: failed[key] for key in summary}, summary)
        self.assertEqual(jobs.status(run["id"])["completed"], 1)
        self.assertEqual(jobs.events(run["id"], 1, 10)["cursor"], 2)

    def test_review_with_no_findings_can_still_be_incomplete(self):
        for state, incomplete, completed in (
            ("done", False, 2),
            ("cancelled", True, 1),
            ("interrupted", True, 1),
        ):
            with self.subTest(state=state):
                with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
                    run = jobs.start("work-mixed", self.repo, "review", [Task(goal="review")])["id"]
                worker = jobs.directory(run, 1)
                config.write_json(worker / "result.json", {"report": "[]"})
                jobs.event(worker, "state", state="done")
                jobs.event(jobs.directory(run, 2), "state", state=state)
                result = jobs.result(run, 1)
                self.assertEqual(result["report"], "[]")
                self.assertIs(result["review_incomplete"], incomplete)
                self.assertEqual((result["completed"], result["count"]), (completed, 2))

    def test_investigation_results_unchanged(self):
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-mixed", self.repo, "investigate", [Task(goal="check")] * 2)["id"]
        worker = jobs.directory(run, 1)
        config.write_json(worker / "result.json", {"report": "example"})
        jobs.event(worker, "state", state="done")
        jobs.event(jobs.directory(run, 2), "state", state="failed")
        self.assertNotIn("review_incomplete", jobs.status(run))
        self.assertEqual(jobs.result(run, 1), {"report": "example", "next_offset": None})
        self.assertEqual(jobs.result(run, 2), jobs.status(run)["workers"][1])

    def token_worker(self, number=1):
        run = f"{number:016x}"
        worker = history.RUNS / run / "1"
        worker.mkdir(parents=True)
        config.write_json(
            worker.parent / "run.json", {"id": run, "count": 1, "created": time.time()}
        )
        config.write_json(worker / "status.json", {"worker": 1, "state": "working"})
        return run, worker

    def test_token_deltas_and_replay(self):
        run, worker = self.token_worker()
        delta = {
            "input_tokens": 10,
            "output_tokens": 4,
            "cached_input_tokens": 0,
            "reasoning_output_tokens": 2,
        }
        # Replay the same two equal turns with a fresh decoder for the same worker.
        for _ in range(2):
            decoder = Decoder("codex", partial(jobs.event, worker))
            for _turn in range(2):
                decoder.feed({"type": "turn.completed", "usage": {**delta, "extra": "private"}})
        rows = jobs.events(run, 0, 10)["events"]
        for row in rows:
            row.pop("time")
        self.assertEqual(rows, [dict(event="tokens", worker=1, turn=i, **delta) for i in (1, 2)])
        jobs.event(worker, "state", state="done")
        tokens = jobs.status(run)["workers"][0]["tokens"]
        expected = {key: 2 * value for key, value in delta.items()}
        self.assertEqual(tokens, {"turns": 2, "partial": False, **expected})

    def test_token_validation_and_partial_coverage(self):
        run, worker = self.token_worker()
        for turn in (None, True, 0, -1, 1.5, "1", 2**63):
            jobs.event(worker, "tokens", turn=turn)
        jobs.event(
            worker,
            "tokens",
            turn=1,
            input_tokens=True,
            output_tokens=-1,
            cached_input_tokens=2**63,
            reasoning_output_tokens=1.0,
            extra="private",
        )
        (row,) = jobs.events(run, 0, 10)["events"]
        self.assertEqual(set(row), {"time", "worker", "event", "turn"})
        self.assertEqual(jobs.status(run)["workers"][0]["tokens"], {"turns": 1, "partial": True})
        jobs.event(
            worker, "tokens", turn=2, input_tokens=2**63 - 1, output_tokens=0, cached_input_tokens=3
        )
        self.assertEqual(
            jobs.status(run)["workers"][0]["tokens"],
            {"turns": 2, "partial": True, "input_tokens": 2**63 - 1, "output_tokens": 0},
        )

    def test_token_subsets_require_matching_totals(self):
        run, worker = self.token_worker()
        decoder = Decoder("codex", partial(jobs.event, worker))
        invalid = {
            "input_tokens": 10,
            "cached_input_tokens": 50,
            "output_tokens": 5,
            "reasoning_output_tokens": 6,
        }
        decoder.feed({"type": "turn.completed", "usage": invalid})
        row = jobs.events(run, 0, 1)["events"][0]
        self.assertNotIn("cached_input_tokens", row)
        self.assertNotIn("reasoning_output_tokens", row)
        self.assertEqual(
            jobs.status(run)["workers"][0]["tokens"],
            {"turns": 1, "partial": False, "input_tokens": 10, "output_tokens": 5},
        )

        run, worker = self.token_worker(2)
        jobs.event(worker, "tokens", turn=1, cached_input_tokens=50, output_tokens=5)
        self.assertEqual(jobs.events(run, 0, 1)["events"][0]["cached_input_tokens"], 50)
        jobs.event(
            worker, "tokens", turn=2, input_tokens=10, cached_input_tokens=10, output_tokens=5
        )
        self.assertEqual(
            jobs.status(run)["workers"][0]["tokens"],
            {"turns": 2, "partial": True, "input_tokens": 10, "output_tokens": 10},
        )

    def test_null_token_summary_does_not_hide_interrupted_worker(self):
        run, worker = self.token_worker()
        config.write_json(worker / "status.json", {"worker": 1, "state": "working", "tokens": None})
        config.write_json(worker.parent / "run.json", {"id": run, "count": 1, "created": 0})
        self.assertEqual(history.status(run)["workers"][0]["state"], "interrupted")
        jobs.event(worker, "tokens", turn=1, input_tokens=10, output_tokens=0)
        self.assertTrue(history.status(run)["workers"][0]["tokens"]["partial"])

    def test_optional_token_coverage_and_skipped_turn(self):
        run, worker = self.token_worker()
        for turn in (1, 2, 3, 5):
            extra = {} if turn == 2 else {"cached_input_tokens": 1}
            jobs.event(
                worker,
                "tokens",
                turn=turn,
                input_tokens=3,
                output_tokens=1,
                reasoning_output_tokens=1,
                **extra,
            )
            tokens = jobs.status(run)["workers"][0]["tokens"]
            self.assertEqual("cached_input_tokens" in tokens, turn == 1)
            self.assertEqual("reasoning_output_tokens" in tokens, turn < 5)
            self.assertEqual(tokens["partial"], turn == 5)
        self.assertEqual(
            tokens, {"turns": 5, "partial": True, "input_tokens": 12, "output_tokens": 4}
        )

    def test_unfinished_token_accounting_and_legacy_history(self):
        for number, state in enumerate(("failed", "cancelled", "interrupted"), 1):
            with self.subTest(state=state):
                run, worker = self.token_worker(number)
                agent = Agent(None, partial(jobs.event, worker))
                for used in (40, 5):
                    agent.update({"sessionUpdate": "usage_update", "used": used, "size": 100})
                self.assertNotIn("tokens", history.status(run)["workers"][0])
                jobs.event(worker, "tokens", turn=1, input_tokens=3, output_tokens=1)
                if state == "interrupted":
                    path = worker.parent / "run.json"
                    config.write_json(path, {**history.read_json(path), "created": 0})
                else:
                    jobs.event(worker, "state", state=state)
                entry = history.status(run)["workers"][0]
                self.assertEqual(entry["state"], state)
                self.assertEqual(entry["usage"], {"used": 5, "size": 100})
                self.assertEqual(
                    entry["tokens"],
                    {"turns": 1, "partial": True, "input_tokens": 3, "output_tokens": 1},
                )

    def test_no_external_fallback(self):
        self.settings.projects[str(self.repo)] = False
        self.assertEqual(self.plan("work-glm")[0]["integration"], "glm")
        for r in ("work-mixed", "work-neon"):
            with self.assertRaisesRegex(ValueError, "disabled"):
                self.plan(r)
        self.settings.projects.clear()
        with self.assertRaises(ValueError):
            self.plan("work-glm")

    def test_parallel_and_competing(self):
        a, b = Task(goal="A", paths=["src"]), Task(goal="B", paths=["src/file"])
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            self.plan("work-mixed", "implement", [a, b])
        with self.assertRaises(ValueError):
            self.plan("work-mixed", "implement", [a])
        self.assertEqual(len(self.plan("work-mixed", "implement", [a], True)), 2)
        b.paths = ["tests"]
        self.assertEqual(
            [j["integration"] for j in self.plan("work-mixed", "implement", [a, b])], ["glm", "neon"]
        )

    def test_new_route_and_skill(self):
        s = self.settings
        s.routes["fast"] = config.Route(name="Quick check", members=["glm"])
        config.sync_skills(s)
        path = self.home / ".agents/skills/fast"
        self.assertIn('route="fast"', (path / "SKILL.md").read_text())
        self.assertIn("allow_implicit_invocation: false", (path / "agents/openai.yaml").read_text())
        s.routes["fast"].enabled = False
        config.sync_skills(s)
        self.assertFalse((path / "SKILL.md").exists())
        with self.assertRaises(ValueError):
            self.plan("fast")
        s.routes["fast"].enabled = True
        config.sync_skills(s)
        self.assertTrue((path / "SKILL.md").exists())

    def test_registration_preserves_settings(self):
        f = self.home / ".codex/config.toml"
        initial = '# keep\n[mcp_servers.other]\ncommand = "other"\n'
        config.atomic(f, initial)
        config.register("/bin/demo")
        config.register("/bin/demo")
        self.assertTrue(f.read_text().startswith(initial))
        self.assertEqual(f.read_text().count("[mcp_servers.agent-routes]"), 1)
        with self.assertRaises(ValueError):
            config.register("/bin/different")

    def test_unsafe_input(self):
        for name in (
            "../escape",
            "/outside",
            ".git/index",
            ".env.prod",
            "a/private.key",
            ".codex/notes",
            "credentials.json",
        ):
            self.assertFalse(workspace.safe(name))
        with self.assertRaises(ValueError):
            jobs.directory("../tmp")
        with self.assertRaises(ValueError):
            config.Settings.model_validate(
                {"targets": {}, "routes": {"../other": {"name": "x", "members": ["x"]}}}
            )

    def fixture(self):
        here = self.repo
        workspace.git(here, "init", "--template=")
        (here / "x").write_text("old\n")
        (here / "y").write_text("delete\n")
        (here / ".env").write_text("skip\n")
        workspace.git(here, "add", ".")
        workspace.git(
            here, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "base"
        )
        (here / "x").write_text("dirty\n")
        (here / "y").unlink()
        (here / "z").write_text("new\n")
        (here / "outside").symlink_to(self.home / "config.json")

    def test_review_contains_untracked_and_deletions(self):
        self.fixture()
        workspace.prepare(self.batch, self.repo, "HEAD")
        body = (self.batch / "changes.diff").read_text()
        for value in ("-delete", "+new", "+dirty"):
            self.assertIn(value, body)
        self.assertNotIn(".env", body)
        self.assertFalse((self.batch / "source/outside").is_symlink())

    def test_patch_preserves_dirty_base(self):
        self.fixture()
        start = workspace.prepare(self.batch, self.repo, None)
        job = self.batch / "1"
        tree = job / "workspace"
        shutil.copytree(self.batch / "source", tree)
        (tree / "x").write_text("fixed\n")
        with self.assertRaisesRegex(ValueError, "outside"):
            workspace.finish(self.batch, job, start, ["z"])
        self.assertEqual(workspace.finish(self.batch, job, start, ["x"])[0], ["x"])
        workspace.git(self.repo, "apply", "--check", str(job / "changes.patch"))
        self.assertEqual((self.repo / "x").read_text(), "dirty\n")
        (tree / "link").symlink_to(self.repo)
        with self.assertRaises(ValueError):
            workspace.finish(self.batch, job, start, ["link"])

    def test_cancel_one_worker(self):
        self.fixture()
        self.enterContext(patch.object(jobs.permissions, "assess", return_value={
            key: jobs.permissions.Recipient("mock", "Unknown") for key in ("glm", "neon")
        }))
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-mixed", self.repo, "review", [Task(goal="independent reviews")])

        async def fake(job, info):
            if job.name == "1":
                await asyncio.sleep(10)
            config.write_json(job / "result.json", {"report": "verified"})

        async def check():
            pending = asyncio.create_task(jobs.work(run["id"]))
            await asyncio.sleep(0.1)
            jobs.cancel(run["id"], 1)
            await asyncio.wait_for(pending, 2)

        with patch.object(jobs, "execute", fake):
            asyncio.run(check())
        self.assertEqual([w["state"] for w in jobs.status(run["id"])["workers"]], ["cancelled", "done"])
        self.assertEqual(jobs.result(run["id"], 2)["report"], "verified")

    def test_proposal_needs_human_and_never_overwrites(self):
        profile = self.home / ".hermes/profiles/work"
        profile.mkdir(parents=True)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            run = jobs.start("work-glm", self.repo, "review", [Task(goal="review")])["id"]
        jobs.event(jobs.directory(run, 1), "state", state="done")
        dest = profile / "skills/check-tests/SKILL.md"
        jobs.propose(run, 1, "check-tests", "Read test failures", "Inspect a failing test.")
        self.assertFalse(dest.exists())
        jobs.decide(run, 1, True)
        self.assertIn("Inspect a failing test.", dest.read_text())
        with self.assertRaises(ValueError):
            jobs.decide(run, 1, True)

    def test_acp_filters_and_drift(self):
        frames = []
        agent = Agent(None, lambda kind, **data: frames.append((kind, data)))
        agent.update({"sessionUpdate": "agent_thought_chunk", "content": {"text": "hidden"}})
        agent.update({"sessionUpdate": "tool_call", "kind": "edit", "rawInput": {"text": "hidden"}})
        self.assertNotIn("hidden", json.dumps(frames))
        agent.selected["model"] = "expected"
        with self.assertRaises(ProtocolError):
            agent.update(
                {
                    "sessionUpdate": "config_option_update",
                    "configOptions": [{"id": "model", "currentValue": "other"}],
                }
            )


if __name__ == "__main__":
    unittest.main()
