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

from agent_routes import config, history, jobs, panel, reports, server, workspace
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

    def test_phase_effort_fallback_overrides_and_provider_constraints(self):
        phases = ("implement", "investigate", "review")
        target = self.settings.targets["glm"]
        self.assertEqual([target.level(p) for p in phases], ["high", "max", "max"])
        target.phase_effort = {"investigate": "medium"}
        self.assertEqual([target.level(p) for p in phases], ["high", "medium", "max"])
        target.phase_effort = dict(zip(phases, ("low", "medium", "high"), strict=True))
        for phase in phases:
            tasks = [Task(goal="check", paths=["x"] if phase == "implement" else [])]
            self.assertEqual(self.plan("work-glm", phase, tasks)[0]["level"], target.phase_effort[phase])
        for kind, model, override in (
            ("codex", "demo", {"review": "max"}),
            ("hermes", "demo", {"investigate": "default"}),
            ("zai", "zai/demo", {"implement": "low"}),
            ("agy", "demo", {"analysis": "low"}),
            ("opencode", "office/demo", {"review": "unknown"}),
        ):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                config.Target(kind=kind, model=model, name="Test", phase_effort=override)
        with self.assertRaisesRegex(ValueError, "xhigh"):
            config.Target(kind="hermes", codex_login=True, model="demo", name="Test",
                          phase_effort={"investigate": "max"})

    def test_specialization_focus_only_on_full_review(self):
        route = self.settings.routes["work-mixed"]
        self.assertEqual((route.review_policy, route.review_mode), ("always", "independent"))
        route.review_roles = {"neon": "architecture", "glm": "correctness"}
        self.assertEqual([s["review_role"] for s in self.plan("work-mixed")], [None, None])
        route.members.reverse()
        route.review_mode = "specialized"
        route.review_policy = "manual"
        specs = self.plan("work-mixed")
        self.assertEqual([s["review_role"] for s in specs], ["architecture", "correctness"])
        self.assertEqual(specs[0]["task"], specs[1]["task"])
        for spec in specs:
            text = jobs.prompt({"phase": "review"}, spec)
            self.assertIn("review the full change", text)
            self.assertIn(jobs.REVIEW_FOCUS[spec["review_role"]], text)
            self.assertIn(reports.INSTRUCTIONS, text)
        tasks = [Task(goal="check")] * 2
        for spec in self.plan("work-mixed", "investigate", tasks):
            self.assertIsNone(spec["review_role"])
            self.assertNotIn("Your focus", jobs.prompt({"phase": "investigate"}, spec))
        for field in ({"review_roles": {"other": "testing"}}, {"review_roles": {"glm": "ignore"}},
                      {"review_policy": "never"}, {"review_mode": "partial"}):
            with self.subTest(field=field), self.assertRaises(ValueError):
                config.Route(name="Test", members=["glm"], **field)

    def test_review_scope_is_actual_shared_filtered_diff(self):
        self.fixture()
        route = self.settings.routes["work-mixed"]
        route.review_mode = "specialized"
        route.review_roles = {"neon": "performance"}
        config.save(self.settings)
        seen = []

        async def inspect_diff(job, info):
            diff = (job.parent / "changes.diff").read_bytes()
            seen.append((info["snapshot"], diff))
            config.write_json(job / "result.json", {"report": "[]"})

        with (
            patch.object(jobs.permissions, "assess", return_value={
                key: jobs.permissions.Recipient("mock", "Unknown") for key in route.members
            }),
            patch.object(jobs.sandbox, "backend"), patch.object(jobs, "launch_cli"),
            patch.object(jobs, "execute", inspect_diff),
        ):
            run = jobs.start("work-mixed", self.repo, "review", [Task(goal="check")])
            self.assertNotIn("diff_bytes", run)
            asyncio.run(jobs.work(run["id"]))
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])
        size = len(seen[0][1])
        self.assertGreater(size, 0)
        self.assertNotIn(b".env", seen[0][1])
        final = jobs.status(run["id"])
        self.assertEqual(final["diff_bytes"], size)
        self.assertEqual([w["diff_bytes"] for w in final["workers"]], [size, size])
        self.assertEqual([w["review_role"] for w in final["workers"]], [None, "performance"])
        self.assertFalse((jobs.directory(run["id"]) / "changes.diff").exists())
        for compact in (True, False):
            result = jobs.result(run["id"], 2, compact=compact)
            self.assertEqual((result["diff_bytes"], result["review_role"]), (size, "performance"))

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

    def test_compact_review_stays_blind_and_preserves_full_report(self):
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            key = jobs.start("work-mixed", self.repo, "review", [Task(goal="review")])["id"]
        first, second = (jobs.directory(key, i) for i in (1, 2))
        finding = {"severity": "high", "path": "src/main.py", "line": 2, "risk": "Crash",
                   "evidence": "Unsafe read", "reproduction": "Pass an empty file"}
        raw = json.dumps([finding])
        config.write_json(first / "result.json", {"report": raw})
        jobs.event(first, "state", state="done")
        for compact in (True, False):
            with self.assertRaisesRegex(server.ToolError, "independent reviewers"):
                server.routes_result(key, 1, compact=compact)
        self.assertNotIn("reviewSummary", panel.inspect(key, 1))
        jobs.event(second, "state", state="failed", error="Stopped")
        summary = server.routes_result(key, 1, compact=True)
        self.assertTrue(summary["review_incomplete"])
        self.assertEqual((summary["completed"], summary["count"]), (1, 2))
        self.assertEqual((summary["worker"], summary["name"]), (1, "Hermes"))
        self.assertEqual(summary["finding_count"], 1)
        self.assertEqual(server.routes_result(**summary["details"]), server.routes_result(key, 1))
        self.assertNotIn("evidence", summary["findings"][0])
        self.assertNotIn("report", summary)
        self.assertEqual(panel.inspect(key, 1)["reviewSummary"], "1 finding")
        rendered = panel.inspect(key, 1)["report"]
        self.assertIn("HIGH · src/main.py:2", rendered)
        self.assertIn("Evidence · Unsafe read", rendered)
        self.assertIn("Reproduce · Pass an empty file", rendered)
        self.assertEqual(server.routes_result(key, 1)["report"], raw)
        self.assertEqual(server.routes_result(key, 2, compact=True)["state"], "failed")
        for value, expected in (("[]", "valid"), ("no issues", "invalid"), ("", "missing")):
            config.write_json(first / "result.json", {"report": value})
            result = server.routes_result(key, 1, compact=True)
            self.assertEqual(result["report_status"], expected)
            self.assertEqual(result["finding_count"], 0 if expected == "valid" else None)
        (first / "result.json").unlink()
        self.assertEqual(server.routes_result(key, 1, compact=True)["report_status"], "missing")

    def test_review_adapters_redact_values_and_keep_json_after_progress(self):
        raw = json.dumps([{
            "severity": "medium", "path": "a.py", "line": 7, "risk": "Bearer\tfixture-one",
            "evidence": "unchanged", "reproduction": "token=fixture-two",
        }], separators=(",", ":"))
        agent = Agent(None, lambda *a, **k: None)
        agent.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Reading"}})
        agent.update({"sessionUpdate": "tool_call", "toolCallId": "1", "kind": "read"})
        for chunk in (raw[:5], raw[5:]):
            agent.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": chunk}})
        with patch.object(agent, "call", return_value={"stopReason": "end_turn"}):
            stored = asyncio.run(agent.prompt("check", review=True))
        decoder = Decoder("codex", lambda *a, **k: None)
        decoder.feed({"type": "item.completed", "item": {"type": "agent_message", "text": raw}})
        self.assertEqual(stored, decoder.finish())
        self.assertNotIn("fixture", stored)
        self.assertEqual(json.loads(stored)[0]["evidence"], "unchanged")
        for report in (raw, stored):
            self.assertEqual(reports.summarize(report)["findings"][0]["risk"], "[redacted]")

    def test_compact_long_poll_tracks_filtered_lines_and_rechecks_access(self):
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            key = jobs.start("work-glm", self.repo, "review", [Task(goal="review")])["id"]
        worker = jobs.directory(key, 1)
        jobs.event(worker, "usage", used=1, size=5)

        async def finish(delay):
            jobs.event(worker, "permission_denied")
            jobs.event(worker, "state", state="failed", error="No access")

        with patch.object(server.asyncio, "sleep", finish):
            page = asyncio.run(server.routes_events(key, limit=1, wait_seconds=5, compact=True))
        self.assertTrue(page["more"])
        self.assertEqual(page["cursor"], 2)
        self.assertEqual(page["events"][0]["event"], "permission_denied")
        last = asyncio.run(server.routes_events(key, after=2, compact=True))
        self.assertEqual(last["events"][0]["error"], "No access")
        self.assertEqual(len(asyncio.run(server.routes_events(key))["events"]), 3)
        self.settings.projects.clear()
        config.save(self.settings)
        with self.assertRaisesRegex(ValueError, "Unknown run"):
            asyncio.run(server.routes_events(key, compact=True))
        with self.assertRaisesRegex(ValueError, "Unknown run"):
            server.routes_result(key, 1, compact=True)

    def test_compact_cursor_handles_hidden_tail_and_interrupted_write(self):
        run, worker = self.token_worker()
        self.assertEqual(jobs.events(run, 4, 1, compact=True), {"events": [], "cursor": 4, "more": False})
        jobs.event(worker, "ready", model="fixture", effort="high")
        jobs.event(worker, "tool", tool="read", files=[], status="completed")
        jobs.event(worker, "usage", used=1, size=3)
        jobs.event(worker, "tokens", turn=1, input_tokens=7, output_tokens=2)
        log = worker.parent / "events.jsonl"
        with log.open("ab") as f:
            f.write(b'{"event":"future","note":"\xc3')
        page = jobs.events(run, 0, 1, compact=True)
        self.assertEqual([row["event"] for row in page["events"]], ["ready"])
        self.assertEqual(page["cursor"], 4)
        self.assertFalse(page["more"])
        self.assertEqual(jobs.events(run, 1, 1, compact=True), {"events": [], "cursor": 4, "more": False})
        with log.open("ab") as f:
            f.write(b'\xa9"}\n')
        self.assertEqual(jobs.events(run, 4, 1, compact=True)["events"][0]["event"], "future")
        self.assertEqual(len(jobs.events(run, 0, 10)["events"]), 5)
        for state in ("running", "failed", "cancelled", "completed"):
            jobs.event(worker, "tool", tool="read", files=[], status=state)
        page = jobs.events(run, 5, 1, compact=True)
        self.assertTrue(page["more"])
        self.assertEqual((page["cursor"], page["events"][0]["status"]), (7, "failed"))
        page = jobs.events(run, page["cursor"], 1, compact=True)
        self.assertEqual((page["cursor"], page["events"][0]["status"]), (9, "cancelled"))
        self.assertFalse(page["more"])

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

    def test_selected_member_order_and_competing_candidates(self):
        self.settings.targets["other"] = self.settings.targets["glm"].model_copy()
        self.settings.routes["team"] = config.Route(name="Team", members=["glm", "other", "neon"], limit=3)
        members = ["neon", "glm"]
        tasks = [Task(goal=name, paths=[name]) for name in ("one", "two", "three")]
        args = (self.settings, self.repo, "team", "implement")
        assigned = jobs.plan(*args, tasks, members=members)
        self.assertEqual([j["integration"] for j in assigned], ["neon", "glm", "neon"])
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            jobs.plan(*args, tasks[:1] * 2, members=members)
        with self.assertRaisesRegex(ValueError, "at least two"):
            jobs.plan(*args, tasks[:1], competing=True, members=["glm"])
        candidates = jobs.plan(*args, tasks[:1], competing=True, members=members)
        self.assertEqual([j["integration"] for j in candidates], members)
        self.assertEqual([j["task"] for j in candidates], [tasks[0].model_dump()] * 2)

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
