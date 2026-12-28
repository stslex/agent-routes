import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call, patch

from retry_macos import allocation_failed, retry_candidate, wait_until_due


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

    def candidate(self, *, tags=(), head="abc", change=None, source=None, planning=False):
        latest = {"workflow_runs": [self.run]}
        refreshed = {"workflow_runs": [self.run | (change or {})]}
        get = Mock(side_effect=[
            latest, {"total_count": 2, "jobs": [self.build, self.release]}, self.notes,
            [{"ref": f"refs/tags/{tag}"} for tag in tags], refreshed, {"object": {"sha": head}},
        ])
        return retry_candidate(get, "owner/repo", "abc", self.now, source=source, planning=planning)

    def test_backoff_and_cap(self):
        for attempt, delay in enumerate((15, 45, 120, None), 1):
            with self.subTest(attempt=attempt):
                for item in (self.run, self.build, self.release):
                    item["run_attempt"] = attempt
                if delay is not None:
                    due = self.now - timedelta(minutes=delay)
                    self.run["updated_at"] = due.isoformat()
                    self.assertEqual(self.candidate(), (42, self.now))
                    self.run["updated_at"] = (due + timedelta(seconds=1)).isoformat()
                self.assertIsNone(self.candidate())

    def test_completion_waits_but_post_and_schedule_must_be_due(self):
        self.run["updated_at"] = self.now.isoformat()
        for attempt, delay in enumerate((15, 45, 120), 1):
            with self.subTest(attempt=attempt):
                for item in (self.run, self.build, self.release):
                    item["run_attempt"] = attempt
                source = self.run.copy()
                self.assertEqual(self.candidate(source=source, planning=True),
                                 (42, self.now + timedelta(minutes=delay)))
                self.assertIsNone(self.candidate(source=source))
                self.assertIsNone(self.candidate())
                self.assertIsNone(self.candidate(planning=True))
                self.now += timedelta(minutes=delay)
                self.assertEqual(self.candidate(source=source), (42, self.now))
                self.run["updated_at"] = self.now.isoformat()

    def test_completion_must_match_the_current_failed_push(self):
        for change in (
            {"id": 41}, {"run_attempt": 2}, {"event": "pull_request"}, {"event": "workflow_dispatch"},
            {"head_sha": "other"}, {"head_branch": "other"}, {"head_repository": {"full_name": "fork/repo"}},
            {"status": "in_progress"}, {"conclusion": "cancelled"}, {"conclusion": "success"},
        ):
            with self.subTest(change=change):
                self.assertIsNone(self.candidate(source=self.run | change, planning=True))
                self.assertIsNone(self.candidate(source=self.run | change))
        self.assertIsNone(self.candidate(source=self.run, head="new"))
        self.assertIsNone(self.candidate(source=self.run, change={"run_attempt": 2}))
        self.assertIsNone(self.candidate(source=self.run, tags=["macos-v1.0.13"]))
        self.build["steps"] = [{"name": "tests", "conclusion": "failure"}]
        self.assertIsNone(self.candidate(source=self.run, planning=True))

    @patch("retry_macos.time.sleep")
    def test_missing_annotation_is_rechecked_only_while_planning(self, sleep):
        jobs = {"total_count": 2, "jobs": [self.build, self.release]}
        for final in (self.notes, [], self.notes[:1]):
            get = Mock(side_effect=[jobs, [], final])
            self.assertEqual(allocation_failed(get, 42, 1, planning=True), final == self.notes)
            sleep.assert_called_once_with(15)
            sleep.reset_mock()
        for planning, notes in ((False, []), (True, [{"annotation_level": "failure", "message": "other"}])):
            get = Mock(side_effect=[jobs, notes])
            self.assertFalse(allocation_failed(get, 42, 1, planning=planning))
            sleep.assert_not_called()

    @patch("retry_macos.time.sleep")
    @patch("retry_macos.datetime")
    def test_wait_stops_on_a_new_push_or_manual_retry(self, clock, sleep):
        clock.now.return_value = self.now
        due = self.now + timedelta(minutes=45)
        for change in ({"id": 43}, {"run_attempt": 2}, {"status": "queued"}):
            get = Mock(return_value={"workflow_runs": [self.run | change]})
            self.assertFalse(wait_until_due(get, self.run, due))
            sleep.assert_called_once_with(300)
            sleep.reset_mock()

    @patch("retry_macos.time.sleep")
    @patch("retry_macos.datetime")
    def test_wait_sleeps_only_the_remaining_time(self, clock, sleep):
        due = self.now + timedelta(seconds=310)
        clock.now.side_effect = [self.now, self.now + timedelta(seconds=300), due]
        get = Mock(return_value={"workflow_runs": [self.run]})
        self.assertTrue(wait_until_due(get, self.run, due))
        self.assertEqual(sleep.call_args_list, [call(300), call(10)])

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
        self.assertEqual(self.candidate(tags=["macos-v1.0.130"])[0], 42)
        self.assertIsNone(self.candidate(tags=["macos-v1.0.13"]))
        self.assertIsNone(self.candidate(head="new"))
        self.assertIsNone(self.candidate(change={"id": 43}))
        self.assertIsNone(self.candidate(change={"run_attempt": 2}))
        self.assertIsNone(self.candidate(change={"status": "in_progress"}))
