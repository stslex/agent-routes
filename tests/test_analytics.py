"""Accounting and human review decisions use disposable, local history only."""

import fcntl
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from agent_routes import __main__, analytics, config, history, jobs, panel

FINDING = {
    "severity": "medium",
    "path": "private/file.py",
    "line": 2,
    "risk": "Private text",
    "evidence": "Details",
    "reproduction": "Steps",
}
RATE = {
    "budget": "OpenAI API",
    "integration": "first",
    "model": "demo",
    "since": "2021-01-01",
    "input": "2",
    "cached_input": "1",
    "output": "4",
}
TOKENS = {
    "input_tokens": 100,
    "cached_input_tokens": 30,
    "output_tokens": 10,
    "reasoning_output_tokens": 5,
    "turns": 1,
    "partial": False,
}


class AnalyticsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.multiple(config, HOME=self.home, CONFIG=self.home / "config.json")
        )
        self.enterContext(patch.object(history, "RUNS", self.home / "runs"))
        self.book = self.home / "accounting.json"
        self.key = "a" * 16
        self.session = panel.Session()

    def batch(
        self, *workers, key=None, phase="review", host="codex", created=1700000000
    ):
        batch = history.RUNS / (key or self.key)
        config.write_json(
            batch / "run.json",
            {
                "id": batch.name,
                "created": created,
                "count": len(workers),
                "phase": phase,
                "host": host,
                "project": "/private/source",
                "route": "mixed",
                "name": "Sensitive route name",
            },
        )
        for i, worker in enumerate(workers, 1):
            folder = batch / str(i)
            config.write_json(
                folder / "status.json",
                {
                    "worker": i,
                    "state": "done",
                    "updated": created + 100,
                    "finished_at": created + i * 5,
                    "integration": "first",
                    "name": "Private worker",
                    "model": "demo",
                    "budget": "OpenAI API",
                    "profile": "private-profile",
                    "task": "private-task",
                    **worker,
                },
            )
            config.write_json(folder / "result.json", {"report": json.dumps([FINDING])})
        return batch

    def cli(self, *args):
        with (
            patch.object(sys, "argv", ["agent-routes", *args]),
            redirect_stdout(io.StringIO()) as out,
        ):
            __main__.main()
        return out.getvalue()

    def test_grouped_durations_incomplete_reviews_and_missing_data(self):
        self.batch({"tokens": TOKENS}, {"tokens": TOKENS, "state": "failed"})
        self.batch(
            {
                "integration": "other",
                "budget": "ChatGPT account",
                "usage": {"used": 900, "size": 1000},
            },
            key="b" * 16,
            phase="implement",
        )
        data = json.loads(self.cli("analytics", "--json"))
        self.assertEqual(data, analytics.snapshot())
        self.assertEqual(data["totals"], data["routes"]["mixed"])
        row = data["totals"]
        self.assertEqual(
            (row["runs"], row["workers"], row["mean_seconds"]), (2, 3, 7.5)
        )
        self.assertEqual(
            (row["reviews"], row["incomplete_reviews"], row["unchecked"]), (1, 1, 1)
        )
        self.assertEqual((row["measured"], row["partial"], row["unknown"]), (1, 1, 1))
        self.assertEqual((row["input_tokens"], row["output_tokens"]), (200, 20))
        self.assertEqual(row["coverage"]["cached_input_tokens"], 2)
        self.assertEqual(data["integrations"]["first"]["runs"], 1)
        self.assertEqual(data["models"]["demo"]["workers"], 3)
        self.assertIsNone(data["budgets"]["ChatGPT account"]["input_tokens"])
        self.assertIsNone(row["estimated_api_usd"])
        self.assertNotIn("private", json.dumps(data).lower())
        self.assertNotIn("sensitive", self.cli("analytics").lower())
        self.assertEqual(
            self.session.handle({"action": "analytics"}), analytics.display()
        )

    def test_legacy_and_zero_counts_are_distinct(self):
        batch = self.batch(
            {"tokens": {"input_tokens": 0, "output_tokens": 0, "partial": False}}
        )
        path = batch / "1/status.json"
        old = history.read_json(path)
        for field in ("budget", "integration", "finished_at"):
            del old[field]
        config.write_json(path, old)
        data = analytics.snapshot()
        self.assertEqual(data["integrations"]["Unknown"]["input_tokens"], 0)
        self.assertIsNone(data["budgets"]["Unknown"]["cached_input_tokens"])
        self.assertIsNone(data["totals"]["mean_seconds"])
        self.assertEqual(data["totals"]["timed_runs"], 0)

    def test_decisions_are_separate_resettable_and_bound_to_report(self):
        batch = self.batch({}, {})
        original = (batch / "1/result.json").read_bytes()
        first = json.loads(self.cli("findings", self.key, "1"))["findings"][0]
        self.assertEqual(first["decision"], "unchecked")
        self.cli("findings", self.key, "1", "--set", first["id"], "confirmed")
        other = panel.inspect(self.key, 2)["findings"][0]
        self.session.handle(
            {
                "action": "setFinding",
                "run": self.key,
                "worker": 2,
                "id": other["id"],
                "decision": "duplicate",
            }
        )
        totals = analytics.snapshot()["totals"]
        self.assertEqual(
            (totals["confirmed"], totals["duplicate"], totals["unchecked"]), (1, 1, 0)
        )
        self.assertEqual((batch / "1/result.json").read_bytes(), original)
        self.assertNotIn("Private", (batch / "1/decisions.json").read_text())
        analytics.set_finding(self.key, 2, other["id"], "false_positive")
        self.assertEqual(analytics.snapshot()["totals"]["false_positive"], 1)
        analytics.set_finding(self.key, 2, other["id"], "unchecked")
        self.assertEqual(analytics.snapshot()["totals"]["unchecked"], 1)
        config.write_json(
            batch / "1/result.json", {"report": json.dumps([dict(FINDING, line=7)])}
        )
        with self.assertRaisesRegex(ValueError, "changed"):
            analytics.set_finding(self.key, 1, first["id"], "confirmed")
        self.assertEqual(analytics.snapshot()["totals"]["unchecked"], 2)

    def test_locked_reviews_do_not_load_or_label_findings(self):
        self.batch({}, {"state": "working"}, created=time.time())
        with patch.object(analytics, "_report", side_effect=AssertionError):
            data = analytics.snapshot()
            self.assertEqual(data["active"], 1)
            self.assertEqual(data["totals"]["workers"], 0)
            self.assertNotIn("findings", panel.inspect(self.key, 1))
            with self.assertRaisesRegex(ValueError, "completed"):
                analytics.set_finding(self.key, 1, "abc", "confirmed")
        self.assertFalse((history.RUNS / self.key / "1/decisions.json").exists())

    def test_bad_metadata_does_not_hide_other_runs_or_the_original_report(self):
        batch = self.batch({})
        broken = self.batch({}, key="d" * 16)
        path = broken / "run.json"
        data = history.read_json(path)
        del data["route"]
        config.write_json(path, data)
        (batch / "1/decisions.json").write_text("bad")
        details = panel.inspect(self.key, 1)
        self.assertIn("Private text", details["report"])
        self.assertIn("decisions unavailable", details["reviewSummary"])
        result = analytics.snapshot()
        self.assertEqual(result["totals"]["runs"], 1)
        self.assertEqual(result["totals"]["unscored_reports"], 1)
        self.assertTrue(result["warnings"])

    def test_unusable_reports_are_not_clean_reviews(self):
        batch = self.batch({}, {}, {})
        (batch / "1/result.json").unlink()
        config.write_json(batch / "2/result.json", {"report": "malformed"})
        config.write_json(batch / "3/result.json", {"report": "[]"})
        data = analytics.snapshot()["totals"]
        self.assertEqual(data["unscored_reports"], 2)
        self.assertEqual(data["unchecked"], 0)
        for worker in (1, 2, 3):
            with self.assertRaises((ValueError, FileNotFoundError)):
                analytics.set_finding(self.key, worker, "abc", "confirmed")

    def test_bad_status_does_not_silently_reduce_totals(self):
        self.batch({})
        broken = self.batch({}, key="d" * 16)
        (broken / "1/status.json").write_text("bad")
        data = analytics.snapshot()
        self.assertEqual(data["totals"]["runs"], 1)
        self.assertTrue(data["warnings"])

    def test_model_redaction_preserves_distinct_groups(self):
        names = ["sk-" + char * 16 for char in "ab"]
        self.batch(*[{"model": name} for name in names])
        models = analytics.snapshot()["models"]
        self.assertEqual(len(models), 2)
        self.assertTrue(all(name not in str(models) for name in names))

    def test_decision_transfer_cannot_split_a_snapshot(self):
        self.batch({}, {})
        key = panel.inspect(self.key, 1)["findings"][0]["id"]
        analytics.set_finding(self.key, 1, key, "confirmed")
        analytics.set_finding(self.key, 2, key, "duplicate")
        first_read, writer_ready = threading.Event(), threading.Event()
        original_lock, original_quality = fcntl.flock, analytics._quality

        def lock(fd, mode):
            if mode == fcntl.LOCK_EX and not writer_ready.is_set():
                with self.assertRaises(BlockingIOError):
                    original_lock(fd, mode | fcntl.LOCK_NB)
                writer_ready.set()
            return original_lock(fd, mode)

        def quality(run, worker):
            result = original_quality(run, worker)
            if worker["worker"] == 1:
                first_read.set()
                self.assertTrue(writer_ready.wait(3))
                self.assertFalse(transfer.done())
            return result

        def reassign():
            self.assertTrue(first_read.wait(3))
            analytics.set_finding(self.key, 1, key, "duplicate")
            analytics.set_finding(self.key, 2, key, "confirmed")

        with (
            patch.object(fcntl, "flock", lock),
            patch.object(analytics, "_quality", quality),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            transfer = pool.submit(reassign)
            totals = analytics.snapshot()["totals"]
            transfer.result(timeout=3)
        self.assertEqual((totals["confirmed"], totals["duplicate"]), (1, 1))
        self.assertEqual(
            panel.inspect(self.key, 2)["findings"][0]["decision"], "confirmed"
        )

    def test_cli_decision_does_not_require_a_skill_draft(self):
        self.batch({"proposal": "pending"})
        first = panel.inspect(self.key, 1)["findings"][0]
        result = self.cli("findings", self.key, "1", "--set", first["id"], "confirmed")
        self.assertEqual(json.loads(result)["findings"][0]["decision"], "confirmed")

    def test_price_uses_dated_rate_and_never_prices_partial_or_subscription_counts(
        self,
    ):
        config.write_json(
            self.book,
            {
                "rates": [
                    dict(RATE, since="2024-01-01", input=1000),
                    RATE,
                    dict(RATE, since="2020-01-01", input=17),
                ]
            },
        )
        self.batch(
            {"tokens": TOKENS},
            {"tokens": dict(TOKENS, partial=True)},
            {"tokens": TOKENS, "budget": "ChatGPT account"},
            {"tokens": {"input_tokens": 23, "output_tokens": 2, "partial": False}},
        )
        row = analytics.snapshot()["totals"]
        self.assertEqual(row["estimated_api_usd"], "0.00021")
        self.assertEqual(row["priced"], 1)
        self.assertEqual(row["rate_dates"], ["2021-01-01"])

    def test_review_unit_cost_requires_complete_prices_and_decisions(self):
        config.write_json(self.book, {"rates": [RATE]})
        self.batch({"tokens": TOKENS}, {"tokens": TOKENS})
        self.batch({"tokens": TOKENS}, phase="implement", key="b" * 16)

        def unit():
            return analytics.snapshot()["routes"]["mixed"][
                "review_api_usd_per_confirmed"
            ]

        def decide(number, decision):
            key = panel.inspect(self.key, number)["findings"][0]["id"]
            analytics.set_finding(self.key, number, key, decision)

        decide(1, "confirmed")
        self.assertIsNone(unit())
        decide(2, "duplicate")
        self.assertEqual(unit(), "0.00042")
        batch = self.batch({}, key="c" * 16)
        config.write_json(batch / "1/result.json", {"report": "[]"})
        self.assertIsNone(unit())

    def test_request_prices_include_partial_attempts_once_and_retry_separately(self):
        config.write_json(
            self.book, {"rates": [dict(RATE, cached_input="0.1", output="10")]}
        )
        failed = self.batch(
            {"state": "failed", "tokens": {"turns": 2, "partial": True}}
        )
        retry = self.batch({"tokens": TOKENS}, key="b" * 16)
        config.write_json(
            retry / "run.json",
            dict(
                history.read_json(retry / "run.json"),
                parent_run=self.key,
                parent_worker=1,
                attempt=2,
            ),
        )
        request = {
            "event": "tokens",
            "worker": 1,
            "time": 1700000000,
            "turn": 1,
            "input_tokens": 1000,
            "cached_input_tokens": 900,
            "output_tokens": 100,
            "reasoning_output_tokens": 90,
        }
        reading = json.dumps(request) + "\n"
        (failed / "events.jsonl").write_text(
            reading * 2
            + json.dumps(
                {"event": "tokens", "worker": 1, "time": 1700000001, "turn": 2}
            )
        )
        (retry / "events.jsonl").write_text(json.dumps({**request, **TOKENS}) + "\n")
        row = analytics.snapshot()["totals"]
        requests = row["requests"]
        self.assertEqual(
            (row["priced"], requests["priced"], requests["observed"]), (1, 2, 3)
        )
        self.assertEqual(requests["unpriced_reasons"], {"missing totals": 1})
        self.assertEqual(Decimal(row["estimated_api_usd"]), Decimal("0.000243"))
        self.assertEqual(Decimal(requests["estimated_api_usd"]), Decimal("0.001533"))
        self.assertIn("2/3 priced", self.cli("analytics"))
        self.assertIn(
            "Do not add", self.session.handle({"action": "analytics"})["overview"]
        )

    def test_journal_gaps_legacy_unknown_zero_cache_and_bad_rows(self):
        config.write_json(self.book, {"rates": [RATE]})
        batch = self.batch({"state": "cancelled", "tokens": {"turns": 4}}, {})
        event = {
            "event": "tokens",
            "worker": 1,
            "time": 1700000000,
            "turn": 1,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
        }
        lines = [
            event,
            dict(event, turn=3, cached_input_tokens=None),
            dict(event, turn=4, time=None),
            dict(event, worker=True),
        ]
        (batch / "events.jsonl").write_text(
            "\n".join(map(json.dumps, lines)) + "\nprivate junk"
        )
        view = analytics.snapshot()
        requests = view["totals"]["requests"]
        self.assertEqual(requests["estimated_api_usd"], "0")
        self.assertEqual(requests["missing_ordinals"], 1)
        self.assertEqual(requests["workers_without_events"], 1)
        self.assertEqual(
            requests["unpriced_reasons"], {"missing cache count": 1, "missing date": 1}
        )
        self.assertTrue(view["warnings"])
        self.assertNotIn("private", json.dumps(view))
        self.assertIsNone(view["totals"]["estimated_api_usd"])

    def test_effective_date_per_event_and_context_band_with_service_tier(self):
        rates = [
            RATE,
            *[
                dict(
                    RATE,
                    since="2024-01-01",
                    service_tier="priority",
                    min_input_tokens=threshold,
                    input=amount,
                )
                for threshold, amount in [(0, "4"), (100, "6")]
            ],
        ]
        config.write_json(self.book, {"rates": rates})
        batch = self.batch({"tokens": {"turns": 5}}, {"budget": "ChatGPT account"})
        first = {
            "event": "tokens",
            "turn": 1,
            "worker": 1,
            "input_tokens": 100,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "time": 1704067199,
        }
        after = dict(first, turn=2, time=1704067200, service_tier="priority")
        rows = [
            first,
            after,
            dict(after, turn=3, input_tokens=99),
            dict(after, turn=4, service_tier=None),
            dict(after, turn=5, service_tier="flex"),
            dict(first, worker=2),
        ]
        (batch / "events.jsonl").write_text("\n".join(map(json.dumps, rows)))
        requests = analytics.snapshot()["totals"]["requests"]
        self.assertEqual(requests["priced"], 3)
        self.assertEqual(requests["unpriced_reasons"], {"no matching rate": 3})
        self.assertEqual(requests["rate_dates"], ["2021-01-01", "2024-01-01"])
        self.assertEqual(Decimal(requests["estimated_api_usd"]), Decimal("0.001196"))

    def test_measurements_must_match_distinct_finished_sessions(self):
        self.batch({"tokens": TOKENS})
        other = "b" * 16
        self.batch({}, key=other, host="agy")
        sample = {
            "session": "pilot",
            "runs": [self.key],
            "host_input_tokens": 44,
            "quota_used_pp": 0,
        }
        config.write_json(self.book, {"measurements": [sample]})
        data = analytics.snapshot()
        self.assertEqual(data["measurements"][0]["host"], "codex")
        self.assertEqual(data["measurements"][0]["quota_used_pp"], "0")
        self.assertEqual(data["totals"]["input_tokens"], 100)
        for measurements in (
            [sample, sample],
            [dict(sample, runs=[self.key, other])],
            [dict(sample, runs=["c" * 16])],
            [dict(sample, quota_used_pp=101)],
        ):
            config.write_json(self.book, {"measurements": measurements})
            data = analytics.snapshot()
            self.assertFalse(data["measurements"])
            self.assertTrue(data["warnings"])

    def test_launch_records_integration_and_budget_from_the_approved_plan(self):
        settings = config.defaults()
        settings.projects[str(self.home.resolve())] = True
        config.save(settings)
        with patch.object(jobs, "launch_cli"), patch.object(jobs.sandbox, "backend"):
            job = jobs.start(
                "work-neon", self.home, "investigate", [jobs.Task(goal="check")]
            )
        worker = job["workers"][0]
        self.assertEqual(worker["integration"], "neon")
        self.assertEqual(worker["kind"], "agy")
        self.assertEqual(
            worker["budget"], "Gemini API" if sys.platform == "darwin" else "Unknown"
        )
