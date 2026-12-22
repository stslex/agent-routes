"""Acceptance regressions on temporary repositories and real local check commands."""

import importlib.util
import json
import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_coordination import CoordinationFixture
from test_delivery import ctrf

from agent_routes import config, coordinator, evidence, panel, server
from agent_routes import coordination as co

PASS = '<testsuite tests="1"><testcase name="ok"/></testsuite>'
FAIL = '<testsuite tests="1"><testcase name="bad"><failure/></testcase></testsuite>'


class VerificationTest(CoordinationFixture):
    def setUp(self):
        super().setUp()
        co.approve(self.project, self.policy)
        self.args.update(
            node=self.node.model_copy(update={"owner": "self"}),
            route="coordinator",
            members=None,
        )
        handle = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, handle["id"], 1, "self", state)
        self.out = self.file.parent / "build"
        self.out.mkdir()
        self.define([{}])

    def local(self, operation="delivery", **data):
        return coordinator.local(self.project, operation, {"workflow": "first", **data})

    def define(self, selectors):
        self.local(
            "define",
            requirements={
                "intent": "Test a result",
                "criteria": [
                    {
                        "id": "api",
                        "text": "API works",
                        "tasks": ["research"],
                        "checks": [
                            {"name": "unit", "variant": "debug", **s} for s in selectors
                        ],
                    }
                ],
            },
        )

    def verify(self, script, environment="fixture", **paths):
        spec = evidence.Verification(
            workflow="first",
            check="unit",
            variant="debug",
            environment=environment,
            **paths,
        )
        return evidence.execute(self.project, spec, [sys.executable, "-c", script])

    def accept(self):
        return self.local(
            "decision", proof=self.local()["proof"], action="accept", criterion="api"
        )["status"]

    def test_mixed_directory_cannot_hide_failure(self):
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                folder = self.out / first
                folder.mkdir()
                script = f"""from pathlib import Path
p=Path("build/{first}/TEST-{first}.xml")
again=p.exists()
p.write_text({FAIL!r})
if again: p.with_name("TEST-{second}.xml").write_text({PASS!r})
"""
                before, after = [
                    self.verify(script, junit=["build/" + first]) for _ in range(2)
                ]
                self.assertEqual(before["state"], "failed")
                self.assertEqual(before["command_digest"], after["command_digest"])
                self.assertEqual(after["exit_code"], 0)
                self.assertNotEqual(after["state"], "passed")
                self.assertEqual(
                    self.local()["criteria"][0]["reason"], "ambiguous_reports"
                )
                with self.assertRaises(ValueError):
                    self.accept()
                self.assertEqual(len(list(folder.glob("*.xml"))), 2)

    def test_legacy_report_requires_new_observation(self):
        self.verify(f"open('build/TEST-a.xml','w').write({PASS!r})", junit=["build"])
        self.assertEqual(self.accept(), "confirmed")
        path = evidence.path(
            self.project, "first", co.access(self.project, "codex", "first")[2]
        )
        db = json.loads(path.read_text())
        db["checks"][-1].pop("report_version", None)
        config.write_json(path, db)
        self.assertEqual(self.local()["status"], "blocked")
        self.assertEqual(len(self.local("history")["decisions"]), 1)
        with self.assertRaises(ValueError):
            self.accept()
        self.verify(
            f"open('build/fresh.xml','w').write({PASS!r})", junit=["build/fresh.xml"]
        )
        self.assertEqual(self.accept(), "confirmed")

    def test_identical_fresh_reports_and_nonzero_exit(self):
        for kind, body, empty in (
            ("junit", PASS, '<testsuite tests="0"/>'),
            (
                "ctrf",
                ctrf("passed"),
                json.dumps(
                    {
                        "results": {
                            "tests": [],
                            "summary": dict.fromkeys(
                                (
                                    "tests",
                                    "passed",
                                    "failed",
                                    "skipped",
                                    "pending",
                                    "other",
                                ),
                                0,
                            ),
                        }
                    }
                ),
            ),
        ):
            for i in range(2):
                folder = f"build/{kind}{i}"
                (self.file.parent / folder).mkdir()
                path = folder + ("/TEST-a.xml" if kind == "junit" else "/a.json")
                options = {kind: [folder if kind == "junit" else path]}
                write = f"open({path!r},'w').write({body!r})"
                self.assertEqual(self.verify(write, **options)["state"], "passed")
                self.assertEqual(self.accept(), "confirmed")
                self.assertEqual(
                    self.verify("raise SystemExit(4)", **options)["state"], "failed"
                )
                self.assertEqual(self.local()["status"], "blocked")
                self.assertEqual(
                    self.verify(write, **options)["state"], "invalid_report"
                )
                self.assertEqual(
                    self.verify(f"open({path!r},'w').write({empty!r})", **options)[
                        "state"
                    ],
                    "invalid_report",
                )

    def test_mixed_ctrf_files_cannot_hide_failure(self):
        failed, passed = ctrf("failed"), ctrf("passed").replace("ok", "second")
        names = ["build/b.json", "build/a.json"]
        script = f"""from pathlib import Path
p=Path("build/b.json")
again=p.exists()
p.write_text({failed!r})
if again: p.with_name("a.json").write_text({passed!r})
"""
        self.assertEqual(self.verify(script, ctrf=names[:1])["state"], "failed")
        self.assertEqual(
            self.verify(script, ctrf=names)["report_error"], "ambiguous_reports"
        )
        self.assertEqual(self.local()["status"], "blocked")

    def test_parallel_report_writers(self):
        import subprocess

        start, release = threading.Event(), threading.Event()
        run = subprocess.run

        def wait_for_second(argv, *args, **kwargs):
            if argv[0] == sys.executable:
                start.set()
                self.assertTrue(release.wait(10))
            return run(argv, *args, **kwargs)

        with (
            patch.object(subprocess, "run", side_effect=wait_for_second),
            ThreadPoolExecutor(1) as pool,
        ):
            first = pool.submit(
                self.verify,
                f"open('build/TEST-a.xml','w').write({PASS!r})",
                junit=["build"],
            )
            try:
                self.assertTrue(start.wait(10))
                self.assertEqual(
                    self.verify("pass", junit=["build"])["state"], "report_writer_busy"
                )
            finally:
                release.set()
            self.assertEqual(first.result()["state"], "passed")
        self.assertEqual(self.local()["status"], "blocked")

    def test_two_environments_recover_independently(self):
        self.define([{"test": "ok", "environment": v} for v in ("jdk17", "jdk21")])

        def record(env, ok=True):
            path = f"build/{env}-{len(self.local('history')['checks'])}.xml"
            self.verify(
                f"open({path!r},'w').write({PASS if ok else FAIL!r})", env, junit=[path]
            )

        for a, b in (("jdk17", "jdk21"), ("jdk21", "jdk17")):
            self.file.write_text(a)
            record(a)
            record(b)
            self.assertEqual(self.local()["passed"], 2)
            self.assertEqual(self.accept(), "confirmed")
            record(a, False)
            checks = self.local()["criteria"][0]["evidence"]
            self.assertEqual(
                {v["environment"]: v["status"] for v in checks},
                {a: "failed", b: "passed"},
            )
            record(a)
            self.assertEqual(self.accept(), "confirmed")
        self.define([{}])
        record("jdk21")
        record("jdk17", False)
        self.assertEqual(self.local()["criteria"][0]["reason"], "failed")

    def test_suite_reason_matches_selected_test(self):
        for tag, reason in (("skipped", "incomplete"), ("failure", "failed")):
            with self.subTest(tag=tag):
                self.define([{"test": "ok"}, {}])
                xml = f'<testsuite><testcase name="ok"/><testcase name="other"><{tag}/></testcase></testsuite>'
                self.verify(
                    f"open('build/cases.xml','w').write({xml!r})",
                    junit=["build/cases.xml"],
                )
                row = self.local()["criteria"][0]
                self.assertEqual(row["evidence"][0]["outcome"], "passed")
                self.assertEqual(
                    [x["reason"] for x in row["evidence"]], [reason, reason]
                )
                self.assertEqual(row["status"], "failed")
                mcp = server.routes_delivery(self.project, "first", "api")
                self.assertEqual(mcp["criterion"]["reason"], reason)
                ui = json.loads(
                    panel.Session().handle(
                        {
                            "action": "coordinate",
                            "operation": "delivery-panel",
                            "project": self.project,
                            "payload": json.dumps({"workflow": "first"}),
                        }
                    )
                )
                self.assertIn("failed · " + reason, ui["rows"][0]["title"])
                with self.assertRaises(ValueError):
                    self.accept()

    def test_panel_preserves_distinct_environments(self):
        self.define([{"environment": v} for v in ("jdk17", "jdk21")])

        def request(**data):
            return json.loads(
                panel.Session().handle(
                    {
                        "action": "coordinate",
                        "operation": "delivery-panel",
                        "project": self.project,
                        "payload": json.dumps({"workflow": "first", **data}),
                    }
                )
            )

        current = request()
        row = current["rows"][0]
        self.assertIn("jdk17", row["detail"])
        self.assertIn("jdk21", row["detail"])
        saved = request(
            mode="save", revision=current["revision"], intent=current["intent"], **row
        )
        self.assertEqual(current["revision"], saved["revision"])
        self.verify("pass", "jdk21")
        with self.assertRaises(ValueError):
            self.accept()
        row["checks"] = "unit@debug"
        with self.assertRaisesRegex(ValueError, "environment"):
            request(
                mode="save", revision=saved["revision"], intent=saved["intent"], **row
            )
        self.verify("pass", "jdk17")
        self.assertEqual(self.accept(), "confirmed")

    def panel_request(self, **data):
        return json.loads(
            panel.Session().handle(
                {
                    "action": "coordinate",
                    "operation": "delivery-panel",
                    "project": self.project,
                    "payload": json.dumps({"workflow": "first", **data}),
                }
            )
        )

    def draft(self):
        info = self.panel_request()
        row = info["rows"][0]
        row.pop("checks")
        return dict(row, mode="save", revision=info["revision"], intent=info["intent"])

    def test_selector_identity_and_explicit_changes(self):
        self.define(
            [{"test": "API.same", "environment": e} for e in ("jdk17", "jdk21")]
        )
        draft = self.draft()
        stale = self.draft()
        first, second = draft["selectors"]
        first["test"] = "API.renamed"
        new = dict(first, id="new-1", environment=None)
        draft["selectors"] = [second, new, first]
        self.panel_request(**draft)
        updated = self.draft()
        rows = updated["selectors"]
        self.assertEqual(rows[0], second)
        self.assertEqual(rows[2], first)
        self.assertIsNone(rows[1]["environment"])
        with self.assertRaisesRegex(ValueError, "Reload"):
            self.panel_request(**stale)
        updated["removedSelectors"] = [rows.pop(0)["id"]]
        self.panel_request(**updated)
        edited = self.draft()
        self.assertEqual(edited["selectors"][-1], first)
        edited["selectors"][-1]["environment"] = "jdk22"
        self.panel_request(**edited)
        self.assertEqual(self.draft()["selectors"][-1]["environment"], "jdk22")

    def test_incomplete_edits_are_atomic(self):
        self.define(
            [
                {"test": "API.setting", "environment": "jdk17"},
                {"test": "API.other", "environment": "jdk21"},
            ]
        )
        before = self.local("history")
        draft = self.draft()
        one, two = draft["selectors"]
        legacy = {k: v for k, v in draft.items() if k != "selectors"}
        legacy["checks"] = "unit@debug#API.setting, unit@debug#API.other"
        self.assertEqual(self.panel_request(**legacy)["revision"], draft["revision"])
        for bad in [
            dict(legacy, checks="unit@debug#API.renamed, unit@debug#API.other"),
            dict(draft, selectors=[one]),
            dict(draft, selectors=[one, one]),
            dict(draft, selectors=[one, dict(two, id="unknown")]),
            dict(
                draft,
                selectors=[{k: v for k, v in one.items() if k != "environment"}, two],
            ),
        ]:
            with self.assertRaisesRegex(ValueError, "environment"):
                self.panel_request(**dict(bad, text="Do not publish"))
            self.assertEqual(self.local("history"), before)

    def test_clear_binding_requires_fresh_evidence(self):
        self.define([{"environment": "jdk17"}])
        self.verify("pass", "jdk17")
        self.assertEqual(self.accept(), "confirmed")
        draft = self.draft()
        draft["selectors"][0]["environment"] = None
        self.panel_request(**draft)
        self.assertIsNone(self.draft()["selectors"][0]["environment"])
        self.assertEqual(self.local()["criteria"][0]["reason"], "criterion_changed")
        with self.assertRaises(ValueError):
            self.accept()
        self.verify("pass", "jdk21")
        self.assertEqual(self.accept(), "confirmed")

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
    def test_qt_rename_reopen_and_verify_two_environments(self):
        from PySide6.QtCore import QObject
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from test_desktop import PanelTest

        from agent_routes.desktop import Panel

        self.define(
            [
                {"test": "API.setting", "environment": "jdk17"},
                {"test": "API.other", "environment": "jdk21"},
            ]
        )
        app = QApplication.instance() or QApplication([])
        window = Panel()
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        root = window.view.rootObject()
        root.openWorkflow()
        editor = root.findChild(QObject, "workflow-editor")
        self.addCleanup(editor.close)
        editor.setProperty("tab", 3)
        editor.setProperty("root", self.project)
        QTest.qWait(120)

        def item(key):
            return PanelTest().find_item(key, editor.property("contentItem"))

        def submit(key):
            item("delivery-" + key).clicked.emit()
            end = time.monotonic() + 8
            while time.monotonic() < end:
                time.sleep(0.01)
                app.processEvents()
                if not editor.property("working"):
                    return
            self.fail("Panel timeout")

        item("delivery-workflow").setProperty("text", "first")
        submit("open")
        page = item("workflow-delivery")

        def edit():
            value = page.property("result")
            page.edit(
                (value.toVariant() if hasattr(value, "toVariant") else value)["rows"][0]
            )

        edit()
        field = item("delivery-test-0")
        self.assertEqual(field.property("text"), "API.setting")
        field.setProperty("text", "API.renamed")
        submit("save")
        submit("open")
        edit()
        for i, (test, env) in enumerate(
            [("API.renamed", "jdk17"), ("API.other", "jdk21")]
        ):
            self.assertEqual(item(f"delivery-test-{i}").property("text"), test)
            self.assertEqual(item(f"delivery-environment-{i}").property("text"), env)
        xml = '<testsuite tests="2"><testcase classname="API" name="renamed"/><testcase classname="API" name="other"/></testsuite>'
        for env in ["jdk21", "jdk17"]:
            path = f"build/{env}.xml"
            script = f"from pathlib import Path;Path({path!r}).write_text({xml!r})"
            self.assertEqual(self.verify(script, env, junit=[path])["state"], "passed")
            if env == "jdk21":
                self.assertEqual(
                    [x["status"] for x in self.local()["criteria"][0]["evidence"]],
                    ["missing", "passed"],
                )
                with self.assertRaises(ValueError):
                    self.accept()
        self.assertEqual(self.accept(), "confirmed")

    def test_runtime_environment_is_still_checked(self):
        with patch.dict(
            os.environ, JAVA_HOME="fixture-jdk", ANDROID_HOME="fixture-sdk"
        ):
            self.verify("pass")
            self.assertEqual(self.accept(), "confirmed")
            for key in ("JAVA_HOME", "ANDROID_HOME"):
                with patch.dict(os.environ, {key: "changed"}):
                    self.assertEqual(
                        self.local()["criteria"][0]["reason"], "external_inputs_changed"
                    )
