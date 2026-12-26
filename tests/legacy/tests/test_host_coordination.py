"""P0 tests: host-independent Coordination v1 (H1-H8)."""

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from typing import get_args
from unittest.mock import patch

from pydantic import ValidationError

from agent_routes import (
    analytics,
    config,
    coordinator,
    delivery,
    diagnostics,
    discovery,
    evidence,
    history,
    jobs,
    models,
    ownership,
    permissions,
    process,
    quota,
    recipes,
    replacement,
    server,
    studio,
    workflows,
    workspace,
)
from agent_routes import coordination as co

HOSTS = list(get_args(discovery.HostId))


def _make_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    workspace.git(path, "init", "--template=")
    (path / "tracked").write_text("before\n")
    workspace.git(path, "add", "tracked")
    workspace.git(
        path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-m",
        "base",
    )
    return str(path.resolve())


def _fake_hermes_profile(home: Path, name: str, model: str) -> None:
    profile = home / ".hermes" / "profiles" / name
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "config.yaml").write_text(
        "model:\n"
        f"  provider: custom:{name}\n"
        f"  default: {model}\n"
        "providers:\n"
        f"  {name}:\n"
        f"    model: {model}\n"
        "    base_url: https://provider.example/v1\n"
        "    key_env: FAKE_KEY\n"
    )
    (profile / ".env").write_text("FAKE_KEY=secret-test-key\n")


class HostCoordinationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name).resolve()
        self.project = _make_repo(self.home / "repo")
        self.file = Path(self.project) / "tracked"
        _fake_hermes_profile(self.home, "one", "fixture-one")
        _fake_hermes_profile(self.home, "two", "fixture-two")
        targets = {
            "one": config.Target(name="One", kind="hermes", model="fixture-one", profile="one"),
            "two": config.Target(name="Two", kind="hermes", model="fixture-two", profile="two"),
        }
        routes = {
            "team": config.Route(
                name="Team",
                members=["one", "two"],
                limit=2,
                review_policy="always",
                review_mode="independent",
            )
        }
        self.settings = config.Settings(
            targets=targets,
            routes=routes,
            projects={self.project: False},
        )
        self.patches = [
            patch.object(config, "HOME", self.home),
            patch.object(config, "CONFIG", self.home / "config.json"),
            patch.object(history, "RUNS", self.home / "runs"),
            patch.object(history, "STATE", self.home / "state"),
            patch.object(server, "host", "codex"),
            patch.dict(os.environ, {"HOME": str(self.home)}, clear=False),
            patch.object(jobs, "launch_cli"),
            patch.object(jobs.sandbox, "backend", return_value=object()),
        ]
        for p in self.patches:
            p.start()
        for var in ("CODEX_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "OPENCODE_CONFIG"):
            os.environ.pop(var, None)
        self.launch = self.patches[-2].target.launch_cli
        config.save(self.settings)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def _pin(self, key: str) -> str:
        return permissions.resolve(key, self.settings.targets[key]).fingerprint

    def _grant_only(self, allowed_hosts: list[str], worker_keys: list[str] = ()) -> None:
        workers = {k: self._pin(k) for k in worker_keys}
        self.settings.policies[self.project] = config.ProjectPolicy(
            hosts=allowed_hosts, workers=workers
        )
        config.save(self.settings)

    def _without_codex(self):
        real_which = shutil.which

        def fake_which(name):
            if name == "codex":
                return None
            if name == "hermes":
                return sys.executable
            return real_which(name)

        return patch.object(discovery, "which", side_effect=fake_which)

    def _policy(self, host: str, mode: str = "manual", **extra) -> co.Policy:
        base = {
            "version": 1,
            "host": host,
            "mode": mode,
            "workflow": "first" if mode == "manual" else None,
            "native": "managed",
            "routes": [],
            "targets": {},
            "groups": {},
        }
        base.update(extra)
        return co.Policy.model_validate(base)

    def _self_args(
        self,
        workflow_id="first",
        task_id="check-self",
        outcome="Check local state",
        goal="Verify state",
    ):
        return {
            "project": self.project,
            "route": "coordinator",
            "phase": "investigate",
            "tasks": [jobs.Task(goal=goal)],
            "node": co.Node(
                workflow_id=workflow_id,
                task_id=task_id,
                owner="self",
                reason="coupled",
                outcome=outcome,
                acceptance="Confirm local evidence",
            ),
        }

    def test_h1_schema_accepts_all_hosts_and_rejects_missing_or_unknown(self):
        settings = config.Settings(
            routes={},
            targets={},
            projects={self.project: False},
            policies={self.project: config.ProjectPolicy(hosts=HOSTS)},
        )
        self.assertEqual(set(co.HOST_CAPABILITIES), set(HOSTS))
        for host in HOSTS:
            self.assertTrue(settings.host_allowed(self.project, host))
            policy = self._policy(host)
            self.assertEqual(policy.host, host)
        with self.assertRaises(ValidationError) as missing:
            co.Policy(version=1, mode="manual", workflow="w", routes=[], targets={}, groups={})
        self.assertEqual(missing.exception.errors()[0]["loc"], ("host",))
        with self.assertRaises(ValidationError) as bad:
            co.Policy(version=1, host="unknown", mode="manual", workflow="w", routes=[], targets={}, groups={})
        self.assertEqual(bad.exception.errors()[0]["loc"], ("host",))

    def test_any_approved_host_can_choose_paths_without_a_codex_dependency(self):
        args = self._self_args()
        step = process.Step(
            id=args["node"].task_id, phase="implement", owners=["self"], host_paths=True,
            outcome=args["node"].outcome, acceptance=args["node"].acceptance,
        )
        graph = process.Graph(version=1, id="edit", nodes=[step])
        process.save(self.project, graph, {})
        args["phase"] = "implement"
        args["node"].writes = ["tracked"]
        args["tasks"][0].paths = ["tracked"]
        for host in HOSTS:
            with self.subTest(host=host), self._without_codex(), patch.object(server, "host", host):
                self._grant_only([host])
                co.approve(self.project, self._policy(host, graph=graph.id))
                plan = server.routes_check_plan(self.project, graph, {step.id: "self"}, [])
                self.assertTrue(plan["nodes"][0]["host_paths"])
                self.assertEqual(server.routes_preview(**args)["writes"], ["tracked"])
        self.launch.assert_not_called()

    def _install_local_check(self):
        step = process.Step(
            id="check-self",
            outcome="Check local state",
            acceptance="Confirm local evidence",
            phase="investigate",
            owners=["self"],
        )
        saved = workflows.editor(
            "library-save",
            {
                "name": "Local check",
                "graph": {"version": 1, "id": "local-check", "nodes": [step.model_dump()]},
                "layout": {},
            },
        )
        workflows.editor("library-install", {"id": saved["id"], "version": saved["version"]})

    def test_h1_h5_all_hosts_and_modes_without_codex(self):
        self._install_local_check()

        self.assertEqual(set(co.HOST_CAPABILITIES), set(HOSTS))
        for host in HOSTS:
            for mode in ("manual", "commands", "auto"):
                with self.subTest(host=host, mode=mode):
                    self._grant_only([host])
                    policy = self._policy(host, mode)
                    ctx = self._without_codex() if host != "codex" else patch.object(discovery, "which", wraps=shutil.which)
                    with ctx, patch.object(server, "host", host):
                        if host != "codex":
                            self.assertFalse((self.home / ".codex").exists())
                            self.assertIsNone(discovery.which("codex"))
                        co.approve(self.project, policy)
                        cap = server.routes_capabilities(self.project, "investigate")
                        self.assertEqual(cap["host"], host)
                        self.assertEqual(cap["mode"], mode)
                        if mode == "commands":
                            wf = server.routes_workflow(self.project, "local-check", goal=f"Check {host}")
                            wf_id = wf["workflow_id"]
                        else:
                            wf_id = "first" if mode == "manual" else f"auto-{host}"
                        args = self._self_args(
                            workflow_id=wf_id,
                            outcome="Check local state" if mode == "commands" else f"Check local state ({host}/{mode})",
                            goal=f"Verify {host} in {mode} mode",
                        )
                        preview = server.routes_preview(**args)
                        self.assertTrue(preview["allowed"])
                        handle = server.routes_start(
                            **args,
                            preview_id=preview["preview_id"],
                            request_id=f"req-{host}-{mode}",
                        )
                        self.assertEqual(handle["owner"], "self")
                        # Replay returns exact receipt
                        self.assertEqual(
                            server.routes_start(
                                **args,
                                preview_id=preview["preview_id"],
                                request_id=f"req-{host}-{mode}",
                            ),
                            handle,
                        )
                        server.routes_decide(self.project, handle["id"], handle["generation"], "self", "ready")
                        server.routes_decide(self.project, handle["id"], handle["generation"], "self", "accepted")
                        status = server.routes_delivery(self.project, wf_id)
                        self.assertEqual(status["status"], "not_configured")
                        coordinator.local(self.project, "revoke", {})

    def test_cli_host_is_checked_after_waiting_for_the_project_lock(self):
        project = self.project
        self._grant_only(["opencode", "zcode"])
        parser = argparse.ArgumentParser()
        coordinator.cli(parser)
        real_lock = ownership.locked_digest

        def switch_before_lock(key):
            # Another writer commits after argument validation, just before
            # this operation acquires the project lock.
            with patch.object(ownership, "locked_digest", real_lock):
                co.approve(project, self._policy("zcode"))
            return real_lock(key)

        attempts = ("release", "retry", "renew-review", "resolve-finding", "preview-replacement", "accept-replacement")
        for action in ("pause", "resume", "revoke", "history", "verify", "import-report", "save", "recipe", *attempts):
            with self.subTest(action=action):
                co.approve(project, self._policy("opencode"))
                options = [action, "--host", "opencode", "--project", project]
                if action in ("history", "verify", "import-report"):
                    options += ["--workflow", "first"]
                if action in ("verify", "import-report"):
                    options += ["--check", "unit", "--environment", "local"]
                if action == "import-report":
                    options += ["--junit", "report.xml"]
                if action == "save":
                    options += ["--json", json.dumps({"graph": process.demo().model_dump()})]
                if action == "recipe":
                    options += ["--json", json.dumps({"action": "disable", "scope": "sample"})]
                if action in attempts:
                    options += ["--json", json.dumps({
                        "handle": "0123456789abcdef", "generation": 1, "workflow": "first",
                        "finding": "issue", "reason": "Resolved",
                    })]
                args = parser.parse_args(options)
                args.argv = [sys.executable, "-c", "pass"] if action == "verify" else []
                with (
                    patch.object(ownership, "locked_digest", side_effect=switch_before_lock) as lock,
                    self.assertRaisesRegex(ValueError, "different coordinating host|off for this host"),
                ):
                    coordinator.run(args)
                lock.assert_called_once()
                consent = co.access(project, "zcode")[2]
                self.assertFalse(evidence.load(project, "first", consent)["checks"])
                self.assertFalse(process.paths(project)[0].exists())

        consent = co.access(project, "zcode")[2]
        coordinator.run(parser.parse_args(["pause", "--host", "zcode", "--project", project]))
        self.assertTrue(history.read_json(co.path(project))["paused"])
        coordinator.run(parser.parse_args(["resume", "--project", project]))
        self.assertEqual(co.access(project, "zcode")[2], consent)

    def test_command_can_restart_after_host_round_trip_without_reusing_old_acceptance(self):
        project = self.project
        self._grant_only(["opencode", "agy"])
        self._install_local_check()
        server.host = "opencode"
        policy = self._policy("opencode", "commands")
        co.approve(project, policy)
        first = server.routes_workflow(project, "local-check", goal="Verify state")["workflow_id"]
        args = self._self_args(workflow_id=first)
        preview = server.routes_preview(**args)
        handle = server.routes_start(**args, preview_id=preview["preview_id"], request_id="first")
        for state in ("ready", "accepted"):
            server.routes_decide(project, handle["id"], handle["generation"], "self", state)
        with self.assertRaisesRegex(server.ManagedRefusal, "Already accepted"):
            server.routes_preview(**args)

        co.approve(project, self._policy("agy", "commands"))
        co.approve(project, policy)
        with self.assertRaisesRegex(server.ManagedRefusal, "different workflow, revision or consent"):
            server.routes_workflow(project, "local-check", run_id=first)
        fresh = server.routes_workflow(project, "local-check", goal="Verify state")
        self.assertNotEqual(first, fresh["workflow_id"])
        self.assertFalse(fresh["attempts"])
        args = self._self_args(workflow_id=fresh["workflow_id"])
        preview = server.routes_preview(**args)
        self.assertEqual(preview["generation"], 2)
        with self.assertRaisesRegex(server.ToolError, "expired consent"):
            server.routes_start(**args, preview_id=preview["preview_id"], request_id="first")
        second = server.routes_start(**args, preview_id=preview["preview_id"], request_id="second")
        self.assertEqual(second["generation"], 2)
        with self.assertRaisesRegex(server.ManagedRefusal, "Duplicate"):
            server.routes_preview(**args)
        co.approve(project, self._policy("agy", "commands"))
        co.approve(project, policy)
        third = server.routes_workflow(project, "local-check", goal="Verify state")
        with self.assertRaisesRegex(server.ManagedRefusal, "Duplicate"):
            server.routes_preview(**self._self_args(workflow_id=third["workflow_id"]))

    def test_invalid_saved_policy_requires_fresh_local_approval(self):
        project = self.project
        self._grant_only(["opencode"])
        server.host = "opencode"
        policy = self._policy("opencode")
        co.approve(project, policy)
        file = co.path(project)
        previous = history.read_json(file)
        cases = {
            "truncated": '{"policy":',
            "array": "[]",
            "null": "null",
            "invalid consent": json.dumps({**previous, "consent": "bad"}),
            "invalid stamp": json.dumps({**previous, "stamp": 0}),
            "invalid pause": json.dumps({**previous, "paused": 0}),
            "invalid policy": json.dumps({**previous, "policy": {}}),
        }
        for field in previous:
            cases["missing " + field] = json.dumps({k: v for k, v in previous.items() if k != field})
        for name, corrupt in cases.items():
            with self.subTest(case=name):
                file.write_text(corrupt)
                with self.assertRaisesRegex(server.ManagedRefusal, "off for this host"):
                    server.routes_capabilities(project, "investigate")
                with self.assertRaisesRegex(ValueError, "invalid"):
                    coordinator.local(project, "resume", {})
                overview = studio.editor(project, "overview", {})
                self.assertIsNone(overview["host"])
                self.assertIn("invalid", overview["status"])
                info = studio.editor(project, "review-policy", {"policy": policy.model_dump()})
                self.assertIsNone(info["current"])
                studio.editor(project, "confirm-policy", {"policy": info["proposed"], "stamp": info["stamp"]})
                self.assertNotEqual(previous["consent"], history.read_json(file)["consent"])
                self.assertEqual(co.access(project, "opencode")[1], policy)

    def test_explicit_approval_can_replace_unreadable_policy(self):
        project = self.project
        self._grant_only(["opencode"])
        policy = self._policy("opencode")
        co.approve(project, policy)
        previous = co.access(project, "opencode")[2]
        read = history.read_json

        def unreadable(path):
            if path == co.path(project):
                raise PermissionError
            return read(path)

        with patch.object(history, "read_json", side_effect=unreadable):
            with self.assertRaisesRegex(ValueError, "off for this host"):
                co.access(project, "opencode")
            overview = studio.editor(project, "overview", {})
            self.assertIn("invalid", overview["status"])
            info = studio.editor(project, "review-policy", {"policy": policy.model_dump()})
            self.assertIsNone(info["current"])
            studio.editor(project, "confirm-policy", {"policy": info["proposed"], "stamp": info["stamp"]})
        self.assertNotEqual(co.access(project, "opencode")[2], previous)

    def test_mcp_diagnostics_do_not_reveal_another_coordinating_host(self):
        self.settings.targets["agy-diag"] = config.Target(name="Agy", kind="agy", model="gemini-test")
        self._grant_only(["opencode", "agy"])
        co.approve(self.project, self._policy("opencode"))
        server.host = "agy"
        with patch.object(discovery, "command", side_effect=ValueError("not installed")):
            local = diagnostics.test_connection("agy-diag", self.project, host="agy")
            remote = server.routes_diagnose("agy-diag", self.project)
        self.assertIn("OpenCode 2", next(c["detail"] for c in local["checks"] if c["id"] == "coordination_host"))
        self.assertNotIn("coordination_host", {c["id"] for c in remote["checks"]})
        self.assertNotIn("OpenCode 2", json.dumps(remote))
        self.assertIn("host_grant", {c["id"] for c in remote["checks"]})

    def test_editor_identifies_reservations_before_and_after_host_change(self):
        project = self.project
        self._grant_only(["opencode", "agy", "zcode"])
        server.host = "opencode"
        co.approve(project, self._policy("opencode"))
        args = self._self_args()
        preview = server.routes_preview(**args)
        handle = server.routes_start(**args, preview_id=preview["preview_id"], request_id="reserve")
        draft = self._policy("agy").model_dump()
        info = studio.editor(project, "review-policy", {"policy": draft})
        self.assertEqual(info["host_change"], {
            "from": "opencode", "to": "agy",
            "active_reservations": [{
                "handle": handle["id"], "generation": 1, "state": "reserved", "host": "opencode",
            }],
        })
        self.assertIn(handle["id"], info["text"])
        studio.editor(project, "confirm-policy", {"policy": draft, "stamp": info["stamp"]})
        again = studio.editor(project, "review-policy", {"policy": self._policy("zcode").model_dump()})
        self.assertEqual(again["host_change"]["from"], "agy")
        self.assertEqual(again["host_change"]["active_reservations"], info["host_change"]["active_reservations"])
        self.assertIn("OpenCode 2", again["text"])
        for action in (None, "pause", "revoke", "corrupt"):
            with self.subTest(action=action):
                if action == "corrupt":
                    co.path(project).write_text("null")
                elif action:
                    coordinator.local(project, action, {})
                rows = studio.editor(project, "overview", {})["runs"]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["handle"], handle["id"])
                self.assertEqual(rows[0]["host"], "opencode")
                self.assertIn("OpenCode 2", rows[0]["title"])

    def test_h1_h5_real_stdio_mcp_with_host_flag_and_no_codex_env(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        # Build a filtered PATH directory with python and git but NO codex binary
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for tool in ("git", "bash", "env"):
            found = shutil.which(tool)
            if found:
                (bin_dir / tool).symlink_to(found)
        self.assertEqual(set(co.HOST_CAPABILITIES), set(HOSTS))
        for host in HOSTS:
            with self.subTest(stdio_host=host):
                self._grant_only([host])
                co.approve(self.project, self._policy(host, "manual"))
                xdg_cfg = self.home / f"cfg-{host}"
                xdg_state = self.home / f"state-{host}"
                (xdg_cfg / "agent-routes").mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.home / "config.json", xdg_cfg / "agent-routes" / "config.json")
                # Also copy coordination policy into XDG_CONFIG_HOME/agent-routes
                coord_src = self.home / "coordination-v1"
                if coord_src.exists():
                    shutil.copytree(coord_src, xdg_cfg / "agent-routes" / "coordination-v1", dirs_exist_ok=True)
                env = {
                    "PATH": str(bin_dir),
                    "PYTHONPATH": os.pathsep.join(
                        filter(None, [str(Path(config.__file__).resolve().parents[1]), os.environ.get("PYTHONPATH", "")])
                    ),
                    "HOME": str(self.home),
                    "XDG_CONFIG_HOME": str(xdg_cfg),
                    "XDG_STATE_HOME": str(xdg_state),
                }
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "agent_routes", "mcp", "--host", host],
                    env=env,
                )
                args = {
                    "project": self.project,
                    "route": "coordinator",
                    "phase": "investigate",
                    "node": {
                        "version": 1,
                        "workflow_id": "first",
                        "task_id": "stdio-check",
                        "owner": "self",
                        "reason": "coupled",
                        "outcome": f"Stdio check for {host}",
                        "acceptance": "Confirmed via stdio",
                    },
                    "tasks": [{"goal": "Verify stdio host"}],
                }

                async def exercise(cur_host, cur_params, cur_args, cur_env):
                    receipts = []
                    for _ in range(2):
                        async with (
                            stdio_client(cur_params) as streams,
                            ClientSession(*streams, read_timeout_seconds=10) as client,
                        ):
                            await client.initialize()
                            cap = await client.call_tool(
                                "routes_capabilities", {"project": self.project, "phase": "investigate"}
                            )
                            self.assertFalse(cap.is_error, cap)
                            self.assertEqual(json.loads(cap.content[0].text)["host"], cur_host)
                            if not receipts:
                                prev = await client.call_tool("routes_preview", cur_args)
                                self.assertFalse(prev.is_error, prev)
                                cur_args.update(
                                    preview_id=json.loads(prev.content[0].text)["preview_id"],
                                    request_id=f"stdio-{cur_host}",
                                )
                            started = await client.call_tool("routes_start", cur_args)
                            self.assertFalse(started.is_error, started)
                            receipts.append(json.loads(started.content[0].text))
                            deliv = await client.call_tool(
                                "routes_delivery", {"project": self.project, "workflow": "first"}
                            )
                            self.assertFalse(deliv.is_error, deliv)
                    self.assertEqual(receipts[0], receipts[1])
                    # Verify wrong host on stdio is denied
                    wrong_host = "codex" if cur_host != "codex" else "opencode"
                    wrong_params = StdioServerParameters(
                        command=sys.executable,
                        args=["-m", "agent_routes", "mcp", "--host", wrong_host],
                        env=cur_env,
                    )
                    async with (
                        stdio_client(wrong_params) as streams,
                        ClientSession(*streams, read_timeout_seconds=10) as client,
                    ):
                        await client.initialize()
                        denied = await client.call_tool(
                            "routes_capabilities", {"project": self.project, "phase": "investigate"}
                        )
                        self.assertTrue(denied.is_error)

                asyncio.run(exercise(host, params, args, env))
                coordinator.local(self.project, "revoke", {})

    def test_h2_multi_host_isolation_allow_all_pause_revoke_and_node_spoof(self):
        self._grant_only(["opencode", "agy"], ["one", "two"])
        policy = self._policy(
            "opencode",
            "manual",
            routes=["team"],
            groups={"shared": 2},
            targets={
                "one": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
                "two": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
            },
        )
        co.approve(self.project, policy)

        with self._without_codex(), patch.object(server, "host", "opencode"):
            args = {
                "project": self.project,
                "route": "team",
                "phase": "investigate",
                "members": ["one"],
                "tasks": [jobs.Task(goal="Inspect module")],
                "node": co.Node(
                    workflow_id="first",
                    task_id="research",
                    owner="route",
                    reason="specialist",
                    outcome="Inspect module behavior",
                    acceptance="Cite exact lines",
                ),
            }
            preview = server.routes_preview(**args)
            handle = server.routes_start(**args, preview_id=preview["preview_id"], request_id="op-1")

        # Second allowed host (agy) AND disallowed hosts (codex, zcode) must be completely locked out
        for other in ("agy", "codex", "zcode"):
            with self.subTest(other=other), patch.object(server, "host", other):
                with self.assertRaises(ValueError):
                    server.routes_capabilities(self.project, "investigate")
                with self.assertRaises(ValueError):
                    server.routes_workflow(self.project)
                with self.assertRaises(ValueError):
                    server.routes_delivery(self.project, "first")
                with self.assertRaises(ValueError):
                    server.routes_preview(**args)
                with self.assertRaises(server.ToolError):
                    server.routes_start(**args, preview_id=preview["preview_id"], request_id="op-1")
                with self.assertRaises(ValueError):
                    server.routes_status(handle["id"])
                self.assertEqual(server.routes_status()["runs"], [])
                with self.assertRaises(ValueError):
                    asyncio.run(server.routes_events(handle["id"]))
                with self.assertRaises(ValueError):
                    server.routes_result(handle["id"], 1)
                with self.assertRaises(ValueError):
                    server.routes_cancel(handle["id"])
                with self.assertRaises(ValueError):
                    server.routes_decide(self.project, handle["id"], 1, "route", "accepted")
                with self.assertRaises(ValueError):
                    server.routes_retry_preview(handle["id"], 1, jobs.Task(goal="Inspect module"))
                with self.assertRaises(ValueError):
                    server.routes_retry(handle["id"], 1, jobs.Task(goal="Inspect module"), "0" * 64)
                with self.assertRaises(ValueError):
                    server.routes_check_plan(
                        self.project,
                        process.Graph(version=1, id="p", nodes=[]),
                        {},
                        [],
                    )
                with self.assertRaises(ValueError):
                    server.routes_propose_recipe(
                        handle["id"],
                        1,
                        recipes.Recipe(scope="s", when="Change", steps="Run checks", verify="Check output"),
                    )
                with self.assertRaises(ValueError):
                    server.routes_propose_skill(
                        handle["id"],
                        1,
                        "skill-a",
                        "Skill description",
                        "# Skill body",
                    )
                if other in ("codex", "zcode"):
                    with self.assertRaises(server.ToolError):
                        server.routes_diagnose("one", self.project)

        # Allow all must NOT bypass coordination policy or grant an ungranted host
        self.settings.allow_all = True
        self.settings.allow_all_session = "a" * 32
        config.save(self.settings)
        with patch.object(server, "host", "zcode"), self.assertRaises(ValueError):
            server.routes_capabilities(self.project, "investigate")
        with self.assertRaisesRegex(ValueError, "grant"):
            co.approve(self.project, self._policy("zcode", "manual"))
        self.settings.allow_all = False
        self.settings.allow_all_session = None
        config.save(self.settings)

        # Pause & revoke block opencode
        coordinator.local(self.project, "pause", {})
        with patch.object(server, "host", "opencode"), self.assertRaisesRegex(ValueError, "paused"):
            server.routes_capabilities(self.project, "investigate")
        coordinator.local(self.project, "resume", {})
        with patch.object(server, "host", "opencode"):
            self.assertEqual(server.routes_capabilities(self.project, "investigate")["host"], "opencode")
        coordinator.local(self.project, "revoke", {})
        with patch.object(server, "host", "opencode"), self.assertRaises(ValueError):
            server.routes_capabilities(self.project, "investigate")

        # Node rejects host spoofing
        with self.assertRaises(ValidationError):
            co.Node.model_validate({**args["node"].model_dump(), "host": "opencode"})

    def test_h3_h4_host_switch_invalidates_preview_queue_verify_retry_and_keeps_release(self):
        self._grant_only(["codex", "opencode"], ["one", "two"])
        policy_codex = self._policy(
            "codex",
            "manual",
            routes=["team"],
            groups={"shared": 2},
            targets={
                "one": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
                "two": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
            },
        )
        co.approve(self.project, policy_codex)
        consent_1 = co.access(self.project, "codex")[2]
        # Reapproving unchanged policy preserves consent
        co.approve(self.project, policy_codex)
        self.assertEqual(co.access(self.project, "codex")[2], consent_1)

        # 1. Switch host between preview and start
        with patch.object(server, "host", "codex"):
            args = self._self_args()
            prev_codex = server.routes_preview(**args)
        policy_opencode = policy_codex.model_copy(update={"host": "opencode"})
        co.approve(self.project, policy_opencode)
        consent_2 = co.access(self.project, "opencode")[2]
        self.assertNotEqual(consent_1, consent_2)
        with patch.object(server, "host", "codex"), self.assertRaises(server.ToolError):
            server.routes_start(**args, preview_id=prev_codex["preview_id"], request_id="r1")
        with patch.object(server, "host", "opencode"), self.assertRaises(server.ToolError):
            server.routes_start(**args, preview_id=prev_codex["preview_id"], request_id="r1")

        # 2. Switch host while a worker is queued -> worker fails stale, never launches
        with self._without_codex(), patch.object(server, "host", "opencode"):
            route_args = {
                "project": self.project,
                "route": "team",
                "phase": "investigate",
                "members": ["one"],
                "tasks": [jobs.Task(goal="Check queue")],
                "node": co.Node(
                    workflow_id="first",
                    task_id="queued-task",
                    owner="route",
                    reason="specialist",
                    outcome="Queued task check",
                    acceptance="Done",
                ),
            }
            q_prev = server.routes_preview(**route_args)
            q_handle = server.routes_start(**route_args, preview_id=q_prev["preview_id"], request_id="q1")
        # Switch host back to codex before supervisor runs
        co.approve(self.project, policy_codex)
        with self._without_codex():
            asyncio.run(jobs.work(q_handle["id"]))
        self.assertEqual(history.status(q_handle["id"])["workers"][0]["state"], "failed")
        self.assertTrue(history.status(q_handle["id"])["workers"][0].get("stale"))
        # Cannot approve retry on attempt from previous host/consent
        with self.assertRaisesRegex(ValueError, "previous host or consent"):
            ownership.resolve(self.project, q_handle["id"], 1, "retry")
        # Replay of already-registered request_id fails after host switch AND after switching back
        with patch.object(server, "host", "codex"), self.assertRaisesRegex(server.ToolError, "expired consent"):
            server.routes_start(**route_args, preview_id=q_prev["preview_id"], request_id="q1")
        # Host round-trip opencode -> codex -> opencode (new consent C3) must NOT deadlock preview!
        policy_opencode_c3 = policy_opencode.model_copy(update={"calls": 6})
        co.approve(self.project, policy_opencode_c3)
        with self._without_codex(), patch.object(server, "host", "opencode"):
            with self.assertRaisesRegex(server.ToolError, "expired consent"):
                server.routes_start(**route_args, preview_id=q_prev["preview_id"], request_id="q1")
            fresh_prev = server.routes_preview(**route_args)
            self.assertTrue(fresh_prev["allowed"])

        # 2b. Policy edit while queued (same host, consent C3 -> C4) -> stale, then fresh preview without deadlock
        with self._without_codex(), patch.object(server, "host", "opencode"):
            q2_handle = server.routes_start(**route_args, preview_id=fresh_prev["preview_id"], request_id="q2")
        co.approve(self.project, policy_opencode_c3.model_copy(update={"calls": 7}))
        with self._without_codex():
            asyncio.run(jobs.work(q2_handle["id"]))
        self.assertTrue(history.status(q2_handle["id"])["workers"][0].get("stale"))
        with self._without_codex(), patch.object(server, "host", "opencode"):
            after_edit = server.routes_preview(**route_args)
            self.assertTrue(after_edit["allowed"])
        co.approve(self.project, policy_codex)

        # 2c. Pre-upgrade 2ab5ea2-format Codex preview_id & request_id digests remain compatible
        with patch.object(server, "host", "codex"):
            legacy_args = self._self_args(task_id="legacy-digest", outcome="Legacy digest check")
            p_leg = server.routes_preview(**legacy_args)
            _, _, codex_consent_now = co.access(self.project, "codex")
            expected_req = [
                legacy_args["node"].model_dump(),
                legacy_args["route"],
                legacy_args["phase"],
                legacy_args["tasks"][0].model_dump(),
                "HEAD",
                None,
            ]
            expected_proof = co.bind(
                ".".join(
                    permissions.digest(x)[:32]
                    for x in ([expected_req, [], [], codex_consent_now, None], p_leg["inputs"])
                ),
                1,
                {},
            )
            self.assertEqual(p_leg["preview_id"], expected_proof)
            h_leg = server.routes_start(**legacy_args, preview_id=p_leg["preview_id"], request_id="leg-1")
            journal_now = ownership.load(self.project)
            expected_submit = permissions.digest(
                [
                    legacy_args["node"].model_dump(),
                    legacy_args["route"],
                    legacy_args["phase"],
                    [t.model_dump() for t in legacy_args["tasks"]],
                    "HEAD",
                    False,
                    None,
                    p_leg["preview_id"],
                ]
            )
            self.assertEqual(journal_now["receipts"]["leg-1"]["request"], expected_submit)
            server.routes_decide(self.project, h_leg["id"], 1, "self", "ready")
            server.routes_decide(self.project, h_leg["id"], 1, "self", "accepted")
        # Consent change on same host & same workflow does not lock out (workflow, task) with inaccessible Reuse
        # AND preserves cumulative calls_used within the same host (while host switch resets it to 0)
        co.approve(self.project, policy_codex.model_copy(update={"calls": 5}))
        with patch.object(server, "host", "codex"):
            renewed_prev = server.routes_preview(**legacy_args)
            self.assertTrue(renewed_prev["allowed"])
        co.approve(self.project, policy_codex)

        # 3. Active reservation + overlapping writes from old host still block new host with actionable message,
        # without incrementing conflicts on the old host's attempt, and surface host in show/inspect/studio
        with patch.object(server, "host", "codex"):
            impl_args = {
                "project": self.project,
                "route": "coordinator",
                "phase": "implement",
                "tasks": [jobs.Task(goal="Edit tracked", paths=["tracked"])],
                "node": co.Node(
                    workflow_id="first",
                    task_id="edit-tracked",
                    owner="self",
                    reason="coupled",
                    outcome="Update tracked file",
                    acceptance="Applied",
                    writes=["tracked"],
                ),
            }
            p_impl = server.routes_preview(**impl_args)
            h_impl = server.routes_start(**impl_args, preview_id=p_impl["preview_id"], request_id="impl-1")
        inspected_switch = coordinator.local(self.project, "inspect", policy_opencode.model_dump())
        self.assertEqual(inspected_switch["host_change"]["from"], "codex")
        self.assertEqual(inspected_switch["host_change"]["to"], "opencode")
        self.assertEqual(inspected_switch["host_change"]["active_reservations"][0]["host"], "codex")
        approved_op = co.approve(self.project, policy_opencode)
        self.assertEqual(approved_op["host"], "opencode")
        self.assertEqual(coordinator.local(self.project, "show", {})["reservations"][0]["host"], "codex")
        ov_runs = studio.editor(self.project, "overview", {})["runs"]
        self.assertTrue(any(r.get("handle") == h_impl["id"] and r.get("host") == "codex" for r in ov_runs))
        with patch.object(server, "host", "opencode"), self.assertRaisesRegex(ValueError, "previous host"):
            server.routes_preview(**impl_args)
        # Active previous-host reservation with same (workflow, task) and different outcome also blocks clearly
        diff_outcome = {
            **impl_args,
            "node": impl_args["node"].model_copy(
                update={"outcome": "Completely separate change", "writes": ["other"]}
            ),
            "tasks": [jobs.Task(goal="Edit other", paths=["other"])],
        }
        with patch.object(server, "host", "opencode"), self.assertRaisesRegex(ValueError, "previous host"):
            server.routes_preview(**diff_outcome)
        self.assertEqual(ownership.lookup(ownership.load(self.project), h_impl["id"], 1).get("conflicts", 0), 0)
        # Local release works even after host switch!
        ownership.resolve(self.project, h_impl["id"], 1, "release")
        with patch.object(server, "host", "opencode"):
            p_new = server.routes_preview(**impl_args)
            self.assertTrue(p_new["allowed"])
            # Includes opencode's own 2 earlier queued attempts on "first", never codex's attempts
            self.assertEqual(p_new["calls_used"], 2)

        # 4. Switch host during evidence.execute() (coordinate verify) -> access_changed
        spec = evidence.Verification(workflow="first", check="unit", environment="local")
        orig_run = evidence.subprocess.run

        def switch_during_verify(*a, **kw):
            co.approve(self.project, policy_codex)
            return orig_run(*a, **kw)

        with (
            patch.object(evidence.subprocess, "run", side_effect=switch_during_verify),
            self.assertRaisesRegex(ValueError, "Access changed"),
        ):
            evidence.execute(self.project, spec, [sys.executable, "-c", "pass"])

        # 5. Legacy host-less journal entry binds to Codex only under confirmed Codex consent
        codex_consent = co.access(self.project, "codex")[2]
        journal = ownership.load(self.project)
        journal["attempts"].append(
            {
                "handle": "0123456789abcdef",
                "generation": 1,
                "workflow": "first",
                "task": "legacy-task",
                "logical": "a" * 64,
                "words": [],
                "writes": [],
                "inputs": workspace.inputs(Path(self.project)),
                "owner": "self",
                "reason": "coupled",
                "reviews": None,
                "requires": [],
                "route": "coordinator",
                "phase": "investigate",
                "created": 1.0,
                "updated": 1.0,
                "state": "ready",
                "events": [["ready", 1.0]],
                "workers": [],
                "follow_up": [],
                "consent": codex_consent,
            }
        )
        ownership.save(self.project, journal)
        with patch.object(server, "host", "codex"):
            self.assertEqual(
                server.routes_decide(self.project, "0123456789abcdef", 1, "self", "accepted")["state"],
                "accepted",
            )
        self.assertTrue(co.matches_host({"task": "legacy"}, "codex"))
        self.assertFalse(co.matches_host({"task": "legacy"}, "opencode"))

    def test_h4_h6_opencode_full_lifecycle_delivery_replacement_review_tamper_and_quota(self):
        self._grant_only(["opencode"], ["one", "two"])
        policy = self._policy(
            "opencode",
            "manual",
            routes=["team"],
            calls=10,
            groups={"shared": 2},
            targets={
                "one": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
                "two": co.Binding(group="shared", phases=["investigate", "implement", "review"]),
            },
        )
        with self._without_codex():
            # Local inspect, approve, show, catalog, check work without Codex access
            inspected = coordinator.local(self.project, "inspect", policy.model_dump())
            self.assertEqual(inspected["policy"]["host"], "opencode")
            co.approve(self.project, policy)
            shown = coordinator.local(self.project, "show", {})
            self.assertEqual(shown["status"], "manual")
            self.assertEqual(shown["host"], "opencode")
            cat = coordinator.local(self.project, "catalog", {})
            self.assertTrue(all(not r["issue"] for r in cat["integrations"]))
            plan_graph = {
                "version": 1,
                "id": "opencode-plan",
                "nodes": [
                    {
                        "id": "step-1",
                        "outcome": "Inspect tracked",
                        "acceptance": "Confirmed",
                        "phase": "investigate",
                        "owners": ["self"],
                    }
                ],
            }
            checked = coordinator.local(self.project, "check", {"graph": plan_graph})
            self.assertTrue(checked["bound_to_policy"])
            self.assertEqual(checked["nodes"][0]["task"], "step-1")
            studio_checked = studio.editor(self.project, "check", {"graph": plan_graph})
            self.assertTrue(studio_checked["bound_to_policy"])
            self.assertEqual(studio_checked["nodes"][0]["task"], "step-1")

            # Run implementation via fake ACP worker
            @asynccontextmanager
            async def fake_sandbox(job, target, level, editable, emit, *, credentials=None):
                if editable:
                    (job / "workspace" / "tracked").write_text("after\n")
                yield object()

            class FakeAgent:
                effort_sent = True

                def __init__(self, p, emit):
                    self.emit = emit

                async def connect(self, target, level, editable):
                    self.emit("ready", model=target.model, effort=level)

                async def prompt(self, text, *, review=False):
                    return "[]" if review else "Implemented"

                async def close(self):
                    pass

            with (
                patch.object(jobs.sandbox, "launch", fake_sandbox),
                patch.object(jobs, "Agent", FakeAgent),
                patch.object(server, "host", "opencode"),
            ):
                impl_args = {
                    "project": self.project,
                    "route": "team",
                    "phase": "implement",
                    "members": ["one"],
                    "tasks": [jobs.Task(goal="Change tracked", paths=["tracked"])],
                    "node": co.Node(
                        workflow_id="first",
                        task_id="impl",
                        owner="route",
                        reason="specialist",
                        outcome="Update tracked content",
                        acceptance="Tracked becomes after",
                        writes=["tracked"],
                    ),
                }
                p_impl = server.routes_preview(**impl_args)
                h_impl = server.routes_start(**impl_args, preview_id=p_impl["preview_id"], request_id="i1")
                asyncio.run(jobs.work(h_impl["id"]))
                res = server.routes_result(h_impl["id"], 1)
                self.file.write_text("after\n")
                self.assertEqual(res["files"], ["tracked"])

                # H4: Tampering identity.json host or run.json managed=None on implement blocks acceptance
                impl_id_path = history.directory(h_impl["id"], 1) / "identity.json"
                orig_impl_id = impl_id_path.read_bytes()
                tampered_impl = json.loads(orig_impl_id)
                tampered_impl["host"] = "codex"
                impl_id_path.write_text(json.dumps(tampered_impl))
                with self.assertRaisesRegex(ValueError, "Wrong owner"):
                    server.routes_decide(self.project, h_impl["id"], 1, "route", "accepted")
                impl_id_path.write_bytes(orig_impl_id)

                run_json_path = history.directory(h_impl["id"]) / "run.json"
                orig_run_json = run_json_path.read_bytes()
                bad_run = json.loads(orig_run_json)
                bad_run["managed"] = None
                run_json_path.write_text(json.dumps(bad_run))
                with self.assertRaises(server.ManagedRefusal):
                    server.routes_decide(self.project, h_impl["id"], 1, "route", "accepted")
                run_json_path.write_bytes(orig_run_json)

                server.routes_decide(self.project, h_impl["id"], 1, "route", "accepted")

                # Mandatory full-team review
                rev_args = {
                    "project": self.project,
                    "route": "team",
                    "phase": "review",
                    "base": p_impl["inputs"]["base"],
                    "tasks": [jobs.Task(goal="Review tracked change")],
                    "node": co.Node(
                        workflow_id="first",
                        task_id="rev",
                        owner="route",
                        reason="required",
                        outcome="Review tracked change",
                        acceptance="No blockers",
                        requires=["impl"],
                        reviews="impl",
                    ),
                }
                p_rev = server.routes_preview(**rev_args)
                h_rev = server.routes_start(**rev_args, preview_id=p_rev["preview_id"], request_id="r1")
                asyncio.run(jobs.work(h_rev["id"]))

                # H4: Tampering with host in saved review identity.json MUST block acceptance!
                id_path = history.directory(h_rev["id"], 1) / "identity.json"
                original_id = id_path.read_bytes()
                tampered = json.loads(original_id)
                tampered["host"] = "codex"
                id_path.write_text(json.dumps(tampered))
                with self.assertRaisesRegex(ValueError, "worker_identity"):
                    server.routes_decide(self.project, h_rev["id"], 1, "route", "accepted")
                # Restore intact identity and accept
                id_path.write_bytes(original_id)
                server.routes_decide(self.project, h_rev["id"], 1, "route", "accepted")

                # Local Delivery define + verify + decision (no Codex!)
                delivery.local(
                    self.project,
                    "define",
                    {
                        "workflow": "first",
                        "requirements": {
                            "intent": "Update tracked",
                            "criteria": [
                                {
                                    "id": "c1",
                                    "text": "Tracked passes check",
                                    "tasks": ["impl"],
                                    "reviews": ["rev"],
                                    "checks": [{"name": "unit"}],
                                }
                            ],
                        },
                    },
                )
                evidence.execute(
                    self.project,
                    evidence.Verification(workflow="first", check="unit", environment="local"),
                    [sys.executable, "-c", "pass"],
                )
                d = delivery.local(self.project, "delivery", {"workflow": "first"})
                self.assertEqual(d["criteria"][0]["reason"], "host_decision")
                accepted_d = delivery.local(
                    self.project,
                    "decision",
                    {"workflow": "first", "action": "accept", "proof": d["proof"]},
                )
                self.assertEqual(accepted_d["status"], "confirmed")
                hist = coordinator.local(self.project, "history", {"workflow": "first"})
                self.assertEqual(len(hist["decisions"]), 1)

                # Positive managed retry on opencode (also works while coordination is paused!)
                retry_args = self._self_args(task_id="retry-me", outcome="Verify retry on opencode")
                p_r1 = server.routes_preview(**retry_args)
                h_r1 = server.routes_start(**retry_args, preview_id=p_r1["preview_id"], request_id="rt1")
                server.routes_decide(self.project, h_r1["id"], 1, "self", "ready")
                server.routes_decide(self.project, h_r1["id"], 1, "self", "rejected")
                coordinator.local(self.project, "pause", {})
                ownership.resolve(self.project, h_r1["id"], 1, "retry")
                coordinator.local(self.project, "resume", {})
                p_r2 = server.routes_preview(**retry_args)
                h_r2 = server.routes_start(**retry_args, preview_id=p_r2["preview_id"], request_id="rt2")
                self.assertEqual(h_r2["generation"], 2)
                server.routes_decide(self.project, h_r2["id"], 2, "self", "ready")
                server.routes_decide(self.project, h_r2["id"], 2, "self", "accepted")

                # Analytics tags coordinating host and isolates previous-host attempts
                j_analytics = ownership.load(self.project)
                r2_row = ownership.lookup(j_analytics, h_r2["id"], 2)
                j_analytics["attempts"].insert(
                    0,
                    {
                        **r2_row,
                        "handle": "1111111111111111",
                        "host": "codex",
                        "consent": "old-consent",
                        "generation": 1,
                        "state": "rejected",
                        "created": 1.0,
                    },
                )
                ownership.save(self.project, j_analytics)
                results_by_handle = {r["handle"]: r for r in analytics.coordinated_results()}
                self.assertEqual(results_by_handle[h_r2["id"]]["host"], "opencode")
                self.assertEqual(results_by_handle[h_r2["id"]]["retries"], 1)

                # Diagnostics reports coordination_host when Coordination v1 policy exists
                self.settings.targets["agy-diag"] = config.Target(name="Agy", kind="agy", model="gemini-test")
                config.save(self.settings)
                diag = diagnostics.test_connection("agy-diag", self.project, settings=self.settings, host="agy")
                diag_rows = {row["id"]: row for row in diag["checks"]}
                self.assertIn("coordination_host", diag_rows)
                self.assertEqual(diag_rows["coordination_host"]["status"], "ok")
                self.assertIn("OpenCode 2", diag_rows["coordination_host"]["detail"])

                # Local edit -> preview-replacement -> accept-replacement -> renew-review -> second review
                # Also verify replacement still succeeds when another workflow shares the same logical key at gen=2
                j_other = ownership.load(self.project)
                impl_row = ownership.lookup(j_other, h_impl["id"], 1)
                j_other["attempts"].append({**impl_row, "handle": "fedcba9876543210", "workflow": "other-wf", "generation": 2, "state": "rejected"})
                ownership.save(self.project, j_other)
                self.file.write_text("revised\n")
                plan = replacement.local(
                    self.project,
                    {"workflow": "first", "task": "impl", "handle": h_impl["id"], "generation": 1},
                    accept=False,
                )
                rep = replacement.local(
                    self.project,
                    {
                        "workflow": "first",
                        "task": "impl",
                        "handle": h_impl["id"],
                        "generation": 1,
                        "proof": plan["proof"],
                    },
                    accept=True,
                )
                self.assertEqual(rep["generation"], 2)
                coordinator.local(
                    self.project,
                    "renew-review",
                    {"workflow": "first", "handle": h_rev["id"], "generation": 1},
                )
                p_rev2 = server.routes_preview(**rev_args)
                h_rev2 = server.routes_start(**rev_args, preview_id=p_rev2["preview_id"], request_id="r2")
                asyncio.run(jobs.work(h_rev2["id"]))
                server.routes_decide(self.project, h_rev2["id"], 2, "route", "accepted")
                evidence.execute(
                    self.project,
                    evidence.Verification(workflow="first", check="unit", environment="local"),
                    [sys.executable, "-c", "pass"],
                )
                d2 = delivery.local(self.project, "delivery", {"workflow": "first"})
                self.assertEqual(d2["criteria"][0]["reason"], "host_decision")
                confirmed2 = delivery.local(
                    self.project,
                    "decision",
                    {"workflow": "first", "action": "accept", "proof": d2["proof"]},
                )
                self.assertEqual(confirmed2["status"], "confirmed")

                # Cumulative calls_used is preserved across same-host consent renewal
                co.approve(self.project, policy.model_copy(update={"calls": 11}))
                check_budget = server.routes_preview(
                    **self._self_args(task_id="budget-check", outcome="Check cumulative budget")
                )
                self.assertGreaterEqual(check_budget["calls_used"], 5)

        # H6: quota.refresh separates coordinating host (opencode) from worker account (codex)
        auth = self.home / "auth.json"
        config.write_json(auth, {"tokens": {"access_token": "tok", "account_id": "acct-1"}})
        self.settings.targets["cx"] = config.Target(name="CX", kind="codex", model="gpt-test")
        self.settings.routes["cx-route"] = config.Route(name="CX", members=["cx"], review_policy="manual")
        config.save(self.settings)
        with patch.object(discovery, "codex_home", return_value=self.home):
            self._grant_only(["opencode"], ["cx"])
            co.approve(
                self.project,
                self._policy(
                    "opencode",
                    "manual",
                    routes=["cx-route"],
                    groups={"chatgpt": 1},
                    targets={"cx": co.Binding(group="chatgpt", phases=["investigate"])},
                ),
            )
            fake_limits = {
                "accountId": "acct-1",
                "rateLimits": {"primary": {"usedPercent": 10, "windowDurationMins": 60, "resetsAt": 2000000000}},
            }
            with patch.object(models, "_codex", return_value=fake_limits):
                summary = quota.refresh(self.project, "cx")
            self.assertEqual(len(summary["accounts"]), 1)
            self.assertEqual(summary["accounts"][0]["integrations"], ["cx"])

    def test_h7_h8_agy_positive_native_refusal_instructions_hooks_and_legacy_graph(self):
        # H7/H8 positive agy with agy grant
        self._grant_only(["agy"])
        co.approve(self.project, self._policy("agy", "manual"))
        with self._without_codex(), patch.object(server, "host", "agy"):
            cap = server.routes_capabilities(self.project, "investigate")
            self.assertEqual(cap["host"], "agy")
            self.assertFalse(cap["host_capabilities"]["native"])
            self.assertFalse(cap["host_capabilities"]["auto_instructions"])
            prev = server.routes_preview(**self._self_args())
            self.assertTrue(prev["allowed"])

        # H8: hybrid native rejected for non-Codex hosts, and native owner refused without fallback
        for host in ("agy", "opencode", "zcode"):
            with self.assertRaisesRegex(ValueError, "Codex"):
                self._policy(host, "manual", native="hybrid")
        with self._without_codex(), patch.object(server, "host", "agy"):
            native_args = self._self_args()
            native_args["node"] = native_args["node"].model_copy(update={"owner": "native"})
            with self.assertRaisesRegex(ValueError, "Only self and route"):
                server.routes_preview(**native_args)
            self.launch.assert_not_called()

        # H8: attach/detach refused for non-Codex and NEVER touches $CODEX_HOME/AGENTS.md or foreign configs
        codex_cfg = self.home / ".codex" / "config.toml"
        codex_cfg.parent.mkdir(parents=True, exist_ok=True)
        codex_cfg.write_text("# user codex config\n")
        opencode_cfg = self.home / ".config" / "opencode" / "opencode.json"
        opencode_cfg.parent.mkdir(parents=True, exist_ok=True)
        opencode_cfg.write_text('{"mcp": {}}\n')
        codex_agents = self.home / ".codex" / "AGENTS.md"
        for host in ("agy", "opencode", "zcode"):
            info = coordinator.instructions("instructions", host=host)
            self.assertFalse(info["supports_attach"])
            self.assertEqual(info["fragment"], "")
            with self.assertRaisesRegex(ValueError, "Codex"):
                coordinator.instructions("attach", host=host)
            with self.assertRaisesRegex(ValueError, "Codex"):
                coordinator.instructions("detach", host=host)
            self.assertFalse(codex_agents.exists())
        # coordinator.local attach/detach without --host on non-Codex project (or with host="") refuses!
        with self.assertRaisesRegex(ValueError, "Codex"):
            coordinator.local(self.project, "attach", {})
        with self.assertRaisesRegex(ValueError, "Codex"):
            coordinator.local(self.project, "detach", {})
        with self.assertRaisesRegex(ValueError, "supported MCP host"):
            coordinator.local(self.project, "attach", {"host": ""})
        self.assertFalse(codex_agents.exists())
        # Shared skill install writes only to ~/.agents/skills/, never ~/.codex/AGENTS.md or foreign configs
        coordinator.instructions("install", host="opencode")
        self.assertTrue((self.home / ".agents/skills/route-coordinator-v1/SKILL.md").is_file())
        self.assertFalse(codex_agents.exists())
        self.assertEqual(codex_cfg.read_text(), "# user codex config\n")
        self.assertEqual(opencode_cfg.read_text(), '{"mcp": {}}\n')

        # H7: upgrading unmodified previous Codex-worded SKILL.md and FRAGMENT works, user edits preserved
        skill_path = self.home / ".agents/skills/route-coordinator-v1/SKILL.md"
        skill_path.write_text(coordinator._LEGACY_SKILL_CODEX)
        coordinator.instructions("install", host="codex")
        self.assertEqual(skill_path.read_text(), coordinator.SKILL)
        skill_path.write_text("user customized skill")
        with self.assertRaisesRegex(ValueError, "edited"):
            coordinator.instructions("install", host="codex")
        self.assertEqual(skill_path.read_text(), "user customized skill")

        codex_agents.parent.mkdir(parents=True, exist_ok=True)
        old_frag = coordinator.FRAGMENT.replace("for Coordination v1.", "for Codex v1.")
        codex_agents.write_text("existing\n" + old_frag)
        coordinator.instructions("attach", host="codex")
        self.assertIn("for Coordination v1.", codex_agents.read_text())
        self.assertNotIn("for Codex v1.", codex_agents.read_text())
        coordinator.instructions("detach", host="codex")
        self.assertEqual(codex_agents.read_text(), "existing\n")

        # H8: observation hooks refused on non-Codex project AND when --host is non-Codex even without policy
        with self.assertRaisesRegex(ValueError, "Codex"):
            coordinator.observer(self.project, "session-1")
        coordinator.local(self.project, "revoke", {})
        with self.assertRaisesRegex(ValueError, "Codex"):
            coordinator.observer(self.project, "session-1", host="opencode")
        with self.assertRaisesRegex(ValueError, "Codex"):
            coordinator.run(
                argparse.Namespace(
                    operation="hooks",
                    project=self.project,
                    host="opencode",
                    session="session-1",
                    json="{}",
                    workflow=None,
                )
            )
        # H1/H2/H7: corrupt policy file (missing host) fails closed in _access, shows clean status,
        # and recovers directly via review-policy + confirm-policy without requiring revoke first
        co.path(self.project).parent.mkdir(parents=True, exist_ok=True)
        co.path(self.project).write_text(json.dumps({"policy": {"version": 1, "mode": "manual"}}))
        with patch.object(server, "host", "agy"), self.assertRaises(server.ManagedRefusal):
            server.routes_capabilities(self.project, "investigate")
        ov = studio.editor(self.project, "overview", {})
        self.assertIsNone(ov["host"])
        self.assertEqual(ov["policy"]["host"], "agy")
        self.assertEqual(ov["status"], "Saved coordination policy is invalid. Review and approve locally.")
        recovered_draft = self._policy("agy", "manual").model_dump()
        rec_inspect = studio.editor(self.project, "review-policy", {"policy": recovered_draft})
        self.assertIsNone(rec_inspect["current"])
        self.assertEqual(rec_inspect["proposed"]["host"], "agy")
        studio.editor(
            self.project,
            "confirm-policy",
            {"policy": rec_inspect["proposed"], "stamp": rec_inspect["stamp"]},
        )
        self.assertEqual(co.local_host(self.project), "agy")
        coordinator.local(self.project, "revoke", {})

        # H7/H8: multi-host non-Codex project without policy refuses unqualified attach (no silent codex fallback),
        # while explicit --host codex detach works from any project directory
        self._grant_only(["agy", "opencode"])
        with self.assertRaisesRegex(ValueError, "--host"):
            coordinator.local(self.project, "attach", {})
        self.assertEqual(coordinator.local(self.project, "detach", {"host": "codex"})["host"], "codex")

        # H7: Russian localization keys match coordination error strings for all hosts (Nix-safe path)
        iface = json.loads((Path(config.__file__).resolve().parent / "ui/interface.json").read_text(encoding="utf-8"))
        for key in (
            "Choose a registered canonical root and grant Codex access.",
            "Choose a registered canonical root and grant Antigravity access.",
            "Choose a registered canonical root and grant OpenCode 2 access.",
            "Choose a registered canonical root and grant ZCode access.",
            "Managed coordination is off for this host and project.",
            "Choose a coordinating host with --host.",
        ):
            self.assertIn(key, iface["ru"])
        self.assertNotIn("Codex coordination is off for this host and project.", iface["ru"])
        self.assertIn(
            "Без субагентов",
            iface["ru"]["Hybrid native subagents are currently supported only for Codex. Use Managed only."],
        )

        # H7: existing saved user graph with old Codex text is preserved untouched
        legacy_graph = process.Graph(
            version=1,
            id="legacy-android",
            nodes=[
                process.Step(
                    id="contract",
                    outcome="Codex defines the public KMP contract",
                    acceptance="Report evidence.",
                    phase="investigate",
                    owners=["self"],
                )
            ],
        )
        process.save(self.project, legacy_graph, {})
        listed = workflows.editor("library-list", {})
        self.assertEqual([i["id"] for i in listed["items"]], ["legacy-android"])
        loaded = workflows.editor("library-load", {"id": "legacy-android"})
        self.assertEqual(
            loaded["graph"]["nodes"][0]["outcome"],
            "Codex defines the public KMP contract",
        )


if __name__ == "__main__":
    unittest.main()
