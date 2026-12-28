import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from retry_macos import retry_candidate


class RetryMacOSTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        self.run = dict(
            id=42, run_number=13, run_attempt=1, event="push", head_branch="main",
            head_repository={"full_name": "owner/repo"}, head_sha="abc",
            path=".github/workflows/macos.yml", status="completed", conclusion="failure",
            created_at="2026-01-01T08:00:00Z", updated_at="2026-01-01T09:00:00Z",
        )
        self.build = dict(
            name="build", run_attempt=1, status="completed", conclusion="cancelled",
            labels=["macos-26"], runner_id=0, steps=[], check_run_url="https://api.github.com/check-runs/7",
        )
        self.release = dict(name="release", run_attempt=1, status="completed", conclusion="skipped")
        self.notes = [
            {"annotation_level": "notice", "message": "Capacity constraints"},
            {"annotation_level": "failure",
             "message": "The job was not acquired by Runner of type hosted even after multiple attempts"},
        ]

    def candidate(self, *, tags=(), head="abc", change=None):
        latest = {"workflow_runs": [self.run]}
        refreshed = {"workflow_runs": [self.run | (change or {})]}
        get = Mock(side_effect=[
            latest, {"total_count": 2, "jobs": [self.build, self.release]}, self.notes,
            [{"ref": f"refs/tags/{tag}"} for tag in tags], refreshed, {"object": {"sha": head}},
        ])
        return retry_candidate(get, "owner/repo", "abc", self.now)

    def test_backoff_and_cap(self):
        for attempt, delay in enumerate((15, 45, 120, None), 1):
            with self.subTest(attempt=attempt):
                for item in (self.run, self.build, self.release):
                    item["run_attempt"] = attempt
                if delay is not None:
                    due = self.now - timedelta(minutes=delay)
                    self.run["updated_at"] = due.isoformat()
                    self.assertEqual(self.candidate(), 42)
                    self.run["updated_at"] = (due + timedelta(seconds=1)).isoformat()
                self.assertIsNone(self.candidate())

    def test_only_confirmed_allocation_failures(self):
        for target, changes in (
            (self.run, dict(event="pull_request", head_branch="other", head_sha="old",
                            conclusion="cancelled", status="queued", created_at="2025-12-31T23:00:00Z")),
            (self.build, dict(runner_id=7, steps=[{"name": "tests"}], conclusion="failure",
                              labels=["ubuntu-24.04"], run_attempt=2)),
            (self.release, dict(conclusion="failure")),
        ):
            for key, value in changes.items():
                with self.subTest(key=key, value=value):
                    original = target[key]
                    target[key] = value
                    self.assertIsNone(self.candidate())
                    target[key] = original
        self.notes.append({"annotation_level": "failure", "message": "Another failure"})
        self.assertIsNone(self.candidate())
        self.notes = self.notes[:1]
        self.assertIsNone(self.candidate())

    def test_already_published_or_superseded(self):
        self.assertEqual(self.candidate(tags=["macos-v1.0.130"]), 42)
        self.assertIsNone(self.candidate(tags=["macos-v1.0.13"]))
        self.assertIsNone(self.candidate(head="new"))
        self.assertIsNone(self.candidate(change={"id": 43}))
        self.assertIsNone(self.candidate(change={"run_attempt": 2}))
        self.assertIsNone(self.candidate(change={"status": "in_progress"}))
