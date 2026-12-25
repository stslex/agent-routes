"""Named library, local-only commands and consent boundaries."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from test_coordination import CoordinationFixture

from agent_routes import (
    config,
    coordination,
    ownership,
    panel,
    process,
    server,
    studio,
    workflows,
    workspace,
)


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

    def test_host_paths_are_explicit_portable_and_limited_to_implementation(self):
        step = self.doc["graph"]["nodes"][0]
        self.assertNotIn("host_paths", step)
        step["phase"] = "implement"
        draft = action("save", self.doc)
        self.assertTrue(draft["draft"])
        draft["graph"]["nodes"][0]["host_paths"] = True
        doc = action("save", draft)
        self.assertFalse(doc["draft"])
        graph = process.Graph.model_validate(action("load", doc)["graph"])
        imported = studio.editor("", "transfer", {"text": json.dumps(graph.portable()), "bindings": ["two"]})
        self.assertTrue(imported["graph"]["nodes"][0]["host_paths"])
        self.assertEqual(imported["graph"]["nodes"][0]["writes"], [])
        action("install", doc)
        self.assertIn("host_paths=true", self.command.read_text())
        self.assertTrue(workflows.installed(graph.id)[1].nodes[0].host_paths)
        for update in ({"writes": ["src"]}, {"phase": "investigate"}, {"owners": ["native", "route"]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                process.Graph(version=1, id="invalid", nodes=[graph.nodes[0].model_copy(update=update)])
        self.assertFalse(coordination.path(self.project).exists())
        self.launch.assert_not_called()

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

    def test_git_only_instructions_remain_usable_until_local_update(self):
        doc = action("save", self.doc)
        action("install", doc)
        lib = workflows.read()
        entry = lib.items["first"]
        previous = workflows._command_bytes(entry.graph, legacy=True)
        self.command.write_bytes(previous)
        entry.skill = hashlib.sha256(previous).hexdigest()
        config.write_json(workflows._path(), lib.model_dump())
        self.assertTrue(action("load", doc)["needsUpdate"])
        self.assertEqual(workflows.installed("first")[0], doc["key"])
        self.assertEqual(self.command.read_bytes(), previous)
        action("install", doc)
        self.assertFalse(action("load", doc)["needsUpdate"])
        self.assertIn("standalone code folder", self.command.read_text())

    def test_older_owned_command_offers_an_explicit_update(self):
        doc = action("save", self.doc)
        action("install", doc)
        previous = b"Previous generated command without goal"
        self.command.write_bytes(previous)
        lib = workflows.read()
        lib.items["first"].skill = hashlib.sha256(previous).hexdigest()
        config.write_json(workflows._path(), lib.model_dump())
        self.assertFalse(action("list")["items"][0]["installed"])
        self.assertEqual(self.command.read_bytes(), previous)
        with self.assertRaisesRegex(ValueError, "install"):
            workflows.installed("first")
        action("install", doc)
        self.assertTrue(action("load", doc)["installed"])
        self.assertIn("goal=<user task>", self.command.read_text())
        self.assertEqual(workflows.installed("first")[0], doc["key"])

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

    def accept_local(self):
        self.node.owner = "self"
        self.args.update(route="coordinator", members=None)
        result = self.start()
        for state in ("ready", "accepted"):
            server.routes_decide(self.project, result["id"], result["generation"], "self", state)
        return result

    def test_installed_commands_share_grants_but_not_runs(self):
        self.doc["graph"]["nodes"][0].update(owners=["self"], alternatives=[])
        for slug in ("first", "second"):
            self.doc["graph"]["id"] = slug
            action("install", action("save", self.doc))
        self.policy.mode = "commands"
        coordination.approve(self.project, self.policy)
        with self.assertRaisesRegex(ValueError, "routes_workflow"):
            self.preview()
        with self.assertRaisesRegex(ValueError, "Describe the task"):
            server.routes_workflow(self.project, "first")
        first = server.routes_workflow(self.project, "first", goal="Review the API")
        self.node.workflow_id = first["workflow_id"]
        result = self.accept_local()
        other = server.routes_workflow(self.project, "second", goal="Review docs")
        self.assertNotEqual(first["workflow_id"], other["workflow_id"])
        self.assertEqual(other["attempts"], [])
        self.assertEqual(other["template"]["id"], "second")
        self.node.workflow_id = other["workflow_id"]
        self.args["tasks"][0].goal = "Review docs"
        self.assertTrue(self.preview())
        again = server.routes_workflow(self.project, "first", goal=" review   THE api ")
        resume = server.routes_workflow(self.project, "first", run_id=first["workflow_id"])
        self.assertEqual(again, resume)
        self.assertEqual(again["attempts"][0]["handle"], result["id"])
        self.assertNotIn("Review the API", json.dumps(again))
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "second", run_id=first["workflow_id"])
        with self.assertRaises(ValueError):
            server.routes_workflow(self.project, "first", run_id=first["workflow_id"], goal="other")
        history = server.routes_workflow(self.project)
        self.assertEqual(len(history["attempts"]), 1)
        self.assertEqual(history["stages"][first["workflow_id"]][0]["state"], "accepted")
        self.assertIn("$workflow-first", studio.editor(self.project, "overview", {})["runs"][0]["title"])
        studio.editor(self.project, "revoke", {})
        with self.assertRaises(ValueError):
            self.preview()
        coordination.approve(self.project, self.policy)
        with self.assertRaises(ValueError):
            self.preview()

    def test_preview_identifies_empty_repository_and_unknown_base(self):
        coordination.approve(self.project, self.policy)
        self.node.owner = "self"
        self.args.update(route="coordinator", members=None, base="missing-branch")
        with self.assertRaisesRegex(server.ToolError, "Git base"):
            self.preview()
        empty = self.home / "empty"
        empty.mkdir()
        workspace.git(empty, "init", "--template=")
        self.settings.projects[str(empty)] = False
        self.settings.access[str(empty)] = ["codex"]
        config.save(self.settings)
        coordination.approve(str(empty), self.policy)
        self.args.update(project=str(empty), base="HEAD")
        with self.assertRaisesRegex(server.ToolError, "at least one commit"):
            self.preview()

    def test_denied_decision_stops_before_reading_the_journal(self):
        coordination.approve(self.project, self.policy)
        with patch.object(ownership, "load") as read:
            with self.assertRaisesRegex(ValueError, "off"):
                coordination.transition(self.project, "agy", "0" * 16, 1, "self", "ready")
            read.assert_not_called()
        studio.editor(self.project, "pause", {})
        with patch.object(ownership, "load") as read:
            with self.assertRaisesRegex(server.ToolError, "paused"):
                server.routes_decide(self.project, "0" * 16, 1, "self", "ready")
            read.assert_not_called()

    def test_command_policy_errors_reach_the_mcp_client(self):
        self.doc["graph"]["nodes"][0].update(owners=["native"], alternatives=[])
        action("install", action("save", self.doc))
        graph = process.Graph.model_validate(self.doc["graph"])
        with self.assertRaisesRegex(server.ToolError, "coordination is off"):
            server.routes_capabilities(self.project, "investigate")
        self.policy.mode = "commands"
        self.policy.native = "managed"
        receipt = studio.editor(self.project, "review-policy", {"policy": self.policy.model_dump()})
        self.assertIn("Installed commands only, including future installations", receipt["text"])
        self.assertNotIn("Any valid plan", receipt["text"])
        coordination.approve(self.project, self.policy)
        with self.assertRaisesRegex(server.ToolError, "research.*Hybrid"):
            server.routes_workflow(self.project, "first", goal="Investigate a task")
        with self.assertRaisesRegex(server.ToolError, "research.*Hybrid"):
            server.routes_check_plan(self.project, graph, {}, [])
        self.assertFalse(self.started)

    def test_command_dispatch_resume_and_history_after_uninstall(self):
        doc = action("save", self.doc)
        action("install", doc)
        self.policy.mode = "commands"
        coordination.approve(self.project, self.policy)
        name = server.routes_workflow(self.project, "first", goal="private task")["workflow_id"]
        self.node.workflow_id = name
        handle = self.start()
        self.assertEqual(self.work(handle)["state"], "done")
        self.assertEqual(self.started, ["fixture-one"])
        resume = server.routes_workflow(self.project, "first", run_id=name)
        self.assertEqual(resume["attempts"][0]["state"], "ready")
        server.routes_decide(self.project, handle["id"], handle["generation"], "route", "accepted")
        action("delete", doc)
        after = server.routes_workflow(self.project)
        self.assertFalse(after["attempts"])
        self.assertFalse(after["stages"])
        local = studio.editor(self.project, "overview", {})
        self.assertNotIn(name, local["workflows"])
        self.assertIn("$workflow-first", local["runs"][0]["title"])
        self.assertNotIn("handle", local["runs"][0])
        with self.assertRaisesRegex(ValueError, "not found"):
            server.routes_workflow(self.project, "first", run_id=name)
        action("install", action("save", self.doc))
        self.assertFalse(server.routes_workflow(self.project)["attempts"])

    def test_new_revision_hides_old_attempts_and_keeps_other_commands_active(self):
        self.doc["graph"]["nodes"][0].update(owners=["self"], alternatives=[])
        doc = action("save", self.doc)
        action("install", doc)
        self.doc["graph"]["id"] = "second"
        action("install", action("save", self.doc))
        self.policy.mode = "commands"
        coordination.approve(self.project, self.policy)
        self.node.workflow_id = server.routes_workflow(self.project, "first", goal="API")["workflow_id"]
        self.accept_local()
        self.node.workflow_id = server.routes_workflow(self.project, "second", goal="Docs")["workflow_id"]
        self.args["tasks"][0].goal = "Read docs"
        handle = self.start(key="docs")
        doc["graph"]["nodes"][0]["acceptance"] = "Verify changed API"
        action("install", action("save", doc))
        current = server.routes_workflow(self.project)
        self.assertEqual([a["handle"] for a in current["attempts"]], [handle["id"]])
        self.assertEqual(list(current["stages"]), [self.node.workflow_id])
        action("delete", action("load", {"id": "second"}))
        with self.assertRaisesRegex(server.ToolError, "not found"):
            server.routes_decide(self.project, handle["id"], handle["generation"], "self", "ready")
        self.assertIn(handle["id"], {r.get("handle") for r in studio.editor(self.project, "overview", {})["runs"]})

    def test_commands_require_install_and_recheck_revision_and_model(self):
        doc = action("save", self.doc)
        self.policy.mode = "commands"
        coordination.approve(self.project, self.policy)
        with self.assertRaisesRegex(ValueError, "install"):
            server.routes_workflow(self.project, "first")
        action("install", doc)
        self.node.workflow_id = server.routes_workflow(self.project, "first", goal="test")["workflow_id"]
        preview = self.preview()
        doc = action("save", dict(doc, name="New name"))
        self.assertEqual(self.preview(), preview)
        doc["graph"]["nodes"][0]["outcome"] = "New result"
        doc = action("save", doc)
        self.assertFalse(doc["installed"])
        action("install", doc)
        with self.assertRaisesRegex(server.ToolError, "changed"):
            self.start(preview)
        doc["graph"]["nodes"][0]["models"] = {"one": "outside"}
        action("install", action("save", doc))
        with self.assertRaisesRegex(ValueError, "outside the approved models"):
            server.routes_workflow(self.project, "first", goal="test")
        self.assertFalse(self.started)

    def test_automatic_named_goal_can_start_again_but_cannot_duplicate(self):
        self.doc["graph"]["nodes"][0].update(owners=["self"], alternatives=[])
        action("save", self.doc)
        self.binding["policy"].update(mode="auto", workflow=None)
        self.approve()
        self.node.workflow_id = server.routes_workflow(self.project, "first", goal="First")["workflow_id"]
        self.accept_local()
        self.node.workflow_id = server.routes_workflow(self.project, "first", goal="Second")["workflow_id"]
        with self.assertRaisesRegex(ValueError, "Already accepted"):
            self.preview()
        self.args["tasks"][0].goal = "Investigate a different issue"
        self.assertTrue(self.preview())

    def test_legacy_reapproval_proposes_fresh_id_after_switch(self):
        self.doc["graph"]["nodes"][0].update(owners=["self"], alternatives=[])
        action("save", self.doc)
        self.approve()
        self.accept_local()
        self.doc["graph"]["id"] = "second"
        second = action("save", self.doc)
        coordination.approve(self.project, self.policy.model_copy(update={
            "graph": "second", "library": second["key"],
        }))
        self.doc["graph"]["id"] = "first"
        receipt = studio.editor(self.project, "review-policy", self.binding)
        self.assertEqual(receipt["proposed"]["workflow"], "first-2")
        self.approve()
        self.node.workflow_id = server.routes_workflow(self.project, "first")["workflow_id"]
        self.assertEqual(self.node.workflow_id, "first-2")
        self.args["tasks"][0].goal = "Investigate another issue"
        self.assertTrue(self.preview())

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
        self.assertEqual(view, server.routes_workflow(self.project, "first", run_id=view["workflow_id"]))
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
