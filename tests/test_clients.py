"""Exercise host visibility and worker boundaries without contacting any provider."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import yaml

from agent_routes import (
    clients,
    config,
    history,
    jobs,
    jsonc,
    linux_sandbox,
    permissions,
    sandbox,
    server,
    workspace,
)


class StreamTest(unittest.IsolatedAsyncioTestCase):
    async def test_status_accepts_one_identity_and_never_echoes_the_response(self):
        def process(output, status=0):
            proc = Mock(wait=AsyncMock(return_value=status), communicate=AsyncMock(), returncode=status)
            proc.stdout = asyncio.StreamReader(limit=2048)
            proc.stdout.feed_data(output)
            proc.stdout.feed_eof()
            return proc

        line = b"Signed in as Example+worker@example.invalid (Google AI Pro).\n"
        expected = permissions.digest(["agy-login-v1", "example+worker@example.invalid"])
        self.assertEqual(await sandbox.login_fingerprint(process(line)), expected)
        for output, status in ((line, 1), (line * 2, 0), (b"unknown", 0), (b"x" * 2049, 0), (b"", 0)):
            with self.assertRaises(permissions.PlanError) as caught:
                await sandbox.login_fingerprint(process(output, status))
            self.assertNotIn("example.invalid", str(caught.exception))
        with (
            patch.object(linux_sandbox, "binary", return_value="/tools/bwrap"),
            patch.object(asyncio, "create_subprocess_exec", return_value=process(line)) as start,
        ):
            pin = await linux_sandbox._signed_in_account(["--share-net"], "/tools/agy")
            self.assertEqual(pin, expected)
            args = start.call_args.args
            self.assertEqual(args[-3:], ("/tools/agy", "login", "--status"))
            self.assertIn("--clearenv", args)
            self.assertNotIn(workspace.PROJECT_ROOT, args)
            self.assertNotIn("acp", args)

    async def test_changed_linux_account_blocks_before_client_start(self):
        target = config.Target(kind="agy", name="Example", model="model-a")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(linux_sandbox, "binary", return_value="/tools/mock"),
            patch.object(linux_sandbox, "antigravity", return_value=([], ["/tools/agy", "acp"])),
            patch.object(linux_sandbox, "_signed_in_account", return_value="b" * 64),
            patch.object(asyncio, "create_subprocess_exec") as start,
            self.assertRaisesRegex(permissions.PlanError, "account changed"),
        ):
            async with linux_sandbox.launch(Path(tmp), target, "high", False, Mock(managed=True), credentials="a" * 64):
                self.fail("unexpected launch")
        start.assert_not_called()

    async def test_invalid_streams_are_sanitized(self):
        for early_exit in (True, False):
            proc = Mock()
            proc.stdin.drain = AsyncMock(side_effect=BrokenPipeError if early_exit else None)
            proc.stdout = asyncio.StreamReader(limit=16)
            proc.stdout.feed_data(b"private data that must not be echoed\n")
            proc.stdout.feed_eof()
            with self.assertRaises(jobs.ProtocolError) as caught:
                await clients.run(proc, "opencode", "task", Mock())
            self.assertNotIn("private", str(caught.exception))


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(config, HOME=self.home, CONFIG=self.home / "routes.json"))
        self.enterContext(patch.multiple(history, STATE=self.home, RUNS=self.home / "runs"))
        self.enterContext(patch.dict(os.environ, {"PATH": os.environ["PATH"]}, clear=True))
        self.enterContext(patch.object(jobs, "launch_cli"))
        self.enterContext(patch.object(jobs.sandbox, "backend"))
        self.settings = config.defaults()
        self.settings.tray = False
        self.project = str(self.home / "public")
        self.other = str(self.home / "private")
        self.settings.projects = {self.project: True, self.other: False}
        self.task = jobs.Task(goal="Read files")

    def test_host_scope(self):
        config.save(self.settings)
        private = jobs.start("work-glm", self.other, "investigate", [self.task])["id"]
        legacy = jobs.start("work-glm", self.project, "investigate", [self.task])["id"]
        with patch.object(server, "host", "agy"):
            self.assertEqual(server.routes_list()["projects"], {self.project: True})
            with self.assertRaises(server.ToolError):
                server.routes_start("work-glm", self.other, "investigate", [self.task])
            run = server.routes_start("work-glm", self.project, "investigate", [self.task])
            self.assertEqual(server.routes_status(run["id"])["host"], "agy")
            self.assertEqual(server.routes_status()["runs"], [run])
            for key in (private, legacy):
                with self.assertRaises(ValueError):
                    server.routes_cancel(key)
                with self.assertRaises(ValueError):
                    server.routes_status(key)
                with self.assertRaises(ValueError):
                    server.routes_result(key, 1)
            self.settings.projects[self.project] = False
            config.save(self.settings)
            with self.assertRaises(ValueError):
                server.routes_status(run["id"])
        self.assertEqual(len(server.routes_status()["runs"]), 3)

    def test_host_install_does_not_authorize_other_clients(self):
        for host in ("opencode", "zcode"):
            with patch.object(server, "host", host):
                config.save(self.settings)
                self.assertEqual(server.routes_list()["projects"], {})
                self.settings.access[self.other] = ["host-" + host]
                config.save(self.settings)
                self.assertEqual(server.routes_list()["projects"], {self.other: False})
                with self.assertRaisesRegex(server.ToolError, "disabled"):
                    server.routes_start("work-neon", self.other, "investigate", [self.task])

    def test_new_workers_require_a_grant_even_with_google(self):
        for kind, model in (("opencode", "company/demo"), ("zai", "zai/demo"), ("codex", "demo")):
            level = "high" if kind == "codex" else "default"
            self.settings.targets[kind] = config.Target(
                name=kind, kind=kind, model=model, effort=level, deep=level
            )
            self.settings.routes[kind] = config.Route(name="Example", members=["glm", kind])
            with self.assertRaisesRegex(ValueError, "disabled"):
                jobs.plan(self.settings, self.project, kind, "review", [self.task])
            self.settings.access[self.project] = [kind]
            plan = jobs.plan(self.settings, self.project, kind, "review", [self.task])
            self.assertEqual(plan[1]["target"]["model"], model)
            self.assertEqual(plan[1]["level"], level)

    def test_consistent_user_paths_and_nested_models(self):
        os.environ.update(CODEX_HOME="", XDG_CONFIG_HOME="local", OPENCODE_CONFIG="/tmp/x/../y")
        self.assertEqual(clients.codex_home(), self.home / ".codex")
        path = self.home / ".config/opencode/opencode.jsonc"
        self.assertEqual(clients.opencode_path(), path)
        config.write_json(path, {"model": "demo/org/model"})
        self.assertEqual(clients.suggestion("opencode"), "demo/org/model")
        for model in ("missingprefix", "zai/model", "demo//model"):
            config.write_json(path, {"model": model})
            self.assertEqual(clients.suggestion("opencode"), "")

    def test_reject_invalid_provider_shapes(self):
        target = config.Target(name="test", kind="opencode", model="demo/exact")
        for entry in (
            None,
            {"models": ["exact"]},
            {"models": {"exact": None}},
            {"models": {"exact": {}}, "settings": {"apiKey": 123}},
        ):
            if entry:
                entry["package"] = clients.COMPATIBLE
            config.write_json(clients.opencode_path(), {"providers": {"demo": entry}})
            with self.assertRaises(ValueError):
                clients.credentials(target)

    def test_credentials_and_effort(self):
        target = config.Target(kind="opencode", model="demo/exact", name="demo")
        config.write_json(
            clients.opencode_path(),
            {
                "model": "demo/exact",
                "providers": {
                    "demo": {
                        "package": clients.COMPATIBLE,
                        "settings": {"baseURL": "https://example.test/v1", "apiKey": "{env:DEMO}"},
                        "models": {"exact": {}},
                    }
                },
            },
        )
        self.assertEqual(clients.suggestion("opencode"), "demo/exact")
        with self.assertRaisesRegex(ValueError, "Missing API"):
            clients.credentials(target)
        os.environ["DEMO"] = "mock"
        endpoint, token, _ = clients.credentials(target)
        self.assertEqual((endpoint.hostname, token), ("example.test", "mock"))
        with self.assertRaisesRegex(ValueError, "OpenCode 2"):
            clients.credentials(target.model_copy(update={"model": "demo/other"}))
        settings = clients.isolated_settings(
            "exact", False, base="http://127.0.0.1:8123/v1", relay_key="local-relay"
        )
        self.assertNotIn("mock", json.dumps(settings))
        self.assertNotIn("edit", [v["action"] for v in settings["permissions"]])
        self.assertNotIn("mcp", settings)
        self.assertEqual(settings["model"], "route/exact")
        for model in ("missingprefix", "zai/demo", "zai-coding-plan/demo"):
            with self.assertRaises(ValueError):
                config.Target(kind="opencode", name="other", model=model)
        with self.assertRaises(ValueError):
            config.Target(
                kind="zai", name="other", model="company/demo", effort="default", deep="default"
            )

    def test_zai_selects_only_the_explicit_plan(self):
        target = config.Target(
            kind="zai", model="zai/demo", name="demo", effort="default", deep="default"
        )
        config.write_json(
            self.home / ".local/share/opencode/auth.json",
            {"zai-coding-plan": {"type": "api", "key": "mock"}},
        )
        with self.assertRaisesRegex(ValueError, "Missing API"):
            clients.credentials(target)
        target.model = "zai-coding-plan/demo"
        endpoint, token, _ = clients.credentials(target)
        self.assertEqual(endpoint.path, "/api/coding/paas/v4")
        self.assertEqual(token, "mock")

    def test_opencode_2_uses_one_active_account(self):
        data = self.home / ".local/share/opencode"
        data.mkdir(parents=True)
        (data / "opencode.db").touch()
        config.write_json(data / "auth.json", {"zai": {"type": "api", "key": "obsolete"}})
        target = config.Target(kind="zai", model="zai/example", name="demo")
        self.assertEqual((target.effort, target.deep), ("default", "default"))
        self.enterContext(patch.object(clients.discovery, "which", return_value="/tools/opencode"))
        with patch.object(clients.subprocess, "run") as read:
            account = {
                "integrationID": "zai",
                "active": True,
                "value": {"type": "key", "key": "mock"},
            }
            read.return_value.stdout = json.dumps(
                [{**account, "active": False}, {**account, "integrationID": "zai-coding-plan"}]
            )
            with self.assertRaisesRegex(ValueError, "Missing API"):
                clients.credentials(target)
            read.return_value.stdout = json.dumps([account])
            self.assertEqual(clients.credentials(target)[1], "mock")
            self.assertEqual(
                read.call_args.args[0], ["/tools/opencode", "auth", "export", "zai", "--standalone"]
            )
            self.assertEqual(read.call_args.kwargs["cwd"], "/")
            read.reset_mock()
            os.environ["ZAI_API_KEY"] = "direct"
            self.assertEqual(clients.credentials(target)[1], "direct")
            read.assert_not_called()

    def test_disposable_hermes_sessions_disable_background_title_requests(self):
        for responses in (False, True):
            with self.subTest(responses=responses):
                profile = clients.hermes_settings(
                    "demo", "high", "http://127.0.0.1:31789/v1", responses=responses
                )
                self.assertIs(profile["auxiliary"]["title_generation"]["enabled"], False)

    def test_managed_hermes_mounts_only_approved_profile_skills_read_only(self):
        target = config.Target(kind="hermes", name="Example", model="model-a", profile="example")
        folder = self.home / ".hermes/profiles/example/skills"
        folder.mkdir(parents=True)
        for enabled in (False, True):
            with (
                self.subTest(enabled=enabled), ExitStack() as stack,
                tempfile.TemporaryDirectory() as tmp,
                patch.object(linux_sandbox, "binary", return_value="/tools/mock"),
                patch.object(linux_sandbox.relay, "serve", return_value=nullcontext()),
            ):
                emit = Mock(managed=True, profile_skills=enabled)
                mounts, _ = linux_sandbox.hermes(Path(tmp), stack, target, "high", None, emit)
                settings = yaml.safe_load((Path(tmp) / "profile/config.yaml").read_text())
                self.assertEqual("skills" in settings["platform_toolsets"]["acp"], enabled)
                self.assertFalse(any(settings["memory"].values()))
                self.assertNotIn(str(folder.parent), mounts)
                self.assertEqual(str(folder) in mounts, enabled)
                if enabled:
                    self.assertEqual(mounts[mounts.index(str(folder)) - 1], "--ro-bind")

    def test_worker_settings_follow_backend_paths_and_endpoint(self):
        base = "http://127.0.0.1:31789/v1"
        profile = clients.hermes_settings("demo", "high", base)
        self.assertEqual(profile["providers"]["route"]["base_url"], base)
        self.assertFalse(profile["memory"]["memory_enabled"])
        settings = clients.isolated_settings("demo", True, base=base, relay_key="temporary")
        provider = settings["providers"]["route"]["settings"]
        self.assertEqual(provider, {"baseURL": base, "apiKey": "temporary"})
        auth_dir = '/User Data/"login"'
        project = "/Source Files"
        args = clients.codex_args(
            config.Target(kind="codex", name="Test", model="test"), "high", True,
            auth_dir=auth_dir, project=project,
        )
        policy = next(arg for arg in args if arg.startswith("permissions.worker.filesystem="))
        fs = tomllib.loads(policy)["permissions"]["worker"]["filesystem"]
        self.assertEqual(fs, {":root": "read", auth_dir: "deny", project: "write"})

    @unittest.skipUnless(sys.platform == "linux", "Linux relay launcher")
    def test_relay_passes_arguments_literally(self):
        tools = {"bash": shutil.which("bash"), "socat": shutil.which("true"), "test": sys.executable}
        values = ["-m", "route/model", "two words", "$HOME"]
        with patch.object(linux_sandbox, "binary", side_effect=tools.__getitem__):
            cmd = linux_sandbox.relayed_command(
                "test", ["-c", "import json,sys; print(json.dumps(sys.argv[1:]))", *values]
            )
        self.assertEqual(json.loads(subprocess.check_output(cmd, timeout=5)), values)

    def test_sandbox_does_not_inherit_config(self):
        for path in (
            ".opencode/plugins/override.js",
            "opencode.jsonc",
            ".codex/config.toml",
            ".agents/mcp.json",
            ".zcode/config.json",
            "zcode.json",
        ):
            self.assertFalse(workspace.safe(path))
        target = config.Target(kind="codex", name="Test", model="test", deep="xhigh")
        with patch.object(linux_sandbox, "binary", return_value="/bin/codex"):
            mount, command = linux_sandbox.codex(target, "xhigh", False, 7)
            self.assertEqual(mount[-3:], ["--ro-bind-data", "7", "/home/worker/.codex/auth.json"])
            self.assertIn("--ignore-user-config", command)
            self.assertIn('model_reasoning_effort="xhigh"', command)
            self.assertIn('"/project"="read"', " ".join(command))
            self.assertIn('"/home/worker/.codex"="deny"', " ".join(command))
            self.assertNotIn(str(clients.codex_home()), mount)


class JSONCTest(unittest.TestCase):
    def test_preserve_escaped_and_commented_input(self):
        before = (
            '{\r\n  // { },\r\n  "url":"https://example.test/\\"/,}", /* } */ "mcp":{"x":{},},\r\n}'
        )
        text = jsonc.insert(before, ("mcp", "servers", "ar"), {"command": "run"})
        self.assertEqual(jsonc.loads(text)["mcp"], {"x": {}, "servers": {"ar": {"command": "run"}}})
        self.assertIn('/,}", /* } */', text)
        self.assertIn(',"x":{},},\r\n}', text)
        self.assertNotIn("\n", text.replace("\r\n", ""))
        with self.assertRaises(ValueError):
            jsonc.insert(text, ("mcp", "servers", "ar"), {})

    def test_refuse_ambiguous_documents(self):
        for raw in ("[]", '{"x":1,"x":2}', "{,}", '{"x":[,]}', '{"x":1,,}', '{"a":NaN}', "/*"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                jsonc.loads(raw)
