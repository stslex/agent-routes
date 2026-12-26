"""Isolated tests for task identity labels and ACP tool activity tracking."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history, jobs
from agent_routes.acp import Agent
from agent_routes.jobs import Task


def send(agent, update_kind, call_id, status, **extra):
    agent.update({"sessionUpdate": update_kind, "toolCallId": call_id, "status": status, **extra})


class ActivityTest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = home / "project"
        self.repo.mkdir()
        self.enterContext(patch.multiple(config, HOME=home, CONFIG=home / "config.json"))
        self.enterContext(patch.multiple(history, STATE=home / "state", RUNS=home / "runs"))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(home / ".codex")}))
        s = config.defaults()
        s.tray = False
        s.projects[str(self.repo)] = True
        config.save(s)

    def start(self, route, phase, tasks):
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            return jobs.start(route, self.repo, phase, tasks)

    def status_raw(self, run, worker=1):
        return (jobs.directory(run["id"], worker) / "status.json").read_text()

    def assert_clean(self, blob, *secrets):
        for secret in secrets:
            self.assertNotIn(secret, blob)

    def test_task_title_and_fallbacks(self):
        self.assertEqual(
            (Task(goal="x").title, Task(goal="x", title="a" * 80).title), ("", "a" * 80)
        )
        for bad in ("a" * 81, "first\nsecond", "first\rsecond", "/private/task", "token=private"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Task(goal="x", title=bad)
        tasks = [
            Task(goal="SECRET_1", title="  Fix login bug  ", paths=["src/auth.py"]),
            Task(goal="SECRET_2", paths=["hidden_dir/nested/Widget.qml"]),
        ]
        run = self.start("work-mixed", "implement", tasks)
        self.assertEqual(run["project"], str(self.repo))
        w1_raw, w2_raw = self.status_raw(run, 1), self.status_raw(run, 2)
        w1, w2 = json.loads(w1_raw)["task"], json.loads(w2_raw)["task"]
        self.assertEqual(([w["task"] for w in run["workers"]], w1), ([w1, w2], "Fix login bug"))
        self.assertRegex(w2, r"(?i)\A(edit|implement)[: ]+Widget\.qml\Z")
        self.assert_clean(w1_raw, "SECRET_1", str(self.repo))
        self.assert_clean(w2_raw, "SECRET_2", "hidden_dir", "nested", str(self.repo))
        for phase, title, token in (("review", "   ", "review"), ("investigate", "", "investigat")):
            raw = self.status_raw(
                self.start("work-glm", phase, [Task(goal=f"SECRET_{phase}", title=title)])
            )
            task = json.loads(raw)["task"]
            self.assertTrue(isinstance(task, str) and 0 < len(task) <= 80 and token in task.lower())
            self.assertNotRegex(task, r"[\x00-\x1f/\\]")
            self.assert_clean(raw, f"SECRET_{phase}", str(self.repo))

    def test_acp_enum_mcp_and_interleaved_ids(self):
        frames = []
        agent = Agent(None, lambda kind, **data: frames.append((kind, data)))
        for i, kind in enumerate(("edit", "search", "execute", "mcp")):
            send(agent, "tool_call", f"k-{i}", "in_progress", kind=kind, title=f"RAW_{kind}")
            self.assertEqual((frames[-1][0], frames[-1][1]["tool"]), ("tool", kind))
        for cid, want, extra in (
            ("rd", "read", {"kind": "read", "title": "Read simcpu.py RAW_READ"}),
            ("m1", "mcp", {"kind": "other", "title": "MCP: docs/search RAW_MCP_1"}),
            ("m2", "mcp", {"title": "mcp:docs/get RAW_MCP_2"}),
        ):
            send(agent, "tool_call", cid, "in_progress", **extra)
            self.assertEqual((frames[-1][0], frames[-1][1]["tool"]), ("tool", want))
        updates = (("k-0", "edit", {}), ("m1", "mcp", {}), ("rd", "read", {"title": "RAW_UPD"}))
        for cid, want, extra in updates:
            send(agent, "tool_call_update", cid, "completed", **extra)
            self.assertEqual((frames[-1][1]["tool"], frames[-1][1]["status"]), (want, "completed"))
        before = len(frames)
        send(agent, "tool_call_update", "unknown", "failed")
        if len(frames) > before:
            self.assertEqual(frames[-1][1]["status"], "failed")
            self.assertNotIn("unknown", frames[-1][1]["tool"])
        self.assert_clean(json.dumps(frames), "RAW_", "docs/search", "docs/get", "simcpu.py")

    def test_redact_before_truncation_and_normalize_tool_status(self):
        marker = "AI" + "za" + "x" * 25
        task = Task(goal="fix", paths=["a" * 60 + marker + ".txt"])
        run = self.start("work-glm", "implement", [task])
        self.assertNotIn(marker[:8], self.status_raw(run))
        frames = []
        agent = Agent(None, lambda kind, **data: frames.append(data))
        for raw, canonical in [
            ("done", "completed"),
            ("canceled", "cancelled"),
            ("error", "failed"),
            ("denied", "failed"),
            ("rejected", "failed"),
        ]:
            send(
                agent,
                "tool_call",
                raw,
                raw,
                kind="read",
                locations=[{"path": "/project/" + "a" * 145 + marker}],
            )
            self.assertNotIn(marker[:8], str(frames[-1]))
            self.assertEqual(frames[-1]["status"], canonical)

    def test_acp_sparse_updates_and_no_leakage(self):
        task = Task(goal="SECRET_PROMPT", title="Track edits", paths=["src/app.py"])
        run = self.start("work-glm", "implement", [task])
        worker = jobs.directory(run["id"], 1)
        frames = []

        def emit(kind, **data):
            frames.append((kind, data))
            jobs.event(worker, kind, **data)

        agent = Agent(None, emit)
        send(
            agent,
            "tool_call",
            "c1",
            "pending",
            kind="edit",
            title="Edit RAW_TITLE",
            locations=[{"path": "/project/src/app.py"}, {"path": "/etc/passwd"}],
            rawInput={"prompt": "RAW_INPUT", "auth": "Bearer example-marker"},
            rawOutput={"key": "RAW_RESPONSE"},
            content=[{"type": "text", "text": "RAW_BODY"}],
        )
        for status in ("in_progress", "completed"):
            send(agent, "tool_call_update", "c1", status)
        got = [(k, d["tool"], d["status"]) for k, d in frames]
        self.assertEqual(
            got, [("tool", "edit", s) for s in ("pending", "in_progress", "completed")]
        )
        self.assertEqual(frames[0][1]["files"], ["src/app.py"])
        raw_status, raw_events = self.status_raw(run), (worker.parent / "events.jsonl").read_text()
        s = json.loads(raw_status)
        self.assertEqual(
            (s["task"], s["tool"], s["tool_status"]), ("Track edits", "edit", "completed")
        )
        leaks = (
            "SECRET_PROMPT",
            "RAW_",
            "example-marker",
            "RAW_RESPONSE",
            "/etc/passwd",
            "/project/",
        )
        self.assert_clean(
            "\n".join((json.dumps(frames), raw_status, raw_events)), *leaks, str(self.repo)
        )
