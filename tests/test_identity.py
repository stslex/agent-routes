import asyncio
import hashlib
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent_routes import config, history, identity, jobs, permissions, workspace


class WorkerIdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        workspace.git(self.project, "init", "--template=")
        self.tracked = self.project / "tracked.txt"
        self.tracked.write_text("original\n")
        self.commit("tracked.txt")
        self.tracked.write_text("edited-a\n")
        self.settings = config.defaults()
        self.settings.projects[str(self.project)] = True
        self.settings.tray = False
        self.recipient = permissions.Recipient(
            auth="Fake login",
            budget="Fake budget",
            destination="https://example.invalid/private-destination",
            fingerprint="a" * 64,
            credentials=b"fake-credential-marker",
        )

    def commit(self, path):
        workspace.git(self.project, "add", "--", path)
        workspace.git(
            self.project, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-m", "fixture",
        )

    def prepare(self, base=None):
        batch = Path(tempfile.mkdtemp(dir=self.root))
        tree = workspace.prepare(batch, self.project, base)
        self.assertIsInstance(tree, str)
        return batch, tree

    def record(self, batch, *, phase="implement", paths=None, recipient=None):
        route = self.settings.routes["work-glm"]
        target = self.settings.targets["glm"]
        info = {
            "project": str(self.project),
            "host": "codex",
            "phase": phase,
            "route": "work-glm",
            "competing": False,
            "timeout": self.settings.timeout_minutes,
        }
        spec = {
            "task": jobs.Task(
                goal="fake private prompt", paths=paths or [], title="Fake private title",
            ).model_dump(),
            "target": target.model_dump(),
            "integration": "glm",
            "level": route.level("glm", target, phase),
            "review_role": route.role("glm") if phase == "review" else None,
        }
        return identity.record(info, spec, recipient or self.recipient, self.settings, batch)

    def test_mac_hermes_retry_rejects_reenabled_profile_skills(self):
        batch, _ = self.prepare()
        with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, AGENT_ROUTES_NO_PROFILE_SKILLS="1"):
            isolated = self.record(batch)
            self.assertEqual(identity.reason(isolated, self.record(batch)), "")
            del os.environ["AGENT_ROUTES_NO_PROFILE_SKILLS"]
            self.assertIn("settings", identity.reason(isolated, self.record(batch)))

    def test_git_normalized_bytes_and_executable_bit(self):
        (self.project / ".gitattributes").write_text("*.txt text\n")
        self.tracked.write_bytes(b"edited-a\r\n")
        first, tree = self.prepare()
        self.tracked.write_bytes(b"edited-a\n")
        second, other_tree = self.prepare()
        self.assertEqual(tree, other_tree)
        self.assertIn("worker file bytes", identity.reason(self.record(first), self.record(second)))
        self.tracked.chmod(0o755)
        third, _ = self.prepare()
        self.assertNotEqual(self.record(second)["source_sha256"], self.record(third)["source_sha256"])

    def test_changed_untracked_content_changes_snapshot(self):
        untracked = self.project / "new.txt"
        untracked.write_text("first\n")
        batch, tree = self.prepare()
        saved = self.record(batch, paths=["tracked.txt"])
        self.assertEqual(saved["snapshot"], tree)
        self.assertIsNone(saved["base_tree"])
        self.assertIsNone(saved["diff_sha256"])
        untracked.write_text("other\n")
        batch, _ = self.prepare()
        current = self.record(batch, paths=["tracked.txt"])
        self.assertNotEqual(saved["snapshot"], current["snapshot"])
        self.assertIn("filtered snapshot", identity.reason(saved, current))

    def test_resolved_base_tree_changes_even_when_filtered_inputs_match(self):
        before, _ = self.prepare("HEAD")
        saved = self.record(before, phase="review")
        path = self.project / "node_modules" / "filtered.txt"
        path.parent.mkdir()
        path.write_text("filtered\n")
        self.commit("node_modules/filtered.txt")
        after, _ = self.prepare("HEAD")
        current = self.record(after, phase="review")
        self.assertEqual(saved["snapshot"], current["snapshot"])
        self.assertEqual(saved["diff_sha256"], current["diff_sha256"])
        self.assertEqual(
            current["base_tree"],
            workspace.git(self.project, "rev-parse", "HEAD^{tree}").decode().strip(),
        )
        self.assertNotEqual(saved["base_tree"], current["base_tree"])
        self.assertIn("review base tree", identity.reason(saved, current))

    def test_equal_length_review_diffs_compare_exact_prepared_bytes(self):
        before, _ = self.prepare("HEAD")
        saved = self.record(before, phase="review")
        first = (before / "changes.diff").read_bytes()
        self.tracked.write_text("edited-b\n")
        after, _ = self.prepare("HEAD")
        second = (after / "changes.diff").read_bytes()
        current = self.record(after, phase="review")
        self.assertEqual(len(first), len(second))
        self.assertEqual(saved["diff_sha256"], hashlib.sha256(first).hexdigest())
        self.assertEqual(current["diff_sha256"], hashlib.sha256(second).hexdigest())
        self.assertNotEqual(saved["diff_sha256"], current["diff_sha256"])
        self.assertIn("filtered review diff", identity.reason(saved, current))
        (after / "changes.diff").write_bytes(first)
        self.assertEqual(self.record(after, phase="review"), current)

    def test_matching_review_inputs_ignore_base_ref_spelling(self):
        before, _ = self.prepare("HEAD")
        commit = workspace.git(self.project, "rev-parse", "HEAD").decode().strip()
        after, _ = self.prepare(commit)
        saved = self.record(before, phase="review")
        current = self.record(after, phase="review")
        self.assertEqual(saved, current)
        self.assertEqual(identity.reason(saved, current), "")
        self.assertEqual(identity.reason(saved), "")

    def test_roles_paths_grants_and_recipient_drift(self):
        batch, _ = self.prepare("HEAD")
        route = self.settings.routes["work-glm"]
        route.review_mode = "specialized"
        route.review_roles["glm"] = "testing"
        saved = self.record(batch, phase="review")
        route.review_roles["glm"] = "security"
        self.assertIn("review role", identity.reason(saved, self.record(batch, phase="review")))

        batch, _ = self.prepare()
        saved = self.record(batch, paths=["tracked.txt"])
        current = self.record(batch, paths=["other.txt"])
        self.assertIn("assigned paths", identity.reason(saved, current))
        other = replace(
            self.recipient, fingerprint="b" * 64, destination="https://example.invalid/another",
        )
        current = self.record(batch, paths=["tracked.txt"], recipient=other)
        message = identity.reason(saved, current)
        self.assertIn("recipient", message)
        self.assertNotIn(other.fingerprint, message)
        self.assertNotIn(other.destination, message)

        self.settings.policies[str(self.project)] = config.ProjectPolicy(
            hosts=["codex"], workers={"glm": self.recipient.fingerprint},
        )
        current = self.record(batch, paths=["tracked.txt"])
        self.assertIn("project grants", identity.reason(saved, current))

    def test_legacy_unsupported_and_incomplete_records(self):
        batch, _ = self.prepare("HEAD")
        saved = self.record(batch, phase="review")
        for legacy in (None, {}, {"snapshot": saved["snapshot"]}):
            with self.subTest(legacy=legacy):
                self.assertIn("legacy", identity.reason(legacy))
        self.assertIn("unsupported version", identity.reason({**saved, "version": 99}))
        for field in ("review_role", "task_digest", "snapshot", "base_tree", "diff_sha256"):
            broken = saved.copy()
            del broken[field]
            with self.subTest(field=field):
                self.assertIn("incomplete", identity.reason(broken))
        self.assertIn(
            "Current worker identity is incomplete",
            identity.reason(saved, {**saved, "diff_sha256": "bad-digest"}),
        )

    def test_launch_saves_all_identities_before_execution_and_keeps_them(self):
        self.settings.routes["work-mixed"].review_mode = "specialized"
        self.settings.routes["work-mixed"].review_roles = {"neon": "performance"}
        recipients = {"glm": self.recipient, "neon": replace(self.recipient, fingerprint="b" * 64)}
        seen = []

        async def execute(job, info):
            records = [
                history.read_json(job.parent / str(i) / "identity.json")
                for i in range(1, info["count"] + 1)
            ]
            seen.append((records, info["snapshot"], (job.parent / "changes.diff").read_bytes()))

        with (
            patch.object(history, "RUNS", self.root / "runs"),
            patch.object(config, "load", return_value=self.settings),
            patch.object(permissions, "assess", return_value=recipients),
            patch.object(jobs.sandbox, "backend"),
            patch.object(jobs, "launch_cli"),
            patch.object(jobs, "execute", execute),
        ):
            run = jobs.start(
                "work-mixed", self.project / ".." / "project", "review",
                [jobs.Task(goal="fake private prompt", title="Fake private title")],
            )
            asyncio.run(jobs.work(run["id"]))
            final = jobs.status(run["id"])
            batch = jobs.directory(run["id"])

        self.assertEqual([worker["state"] for worker in final["workers"]], ["done", "done"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])
        records, tree, diff = seen[0]
        self.assertEqual([record["integration"] for record in records], ["glm", "neon"])
        self.assertEqual([record["review_role"] for record in records], [None, "performance"])
        self.assertEqual([record["recipient_fingerprint"] for record in records], ["a" * 64, "b" * 64])
        for i, record in enumerate(records, 1):
            self.assertEqual(identity.reason(record), "")
            self.assertEqual(record["project"], str(self.project))
            self.assertEqual(record["auth"], self.recipient.auth)
            self.assertEqual(record["budget"], self.recipient.budget)
            self.assertEqual(record["snapshot"], tree)
            self.assertEqual(record["diff_sha256"], hashlib.sha256(diff).hexdigest())
            self.assertEqual(history.read_json(batch / str(i) / "identity.json"), record)
            saved = json.dumps(record)
            for private in (
                "fake private prompt", "Fake private title", "tracked.txt",
                "fake-credential-marker", self.recipient.destination,
            ):
                self.assertNotIn(private, saved)
            self.assertFalse((batch / str(i) / "spec.json").exists())
        for name in ("source", "index.git", "changes.diff"):
            self.assertFalse((batch / name).exists())
