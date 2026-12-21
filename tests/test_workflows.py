"""Named library, local-only commands and consent boundaries."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import config, coordination, panel, process, server, studio, workflows


def action(operation, data=None, project=""):
    # A new client for every operation: no session state may be required.
    return json.loads(
        panel.Session().handle(
            {
                "action": "coordinate",
                "operation": "library-" + operation,
                "project": project,
                "payload": json.dumps(data or {}),
            }
        )
    )


class WorkflowTests(CoordinationFixture):
    def setUp(self):
        super().setUp()
        self.command = self.home / ".agents/skills/workflow-first/SKILL.md"
        self.doc = {
            "name": "Проверка сборки",
            "graph": {
                "version": 1,
                "id": "first",
                "nodes": [
                    process.Step(
                        id="research",
                        outcome=self.node.outcome,
                        acceptance=self.node.acceptance,
                        phase="investigate",
                        owners=["route"],
                        alternatives=["one"],
                    ).model_dump()
                ],
            },
            "layout": {"research": [12, 34]},
        }
        self.binding = {
            "policy": dict(
                self.policy.model_dump(), mode="manual", workflow="first", graph="first"
            ),
            "graph": self.doc["graph"],
        }

    def approve(self):
        self.binding["policy"]["library"] = action("load", {"id": "first"})["key"]
        receipt = studio.editor(self.project, "review-policy", self.binding)
        studio.editor(
            self.project, "confirm-policy", dict(self.binding, stamp=receipt["stamp"])
        )

    def test_create_edit_rename_conflicts_and_delete_without_project(self):
        config.CONFIG.unlink()
        doc = action("save", self.doc)
        self.assertEqual(doc["name"], self.doc["name"])
        self.assertFalse(doc["draft"])
        self.assertFalse(self.command.exists())
        self.assertEqual(action("load", {"id": "first"}, "another"), doc)
        with self.assertRaisesRegex(ValueError, "already exists"):
            action("save", self.doc)
        updated = action(
            "save", dict(doc, name="Second", layout={"research": [200, 400]})
        )
        for op in ("save", "install", "delete"):
            with self.assertRaisesRegex(ValueError, "changed elsewhere"):
                action(op, doc)
        self.assertEqual(action("load", doc), updated)
        updated["graph"]["id"] = "renamed"
        new = action("save", updated)
        self.assertEqual([x["id"] for x in action("list")["items"]], ["renamed"])
        action("delete", new)
        self.assertFalse(action("list")["items"])

    def test_drafts_do_not_execute(self):
        self.doc["graph"]["nodes"][0]["outcome"] = ""
        doc = action("save", self.doc)
        self.assertTrue(doc["draft"])
        self.assertEqual(action("load", doc)["graph"], self.doc["graph"])
        with self.assertRaisesRegex(ValueError, "draft"):
            action("install", doc)
        with self.assertRaises(ValueError):
            self.approve()
        self.assertFalse(coordination.path(self.project).exists())
        self.assertFalse(self.command.exists())
        doc["graph"]["nodes"][0]["outcome"] = "Fixed result"
        self.assertFalse(action("save", doc)["draft"])
        empty = dict(self.doc, graph={"version": 1, "id": "", "nodes": []})
        self.assertEqual(action("save", empty)["id"], "proverka-sborki")
        self.assertEqual(action("save", empty)["id"], "proverka-sborki-2")

    def test_legacy_same_slug_imported_once_no_loss_or_resurrection(self):
        graph = process.Graph.model_validate(self.doc["graph"])
        for i, project in enumerate([self.project, "detached"]):
            process.save(project, graph, {"research": [0, i]})
        original = [p.read_bytes() for p in process.paths(self.project)]
        broken = process.paths("broken")[0]
        config.atomic(broken, "not json")
        summary = action("list")
        self.assertEqual(summary["warnings"], 1)
        self.assertEqual([x["id"] for x in summary["items"]], ["first", "first-2"])
        self.assertEqual(
            {
                action("load", item)["layout"]["research"][1]
                for item in summary["items"]
            },
            {0, 1},
        )
        for item in summary["items"]:
            action("delete", item)
        self.assertFalse(action("list")["items"])
        self.assertEqual(
            original, [p.read_bytes() for p in process.paths(self.project)]
        )
        self.assertFalse(coordination.path(self.project).exists())

    def test_install_is_explicit_and_never_uses_user_text_or_overwrites_edits(self):
        doc = action("save", self.doc)
        action("install", doc)
        self.assertTrue(action("load", doc)["installed"])
        text = self.command.read_text()
        self.assertIn('workflow="first"', text)
        self.assertIn("returned workflow_id", text)
        self.assertIn("routes_preview", text)
        self.assertNotIn(self.node.outcome, text)
        self.assertNotIn(doc["name"], text)
        self.assertNotIn(self.project, text)
        self.assertEqual(
            (self.command.parent / "agents/openai.yaml").read_bytes(), config._POLICY
        )
        self.assertFalse(coordination.path(self.project).exists())
        self.command.write_text("Personal skill")
        with self.assertRaisesRegex(ValueError, "unrelated"):
            action("install", doc)
        action("delete", doc)
        self.assertEqual(self.command.read_text(), "Personal skill")

    def test_command_cleanup_and_failed_commit_rolls_back(self):
        doc = action("save", self.doc)
        with (
            patch.object(config, "write_json", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            action("install", doc)
        self.assertFalse(self.command.exists())
        action("install", doc)
        doc["graph"]["id"] = "second"
        new = action("save", doc)
        self.assertFalse(self.command.exists())
        self.assertFalse(new["installed"])
        action("install", new)
        action("delete", new)
        self.assertFalse((self.command.parent.parent / "workflow-second").exists())

    def test_named_mcp_only_exposes_current_approved_workflow(self):
        doc = action("save", self.doc)
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "first")
        self.approve()
        self.assertFalse(process.paths(self.project)[0].exists())
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "other")
        with self.assertRaises(ValueError):
            server.routes_workflow("other", "first")
        self.assertEqual(
            server.routes_workflow(self.project, "first")["template"], self.doc["graph"]
        )
        preview = self.preview()
        doc = action(
            "save", dict(doc, name="Cosmetic", layout={"research": [100, 120]})
        )
        self.assertEqual(server.routes_workflow(self.project)["template"], doc["graph"])
        doc["graph"]["nodes"][0]["outcome"] = "Changed meaning"
        action("save", doc)
        with self.assertRaisesRegex(server.ToolError, "Renew local consent"):
            self.start(preview)
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "first")
        self.assertFalse(self.started)

    def test_delete_and_recreate_never_inherit_approval_or_preview(self):
        doc = action("save", self.doc)
        self.approve()
        inspection = studio.editor(self.project, "review-policy", self.binding)
        action("delete", doc)
        with self.assertRaises(ValueError):
            self.preview()
        action("save", self.doc)
        with self.assertRaises(ValueError):
            self.preview()
        with self.assertRaisesRegex(ValueError, "changed"):
            studio.editor(
                self.project,
                "confirm-policy",
                dict(self.binding, stamp=inspection["stamp"]),
            )
        self.approve()
        self.assertTrue(self.start()["id"])

    def test_named_command_resolves_the_approved_run_id(self):
        action("save", self.doc)
        self.binding["policy"]["workflow"] = "run-2"
        self.approve()
        info = server.routes_workflow(self.project, "first")
        self.assertEqual(info["workflow_id"], "run-2")
        self.assertEqual(info["template"]["id"], "first")
        with self.assertRaises(ValueError):
            self.preview()
        self.node.workflow_id = "run-2"
        self.assertTrue(self.start()["id"])

    def test_existing_legacy_approval_stays_separate(self):
        graph = process.Graph.model_validate(self.doc["graph"])
        process.save(self.project, graph, {})
        policy = coordination.Policy.model_validate(self.binding["policy"])
        self.assertNotIn("library", policy.model_dump())
        coordination.approve(self.project, policy)
        item = action("list")["items"][0]
        action("delete", item)
        self.assertEqual(
            server.routes_workflow(self.project)["template"], graph.model_dump()
        )
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "first")

    def test_project_approval_does_not_rebind_a_migrated_name(self):
        graph = process.Graph.model_validate(self.doc["graph"])
        process.save(self.project, graph, {})
        policy = coordination.Policy.model_validate(self.binding["policy"])
        coordination.approve(self.project, policy)
        consent = coordination.access(self.project, "codex")[2]
        action("list")
        receipt = studio.editor(self.project, "review-policy", self.binding)
        self.assertNotIn("library", receipt["proposed"])
        studio.editor(
            self.project, "confirm-policy", dict(self.binding, stamp=receipt["stamp"])
        )
        self.assertEqual(coordination.access(self.project, "codex")[2], consent)
        doc = action("load", {"id": "first"})
        doc["graph"]["nodes"][0]["outcome"] = "Different project"
        action("save", doc)
        self.binding["graph"] = doc["graph"]
        with self.assertRaisesRegex(ValueError, "edited template"):
            studio.editor(self.project, "review-policy", self.binding)
        self.approve()
        self.assertNotEqual(coordination.access(self.project, "codex")[2], consent)

    def test_named_multiple_goals_and_duplicate_protection(self):
        self.doc["graph"]["nodes"][0].update(owners=["self"], alternatives=[])
        action("save", self.doc)
        self.approve()
        self.node.owner = "self"
        self.args.update(route="coordinator", members=None)
        result = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, result["id"], 1, "self", state)
        self.binding["policy"]["workflow"] = self.node.workflow_id = "run-2"
        self.approve()
        with self.assertRaisesRegex(ValueError, "Already accepted"):
            self.preview()
        self.args["tasks"][0].goal = "Investigate a different issue"
        self.assertTrue(self.start(key="second")["id"])
        self.assertNotIn(
            "goal_digest", server.routes_workflow(self.project, "first")["attempts"][0]
        )
        self.binding["policy"]["workflow"] = self.node.workflow_id = "run-3"
        self.approve()
        self.args["tasks"][0].goal = "Fresh investigation"
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.preview()

    def test_named_automatic_progress_filters_to_the_selected_run(self):
        action("save", self.doc)
        self.binding["policy"].update(mode="auto", workflow=None)
        self.approve()
        self.node.workflow_id = "other"
        self.start()
        view = server.routes_workflow(self.project, "first")
        self.assertEqual(view["workflow_id"], "first")
        self.assertFalse(view["attempts"])
        self.assertFalse(view["stages"])
        self.assertEqual(
            server.routes_workflow(self.project)["attempts"][0]["workflow"], "other"
        )

    def test_edited_skill_bytes_preserved_and_incomplete_install_repairable(self):
        doc = action("save", self.doc)
        action("install", doc)
        sidecar = self.command.parent / "agents/openai.yaml"
        sidecar.unlink()
        self.assertFalse(action("list")["items"][0]["installed"])
        action("install", doc)
        self.assertEqual(sidecar.read_bytes(), config._POLICY)
        sidecar.unlink()
        action("delete", doc)
        self.assertFalse(self.command.exists())
        for edit in (lambda raw: raw.replace(b"\n", b"\r\n"), lambda _: b"\xff\xfe"):
            doc = action("save", self.doc)
            action("install", doc)
            modified = edit(self.command.read_bytes())
            self.command.write_bytes(modified)
            self.assertFalse(action("list")["items"][0]["installed"])
            action("delete", doc)
            self.assertEqual(self.command.read_bytes(), modified)
            self.command.unlink()
            sidecar.unlink()
            sidecar.parent.rmdir()

    def test_migration_waits_for_matching_legacy_positions(self):
        graph = process.Graph.model_validate(self.doc["graph"])
        process.save(self.project, graph, {})
        graph.nodes[0].outcome = "After legacy update"
        saved = Event()
        release = Event()
        write = config.write_json

        def pause(path, data):
            write(path, data)
            if path.name == "graph.json":
                saved.set()
                self.assertTrue(release.wait(5))

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(config, "write_json", pause),
        ):
            save = pool.submit(process.save, self.project, graph, self.doc["layout"])
            try:
                self.assertTrue(saved.wait(5))
                listing = pool.submit(action, "list")
                with self.assertRaises(TimeoutError):
                    listing.result(timeout=0.1)
            finally:
                release.set()
            save.result()
            self.assertEqual(len(listing.result()["items"]), 1)
        self.assertEqual(len(action("list")["items"]), 1)
        self.assertEqual(action("load", {"id": "first"})["layout"], self.doc["layout"])

    def test_recover_valid_graph_even_if_layout_is_corrupt(self):
        graph = process.Graph.model_validate(self.doc["graph"])
        process.save(self.project, graph, {})
        process.paths(self.project)[1].write_text("bad")
        self.assertEqual(action("list")["warnings"], 1)
        self.assertEqual(action("load", {"id": "first"})["graph"], self.doc["graph"])

    def test_local_checks_accept_pending_automatic_command(self):
        self.doc["graph"]["id"] = ""
        result = studio.editor("", "structure", dict(self.doc, accepted=[], choices={}))
        self.assertEqual(result["nodes"][0]["state"], "ready")
        self.assertTrue(studio.editor("", "export", self.doc)["nodes"])
        self.assertFalse(workflows.read().items)

    def test_invalid_slug_cannot_write_a_command(self):
        self.doc["graph"]["id"] = "../first"
        with self.assertRaises(ValueError):
            action("save", self.doc)
        self.assertFalse(workflows.read().items)
