"""Public managed operations on a real patch with two identical Git contexts."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import test_delivery

from agent_routes import config, history, jobs, ownership, server, workspace
from agent_routes import coordination as co


def fn(name, value):
    return (
        f"fun {name}() {{\n    load()\n    validate()\n    start()\n"
        f"    setEnabled({value})\n    save()\n    notifyUi()\n    stop()\n}}\n"
    )


def src(first, second):
    return fn("personal", first) + "\n" + fn("work", second)


ORIGINAL = src("false", "true")
DELIVERED = src("true", "true")
CASES = {
    "A": DELIVERED,
    "B": ORIGINAL + "\n// unrelated\n",
    "C": "// header\n" + DELIVERED,
    "D": src("false", "false") + "\n// unrelated\n",
    "E": src("isAllowed()", "true"),
    "F": fn("work", "true") + "\n" + fn("personal", "false"),
    "G": fn("clone", "true") + "\n" + fn("work", "true"),
}
CRITERION = {
    "id": "setting",
    "text": "Enable personal",
    "tasks": ["research"],
    "reviews": ["check"],
    "checks": [{"name": "unit"}],
}


class SettingsFixture(unittest.TestCase):
    def setUp(self):
        self.r = r = test_delivery.DeliveryTest()
        self.addCleanup(r.doCleanups)
        r.setUp()
        config.CONFIG = r.home / "agent-routes/config.json"
        history.RUNS = r.home / "agent-routes/runs"
        self.path = r.file.parent / "Settings.kt"
        self.path.write_text(ORIGINAL)
        workspace.git(r.project, "add", "Settings.kt")
        workspace.git(
            r.project,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-m",
            "settings",
        )
        self.enterContext(patch.object(jobs.sandbox, "launch", self.fake))

    def edit(self, root):
        self.assertEqual((root / "Settings.kt").read_text(), ORIGINAL)
        (root / "Settings.kt").write_text(DELIVERED)

    @asynccontextmanager
    async def fake(self, job, target, level, editable, emit, **kwargs):
        self.r.started.append(target.model)
        if editable:
            self.edit(job / "workspace")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            """import json, sys
