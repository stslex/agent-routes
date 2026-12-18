"""Contract tests for the bar using synthetic jobs."""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_routes import bar, history, jobs


def run(key, *states, phase="implement"):
    return {
        "id": key,
        "name": "Mixed",
        "phase": phase,
        "created": 1000,
        "project": "/private/repository",
        "workers": [
            {
                "worker": i,
                "name": "Worker",
                "effort": "xhigh",
                "state": state,
                "updated": 1018.25,
                "model": "private-model",
            }
            for i, state in enumerate(states, 1)
        ],
    }


class TestBar(unittest.TestCase):
    def test_idle(self):
        self.assertEqual(
            bar.summarize([], 0), {"active": 0, "failed": 0, "phase": "idle", "workers": []}
        )
        recent = bar.summarize([run("a", "done", "cancelled")], 1300)
        self.assertEqual(recent["phase"], "idle")
        self.assertEqual([w["elapsed"] for w in recent["workers"]], [18, 18])

    def test_active_first(self):
        runs = [
            run("a", "done", "cancelled", phase="review"),
            run("b", "failed", "working", "queued"),
            run("c", "connecting", "done", "interrupted", phase="investigate"),
        ]
        result = bar.summarize(runs, 1100)
        self.assertEqual((result["active"], result["failed"], result["phase"]), (3, 0, "implement"))
        self.assertEqual(
            [(w["run"], w["worker"]) for w in result["workers"]],
            [("b", 2), ("c", 1), ("b", 3), ("a", 1), ("a", 2), ("b", 1)],
        )

    def test_running_phase_precedes_newer_queued_batches(self):
        batches = [run("a", "queued", phase="review"), run("b", "queued"), run("c", "working")]
        batches[0]["created"] += 1
        result = bar.summarize(batches, 1100)
        self.assertEqual(result["phase"], "implement")
        self.assertEqual([row["run"] for row in result["workers"]], ["c", "b", "a"])

    def test_never_truncate_active(self):
        runs = [
            run("a", "done", "queued", "preparing", "connecting", "working"),
            run("b", "working", "queued", "preparing", "failed"),
        ]
        result = bar.summarize(runs, 1200)
        self.assertEqual((result["active"], len(result["workers"])), (7, 7))

    def test_only_newest_failures(self):
        snapshot = bar.summarize(
            [run("a", "failed", "interrupted", "cancelled"), run("b", "failed")], 1200
        )
        self.assertEqual(snapshot["failed"], 2)

    def test_privacy_and_elapsed(self):
        batch = run("a", "working", "failed")
        batch["workers"][0].update(
            tool="edit",
            files=["private/example.py", "private/other"],
            prompt="private task",
            error="private error",
        )
        result = bar.summarize([batch], 1045.25)
        self.assertEqual(set(result), {"active", "failed", "phase", "workers"})
        self.assertEqual(
            result["workers"][0],
            {
                "run": "a",
                "worker": 1,
                "route": "Mixed",
                "name": "Worker",
                "phase": "implement",
                "state": "working",
                "effort": "xhigh",
                "tool": "edit",
                "file": "example.py",
                "elapsed": 45,
            },
        )
        self.assertEqual(result["workers"][1]["elapsed"], 18)
        self.assertNotIn("private", json.dumps(result))

    def test_legacy_tools_and_labels_are_filtered(self):
        batch = run("a", "working")
        entry = batch["workers"][0]
        entry.update(tool="untrusted-legacy-value", task="Fix \x1b[31mred", tool_status="denied")
        for detailed in (False, True):
            row = bar.summarize([batch], 1050, details=detailed)["workers"][0]
            self.assertEqual(row["tool"], "tool")
            if detailed:
                self.assertEqual(row["task"], "Implementation · a")
                self.assertEqual(row["toolStatus"], "failed")

    def test_independent_worker_tails_and_partial_writes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bar.history, "RUNS", Path(tmp)):
            key = "b" * 16
            batch = run(key, "working", "working")
            folder = Path(tmp) / key
            folder.mkdir()
            path = folder / "events.jsonl"

            def event(worker, when):
                return json.dumps(
                    {
                        "worker": worker,
                        "event": "tool",
                        "time": when,
                        "tool": "read",
                        "status": "done",
                        "files": ["src/one.py"],
                    }
                )

            path.write_text(
                event(1, 1)
                + "\n"
                + "".join(event(2, i) + "\n" for i in range(1100))
                + event(1, float("nan"))
                + "\n"
                + event(1, 2)
            )
            batch["workers"][0]["usage"] = {"size": 128000}
            first, second = bar.summarize([batch], 1050, details=True)["workers"]
            self.assertEqual(first["size"], 0)
            self.assertEqual([s["time"] for s in first["steps"]], [1])
            self.assertEqual([s["time"] for s in second["steps"]], [1099, 1098, 1097, 1096, 1095])
            steps, total = bar.activity.event_window(key, 2)
            self.assertEqual((len(steps), total), (100, 1100))
            with path.open("a") as out:
                out.write("\n")
            self.assertEqual(bar.activity.event_window(key, 1)[1], 2)
            path.write_text(event(1, 3) + "\n")
            self.assertEqual(bar.activity.event_window(key, 1)[1], 1)
            self.assertEqual(bar.activity.event_window(key, 2), ([], 0))

    def test_details_are_local_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bar.history, "RUNS", Path(tmp)):
            key = "a" * 16
            batch = run(key, "working", "done")
            worker = batch["workers"][0]
            worker.update(
                task="Polish the search overlay",
                prompt="private",
                tool="mcp",
                tool_status="in_progress",
                usage={"used": 20, "size": 80},
                tokens={"turns": 1, "input_tokens": 123, "output_tokens": 0, "partial": False},
                error="private",
            )
            folder = Path(tmp) / key
            folder.mkdir()
            path = folder / "events.jsonl"

            def event(i):
                return (
                    json.dumps(
                        {
                            "event": "tool",
                            "worker": 1,
                            "time": i,
                            "tool": "read",
                            "status": "completed",
                            "rawInput": "private",
                            "files": ["private/test.py"],
                        }
                    )
                    + "\n"
                )

            path.write_text(
                "x" * 70000 + "\n" + "".join(event(i) for i in range(7)) + '{"event":"tool"'
            )
            compact = bar.summarize([batch], 1050)["workers"][0]
            self.assertNotIn("task", compact)
            self.assertNotIn("tokens", compact)
            data = bar.summarize([batch], 1050, details=True)
            self.assertNotIn("private", json.dumps(data))
            first, old = data["workers"]
            self.assertNotIn("tokens", first)
            self.assertEqual(
                (first["project"], first["task"]), ("repository", "Polish the search overlay")
            )
            self.assertEqual(
                (first["toolStatus"], first["used"], first["size"]), ("in_progress", 20, 80)
            )
            self.assertEqual([s["time"] for s in first["steps"]], [6, 5, 4, 3, 2])
            self.assertEqual(first["steps"][0]["file"], "test.py")
            self.assertEqual(old["task"], "Implementation · aaaaaa")
            self.assertEqual(old["steps"], [])
            worker["task"] = "/private/repository"
            self.assertNotIn("private", json.dumps(bar.summarize([batch], 1050, details=True)))

    def test_missing_optional_data(self):
        batch = run("b", "queued", "working", "done")
        batch["workers"][1].update(tool=None, files=None)
        batch["workers"][2].update(files=[])
        for w in bar.summarize([batch], 950)["workers"]:
            self.assertEqual((w["tool"], w["file"]), ("", ""))
        self.assertEqual(bar.summarize([batch], 950)["workers"][0]["elapsed"], 0)

    def test_watch_does_not_repeat_idle_snapshots(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(bar.history, "RUNS", Path(tmp)),
            patch.object(bar.time, "monotonic", return_value=42),
            patch.object(history, "_entries", wraps=history._entries) as scan,
            patch.object(bar.time, "sleep", side_effect=[None, KeyboardInterrupt]),
            patch("builtins.print") as output,
            self.assertRaises(KeyboardInterrupt),
        ):
            bar.emit(True)
        scan.assert_called_once_with()
        output.assert_called_once()

    def test_read_only_probe(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bar.history, "RUNS", Path(tmp)):
            key = "a" * 16
            batch = Path(tmp) / key
            (batch / "1").mkdir(parents=True)
            data = run(key, "working")
            (batch / "1/status.json").write_text(json.dumps(data.pop("workers")[0]))
            (batch / "run.json").write_text(json.dumps(dict(data, count=1)))
            lock = batch / "running"
            self.assertTrue(bar.history.status(key)["finished"])
            self.assertFalse(lock.exists())
            with lock.open("w") as writer:
                fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lock.chmod(0o400)
                self.assertFalse(bar.history.status(key)["finished"])
            self.assertEqual(bar.history.status(key)["workers"][0]["state"], "interrupted")
            self.assertEqual(json.loads((batch / "1/status.json").read_text())["state"], "working")

    def test_pipe_closed(self):
        reader, writer = os.pipe()
        os.close(reader)
        with tempfile.TemporaryDirectory() as tmp, os.fdopen(writer, "wb") as stream:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "agent_routes", "bar"],
                env=dict(os.environ, XDG_STATE_HOME=tmp),
                check=False,
                stdout=stream,
                stderr=subprocess.PIPE,
            )
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_history_pruned_while_active(self):
        key = "a" * 16
        current = dict(run(key, "working"), finished=False)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(bar.history, "RUNS", Path(tmp)),
            patch.object(history, "_entries", side_effect=[([(1, key)], []), ([], [])]),
            patch.object(history, "status", side_effect=[current, FileNotFoundError]),
            patch.object(bar.time, "monotonic", return_value=42),
            patch.object(bar.time, "sleep", side_effect=[None, KeyboardInterrupt]),
            patch("builtins.print") as output,
            self.assertRaises(KeyboardInterrupt),
        ):
            bar.emit(True)
        self.assertEqual(
            [json.loads(call.args[0])["active"] for call in output.call_args_list], [1, 0]
        )

    def test_missing_status_skipped_only_in_list(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(bar.history, "RUNS", Path(tmp)):
            batch = Path(tmp) / ("b" * 16)
            batch.mkdir()
            (batch / "run.json").write_text('{"count": 1}')
            self.assertEqual(bar.history.recent(), [])
            with self.assertRaises(FileNotFoundError):
                bar.history.status(batch.name)

    def test_skill_proposal_keeps_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "1"
            job.mkdir()
            batch = run("a", "working")
            status = job / "status.json"
            status.write_text(json.dumps(batch["workers"][0]))
            with patch.object(jobs.time, "time", side_effect=[1015, 4600]):
                jobs.event(job, "state", state="done")
                jobs.event(job, "state", proposal="pending")
            batch["workers"] = [json.loads(status.read_text())]
            self.assertEqual(bar.summarize([batch], 4601)["workers"][0]["elapsed"], 15)


class ActivityRunsTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(history, "RUNS", root / "runs"))
        self.clock = self.enterContext(patch.object(history.time, "monotonic", return_value=0))

    def write_run(self, index, *states, phase="implement"):
        batch = history.RUNS / f"{index:016x}"
        batch.mkdir(parents=True, exist_ok=True)
        data = run(batch.name, *states, phase=phase)
        for worker in data.pop("workers"):
            folder = batch / str(worker["worker"])
            folder.mkdir()
            (folder / "status.json").write_text(json.dumps(worker))
        meta = batch / "run.json"
        meta.write_text(json.dumps(dict(data, count=len(states))))
        os.utime(meta, (index, index))
        return batch

    def hold_lock(self, batch):
        lock = self.enterContext((batch / "running").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock

    def test_only_live_runs_are_polled_between_scans(self):
        old = self.write_run(1, "done", "working")
        self.hold_lock(old)
        self.write_run(2, "done")
        latest = self.write_run(3, "working")
        lock = self.hold_lock(latest)
        reader = history.ActivityRuns(limit=1)
        first = reader.read()
        self.assertEqual([r["id"] for r in first], [latest.name, old.name])
        self.assertEqual(len(first[1]["workers"]), 2)
        self.assertEqual([r["id"] for r in history.recent(limit=1)], [latest.name])

        jobs.event(old / "2", "state", state="done")
        with patch.object(history, "_entries", wraps=history._entries) as scan:
            self.assertEqual([r["id"] for r in reader.read()], [latest.name])
            self.assertFalse(first[1]["finished"])
            lock.close()
            self.assertEqual(reader.read()[0]["workers"][0]["state"], "interrupted")
            scan.assert_not_called()
        with patch.object(history, "status", wraps=history.status) as status:
            reader.read()
            status.assert_not_called()

    def test_interrupted_reviewer_marks_review_incomplete_without_changing_disk_or_bar(self):
        batch = self.write_run(1, "done", "working", phase="review")
        lock = self.hold_lock(batch)
        reader = history.ActivityRuns()
        self.assertFalse(reader.read()[0]["review_incomplete"])
        lock.close()
        result = reader.read()[0]
        self.assertTrue(result["review_incomplete"])
        self.assertEqual((result["completed"], result["count"]), (1, 2))
        self.assertNotIn("review_incomplete", history.read_json(batch / "run.json"))
        self.assertNotIn("review_incomplete", json.dumps(bar.summarize([result], 1050, details=True)))

    def test_review_finishing_during_lock_probe_is_not_cached_as_interrupted(self):
        batch = self.write_run(1, "done", "working", phase="review")
        lock = self.hold_lock(batch)
        read_json = history.read_json

        def finish_after_read(path):
            data = read_json(path)
            if path == batch / "2/status.json" and not lock.closed:
                jobs.event(batch / "2", "state", state="done")
                lock.close()
            return data

        reader = history.ActivityRuns()
        with patch.object(history, "read_json", side_effect=finish_after_read):
            result = reader.read()[0]
        self.assertEqual(result["completed"], 2)
        self.assertFalse(reader.read()[0]["review_incomplete"])

    def test_run_metadata_published_after_directory(self):
        reader = history.ActivityRuns()
        self.assertEqual(reader.read(), [])
        (history.RUNS / f"{1:016x}").mkdir(parents=True)
        self.assertEqual(reader.read(), [])
        self.clock.return_value = 1
        self.assertEqual(reader.read(), [])
        batch = self.write_run(1, "done")
        self.clock.return_value = 2
        self.assertEqual(reader.read()[0]["id"], batch.name)

    def test_completed_run_moves_to_front_after_snapshot_publication(self):
        slow = self.write_run(1, "working")
        self.hold_lock(slow)
        self.write_run(2, "failed")
        reader = history.ActivityRuns(limit=1)
        self.assertEqual(bar.summarize(reader.read(), 1100)["failed"], 1)
        os.utime(slow / "run.json", (3, 3))
        jobs.event(slow / "1", "state", state="done")
        runs = reader.read()
        self.assertEqual(runs, history.recent(limit=1))
        self.assertEqual(bar.summarize(runs, 1100)["failed"], 0)

    def test_reconciliation_skips_archived_runs_and_retries_failed_scan(self):
        for i in range(1, 21):
            self.write_run(i, "done")
        reader = history.ActivityRuns(limit=2)
        reader.read()
        self.clock.return_value = 12
        with patch.object(history, "read_json", wraps=history.read_json) as reads:
            reader.read()
            self.assertEqual(reads.call_count, 4)
        latest = self.write_run(21, "done")
        with patch.object(history, "status", side_effect=PermissionError), self.assertRaises(PermissionError):
            reader.read()
        self.assertEqual(reader.read()[0]["id"], latest.name)

    def test_bar_details_reconcile_after_log_removal(self):
        batch = self.write_run(1, "done")
        jobs.event(batch / "1", "tool", tool="read", files=["a.py"], status="done")

        def remove_log(_):
            if self.clock.return_value:
                raise KeyboardInterrupt
            (batch / "events.jsonl").unlink()
            self.clock.return_value = 61

        with (
            patch.object(bar.time, "sleep", side_effect=remove_log),
            patch("builtins.print") as output,
            self.assertRaises(KeyboardInterrupt),
        ):
            bar.emit(True, details=True)
        self.assertEqual(
            [len(json.loads(c.args[0])["workers"][0]["steps"]) for c in output.call_args_list],
            [1, 0],
        )

    def test_reconcile_finished_runs_and_invalidate_per_consumer(self):
        batch = self.write_run(1, "done")
        panel = history.ActivityRuns()
        indicator = history.ActivityRuns(refresh_seconds=60)
        for t in (0, 1):
            self.clock.return_value = t
            panel.read()
            indicator.read()
        jobs.event(batch / "1", "state", proposal="pending")
        panel.invalidate()
        self.assertEqual(panel.read()[0]["workers"][0]["proposal"], "pending")
        self.clock.return_value = 59
        self.assertNotIn("proposal", indicator.read()[0]["workers"][0])
        self.clock.return_value = 60
        self.assertEqual(indicator.read()[0]["workers"][0]["proposal"], "pending")

    def test_pruned_live_run_refills_recent_window(self):
        previous = self.write_run(1, "done")
        latest = self.write_run(2, "working")
        self.hold_lock(latest)
        reader = history.ActivityRuns(limit=1)
        self.assertEqual(reader.read()[0]["id"], latest.name)
        (latest / "1/status.json").unlink()
        self.assertEqual(reader.read()[0]["id"], previous.name)

    def test_bad_metadata_outside_recent_window_does_not_hide_older_work(self):
        old = self.write_run(1, "working")
        self.hold_lock(old)
        broken = self.write_run(2, "done") / "run.json"
        broken.write_text("{}")
        os.utime(broken, (2, 2))
        latest = self.write_run(3, "done")
        runs = history.ActivityRuns(limit=1).read()
        self.assertEqual([r["id"] for r in runs], [latest.name, old.name])

    def test_bar_keeps_older_active_run_and_newest_failure(self):
        old = self.write_run(1, "working", phase="review")
        self.hold_lock(old)
        for i in range(2, 7):
            self.write_run(i, "done")
        self.write_run(7, "failed")
        with patch("builtins.print") as output:
            bar.emit(False)
        snapshot = json.loads(output.call_args.args[0])
        self.assertEqual((snapshot["active"], snapshot["failed"], snapshot["phase"]), (1, 1, "review"))
        self.assertEqual([int(w["run"], 16) for w in snapshot["workers"]], [1, 7, 6, 5, 4, 3])