sys.stdin.read()
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text='[]'))))
print(json.dumps(dict(type='turn.completed')))""",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            yield proc
        finally:
            await proc.wait()

    def cli(self, op, **data):
        home = str(self.r.home)
        env = dict(
            os.environ,
            HOME=home,
            CODEX_HOME=home,
            XDG_CONFIG_HOME=home,
            XDG_STATE_HOME=home,
        )
        cmd = [
            sys.executable,
            "-m",
            "agent_routes",
            "coordinate",
            op,
            "--project",
            self.r.project,
            "--workflow",
            "first",
            "--json",
            json.dumps(data),
        ]
        result = subprocess.run(
            cmd, env=env, text=True, capture_output=True, check=False
        )
        if result.returncode:
            raise ValueError(result.stderr)
        return json.loads(result.stdout)

    def verify(self):
        # A passing structural test must not hide a misplaced change.
        check = self.r.verify(
            'from pathlib import Path;s=Path("Settings.kt").read_text();'
            'assert s.count("fun ")==2 and s.count("save()")==2'
        )
        self.assertEqual((check["state"], check["exit_code"]), ("passed", 0))

    def decide(self, h, action="accepted"):
        return server.routes_decide(
            self.r.project, h["id"], h["generation"], "route", action
        )

    def accept(self):
        return self.r.local(
            "decision",
            proof=self.r.local("delivery")["proof"],
            action="accept",
            criterion="setting",
        )["status"]

    def delivery(self):
        return server.routes_delivery(self.r.project, "first", "setting")

    def initial(self, retry=False, calls=12, configure=None):
        r = self.r
        self.impl = r.implementation(
            calls=calls, criteria=[CRITERION], name=self.path.name, configure=configure
        )
        self.artifact = history.directory(self.impl["id"], 1) / "changes.patch"
        self.raw = self.artifact.read_bytes()
        self.assertIn(b"-    setEnabled(false)", self.raw)
        self.assertNotIn(b"fun work", self.raw)
        self.assertEqual(self.path.read_text(), DELIVERED)
        self.verify()
        self.original_preview = r.preview()
        self.first = r.review_attempt()
        self.assertEqual(self.delivery()["groups"][0]["valid"], 3)
        self.decide(self.first, "rejected" if retry else "accepted")
        if not retry:
            self.assertEqual(self.accept(), "confirmed")
        self.later = dict(r.args, phase="investigate", members=["one"], node=r.later)
        self.assertEqual(len(r.started), 4)

    def authorize(self, retry):
        return self.r.local(
            "retry" if retry else "renew-review", handle=self.first["id"], generation=1
        )

    def dependent(self):
        p = server.routes_preview(**self.later)
        h = server.routes_start(
            **self.later, preview_id=p["preview_id"], request_id="later"
        )
        self.assertEqual(self.r.work(h)["state"], "done")
        self.assertEqual(self.decide(h)["state"], "accepted")

    def blocked(self, count=4, *, original=True):
        r = self.r
        d = self.delivery()
        self.assertEqual(
            (d["status"], d["criterion"]["reason"]), ("blocked", "integration_required")
        )
        with self.assertRaisesRegex(ValueError, "Verify"):
            self.accept()
        with self.assertRaisesRegex(
            ValueError, "integration_required|Awaiting acceptance"
        ):
            server.routes_preview(**self.later)
        with self.assertRaisesRegex(
            server.ToolError, "integration_required|Awaiting acceptance"
        ):
            server.routes_start(
                **self.later, preview_id=self.original_preview, request_id="later"
            )
        journal = ownership.load(r.project)
        self.assertEqual(sum(len(x["workers"]) for x in journal["attempts"]), count)
        self.assertFalse(any(x["task"] == "later" for x in journal["attempts"]))
        self.assertEqual(len(r.started), count)
        if original:
            self.assertEqual(self.artifact.read_bytes(), self.raw)


class IntegrationTest(SettingsFixture):
    def scenario(self, case, retry):
        r = self.r
        self.initial(retry)
        self.path.write_text(CASES[case])
        if case == "A" and not retry:
            # Retrigger the review while keeping the delivered file byte-exact.
            (self.path.parent / "note").write_text("new review input")
        self.verify()
        if case in ("A", "C", "other"):
            self.authorize(retry)
            second = r.review_attempt("next")
            self.assertEqual(self.delivery()["groups"][0]["valid"], 3)
            self.decide(second)
            self.assertEqual(self.accept(), "confirmed")
            self.dependent()
            self.assertEqual(len(r.started), 8)
        else:
            if retry:
                self.authorize(True)
            else:
                with self.assertRaisesRegex(ValueError, "integration_required"):
                    self.authorize(False)
            with self.assertRaisesRegex(ValueError, "integration_required"):
                r.preview()
            with self.assertRaisesRegex(server.ToolError, "integration_required"):
                r.start(self.original_preview, "stale")
            self.blocked()
        self.assertEqual(self.path.read_text(), CASES[case])

    def between(self, retry, when):
        r = self.r
        self.initial(retry)
        self.path.write_text(CASES["C"])
        self.authorize(retry)
        preview = r.preview()
        if when != "start":
            second = r.start(preview, "next")
            if when == "decision":
                self.assertEqual(r.work(second)["state"], "done")
                self.assertEqual(self.delivery()["groups"][0]["valid"], 3)
        self.path.write_text(CASES["B"])
        if when == "start":
            with self.assertRaisesRegex(
                server.ToolError, "integration_required.*preview-replacement"
            ):
                r.start(preview, "next")
            self.assertEqual(r.start(self.original_preview, "review"), self.first)
            with self.assertRaisesRegex(ValueError, "integration_required"):
                r.preview()
        elif when == "dispatch":
            self.assertEqual(r.work(second)["state"], "failed")
            self.assertEqual(len(r.started), 4)
        else:
            with self.assertRaisesRegex(ValueError, "integration_required"):
                self.decide(second)
        self.verify()
        if when == "dispatch":
            self.assertEqual(
                self.delivery()["criterion"]["reason"], "integration_required"
            )
        else:
            self.blocked(7 if when == "decision" else 4)

    def test_initial_acceptance_authenticates_the_artifact(self):
        r = self.r
        config.save(r.settings)
        co.approve(r.project, r.policy)
        node = r.node.model_copy(update={"writes": [self.path.name]})
        r.args.update(
            node=node,
            phase="implement",
            tasks=[jobs.Task(goal="private task", paths=node.writes)],
        )
        h = r.start()
        self.assertEqual(r.work(h)["state"], "done")
        folder = history.directory(h["id"], 1)
        artifact = folder / "changes.patch"
        patch_bytes = artifact.read_bytes()
        result = folder / "result.json"
        original = result.read_bytes()
        self.path.write_text(CASES["B"])
        with self.assertRaisesRegex(ValueError, "integration_required"):
            self.decide(h)
        self.path.write_text(DELIVERED)
        artifact.write_bytes(b"")
        config.write_json(
            result, dict(json.loads(original), sha256=hashlib.sha256(b"").hexdigest())
        )
        with self.assertRaisesRegex(ValueError, "integration_required"):
            self.decide(h)
        artifact.write_bytes(patch_bytes)
        result.write_bytes(original)
        self.assertEqual(self.decide(h)["state"], "accepted")

    def test_stdio_preserves_refusal_and_receipt(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        self.initial()
        r = self.r
        self.path.write_text(CASES["C"])
        self.authorize(False)
        plan = r.preview()
        self.path.write_text(CASES["B"])
        fake = r.home / "codex"
        fake.write_text("#!/bin/sh\nexit 99\n")
        fake.chmod(0o700)
        home = str(r.home)
        env = {
            "HOME": home,
            "XDG_STATE_HOME": home,
            "XDG_CONFIG_HOME": home,
            "CODEX_HOME": home,
            "PATH": home + os.pathsep + os.environ["PATH"],
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        }
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "agent_routes", "mcp"], env=env
        )
        args = json.loads(json.dumps(r.args, default=lambda t: t.model_dump()))

        async def exercise():
            async with (
                stdio_client(params) as streams,
                ClientSession(*streams, read_timeout_seconds=10) as client,
            ):
                await client.initialize()
                for name, payload in [
                    ("routes_start", dict(args, request_id="new", preview_id=plan)),
                    ("routes_preview", args),
                ]:
                    result = await client.call_tool(name, payload)
                    self.assertTrue(result.is_error)
                    self.assertIn("integration_required", result.content[0].text)
                receipt = await client.call_tool(
                    "routes_start",
                    dict(args, request_id="review", preview_id=self.original_preview),
                )
                self.assertFalse(receipt.is_error)
                self.assertEqual(json.loads(receipt.content[0].text), self.first)

        asyncio.run(exercise())
        asyncio.run(exercise())
        self.blocked()

    def test_artifact_and_images(self):
        self.initial()
        folder = ownership.folder(self.r.project) / "images"
        (saved,) = folder.glob("*.json")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(
            "image_sha256", json.dumps(server.routes_workflow(self.r.project))
        )
        data = saved.read_bytes()
        for path, raw in [(saved, data), (self.artifact, self.raw)]:
            path.write_bytes(b"corrupt")
            self.blocked(original=path != self.artifact)
            path.write_bytes(raw)
            self.assertEqual(self.delivery()["status"], "confirmed")
        self.path.unlink()
        self.path.symlink_to(self.r.home / "auth.json")
        self.blocked()

    def test_transplanted_inner_anchors(self):
        original = (
            "fun personal() {\n    audit()\n    setEnabled(false)\n    save()\n}\n\n"
            "fun work() {\n    setEnabled(true)\n}\n"
        )
        delivered = original.replace("false", "true")
        self.path.write_text(original)
        self.edit = lambda tree: (tree / "Settings.kt").write_text(delivered)
        self.r.implementation(name="Settings.kt", criteria=[CRITERION])
        self.assertEqual(self.path.read_text(), delivered)
        self.path.write_text(
            delivered.replace(
                "    audit()",
                "    setEnabled(false)\n}\n\nfun unrelated() {\n    audit()",
            )
        )
        with self.assertRaisesRegex(ValueError, "integration_required"):
            self.r.preview()

    def test_multiple_hunks_dirty_and_untracked(self):
        r = self.r
        root = self.path.parent / "src"
        root.mkdir()
        (root / "dirty").write_text("committed\n")
        workspace.git(r.project, "add", "src")
        workspace.git(
            r.project,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-m",
            "baseline",
        )
        text = "".join(f"line {i}\n" for i in range(24))
        changed = text.replace("line 2\n", "first\n").replace("line 19\n", "last\n")
        (root / "dirty").write_text(text)
        (root / "old").write_text("untracked")
        (root / "bin").write_bytes(b"\0before")

        def edit(tree):
            folder = tree / "src"
            self.assertEqual((folder / "dirty").read_text(), text)
            (folder / "dirty").write_text(changed)
            (folder / "old").unlink()
            (folder / "bin").write_bytes(b"\0after")
            (folder / "new").write_text("created")
            (folder / "new").chmod(0o700)

        self.edit = edit
        impl = r.implementation(name="src", criteria=[CRITERION])
        self.assertFalse((history.directory(impl["id"], 1) / "workspace").exists())
        self.assertFalse((history.directory(impl["id"]) / "source").exists())
        (root / "dirty").write_text(changed.replace("line 11", "compatible"))
        r.preview()
        for path, value in [
            ("dirty", changed.replace("last", "line 19").encode()),
            ("old", b"untracked"),
            ("bin", b"\0changed"),
            ("new", b"different"),
        ]:
            with self.subTest(path=path):
                (root / path).write_bytes(value)
                with self.assertRaisesRegex(ValueError, "integration_required"):
                    r.preview()
                (root / "old").unlink(missing_ok=True)
                (root / "bin").write_bytes(b"\0after")
                (root / "new").write_text("created")
                (root / "dirty").write_text(changed)
                r.preview()
        (root / "new").chmod(0o600)
        with self.assertRaisesRegex(ValueError, "integration_required"):
            r.preview()

    def test_legacy_and_expired_images(self):
        self.initial()
        journal = ownership.load(self.r.project)
        row = journal["attempts"][0]
        stamp = row.pop("image_time")
        for value in [None, stamp - 31 * 86400]:
            if value:
                row["image_time"] = value
            ownership.save(self.r.project, journal)
            self.blocked()
            with self.assertRaisesRegex(ValueError, "legacy or expired"):
                self.authorize(False)
        self.assertFalse(
            list((ownership.folder(self.r.project) / "images").glob("*.json"))
        )

    def test_changed_inputs_diagnostic(self):
        self.initial()
        self.path.write_text(CASES["C"])
        self.authorize(False)
        preview = self.r.preview()
        self.path.write_text("// different\n" + DELIVERED)
        with self.assertRaisesRegex(server.ToolError, "inputs changed.*routes_preview"):
            self.r.start(preview, "next")
        self.assertEqual(len(self.r.started), 4)

    def test_duplicate_points_to_current_review_generation(self):
        self.initial()
        self.path.write_text(CASES["C"])
        self.authorize(False)
        r = self.r
        preview = r.preview()
        second = r.start(preview, "next")
        with (
            self.subTest("active"),
            self.assertRaisesRegex(server.ToolError, "Join " + second["id"]),
        ):
            r.start(preview, "concurrent")
        self.assertEqual(r.start(preview, "next"), second)
        self.assertEqual(r.work(second)["state"], "done")
        self.decide(second)
        with (
            self.subTest("accepted"),
            self.assertRaisesRegex(server.ToolError, "Reuse " + second["id"]),
        ):
            r.start(preview, "late")
        self.assertEqual(len(r.started), 7)
        self.assertEqual(len(ownership.load(r.project)["attempts"]), 3)


CASES["other"] = src("true", "false")
CASES["alternate"] = src("isAllowed()", "false")
for kind in ("retry", "renew"):
    for case in CASES:
        setattr(
            IntegrationTest,
            f"test_{case}_{kind}",
            lambda self, c=case, retry=kind == "retry": self.scenario(c, retry),
        )
    for stage in ("start", "dispatch", "decision"):
        setattr(
            IntegrationTest,
            f"test_between_{stage}_{kind}",
            lambda self, s=stage, retry=kind == "retry": self.between(retry, s),
        )
