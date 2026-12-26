"""Offline regression tests for the macOS worker adapters."""

import asyncio
import hashlib
import http.client
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import yaml

from agent_routes import acp, config, jobs, mac_sandbox, permissions, relay


class WorkflowSandbox(unittest.IsolatedAsyncioTestCase):
    """Inspect macOS sandbox arguments on either CI platform. No real CLI or Keychain."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory
        self.home = Path(self.enterContext(temp())).resolve()
        self.job = self.home / "job"
        (self.job / "workspace").mkdir(parents=True)
        self.enterContext(patch.object(config, "HOME", self.home))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(tempfile, "TemporaryDirectory", side_effect=lambda **kw: temp(dir=self.home)))

    async def test_status_uses_signed_binary_in_an_empty_directory_and_rechecks_at_launch(self):
        @asynccontextmanager
        async def capture(args, env, cwd, **kwargs):
            self.assertTrue(kwargs["login_status"])
            self.assertEqual(args[-3:], ["/example/agy", "login", "--status"])
            policy = args[args.index("-p") + 1]
            self.assertIn("com.apple.SecurityServer", policy)
            self.assertNotIn("network-inbound", policy)
            self.assertEqual(list(cwd.iterdir()), [])
            self.assertNotIn(str(self.job), str(args))
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertNotIn("acp", args)
            proc = Mock(wait=AsyncMock(return_value=0))
            proc.stdout = asyncio.StreamReader()
            proc.stdout.feed_data(b"Signed in as user@example.invalid.\n")
            proc.stdout.feed_eof()
            yield proc

        target = config.Target(name="Worker", kind="agy", model="model-a", google_login=True)
        with (
            patch.dict(os.environ, GEMINI_API_KEY="fixture"),
            patch.object(mac_sandbox.discovery, "binary", return_value="/example/agy"),
            patch.object(mac_sandbox, "google_paths", return_value=(self.home / "scope", self.home / "login")),
            patch.object(mac_sandbox, "guarded", capture),
            patch.object(mac_sandbox, "verify_antigravity") as signed,
        ):
            pin = await mac_sandbox.verify_account()
            self.assertEqual(pin, permissions.digest(["agy-login-v1", "user@example.invalid"]))
            signed.assert_called_once_with("/example/agy")
            with self.assertRaisesRegex(permissions.PlanError, "account changed"):
                async with mac_sandbox.launch(
                    self.job, target, "high", False, Mock(managed=True), credentials="a" * 64
                ):
                    self.fail("unexpected launch")
            self.assertEqual(signed.call_count, 2)
            signed.side_effect = ValueError("signature rejected")
            with self.assertRaisesRegex(ValueError, "signature rejected"):
                await mac_sandbox.verify_account()

    async def test_only_the_selected_hermes_profile_skills_are_readable(self):
        skills = self.home / ".hermes/profiles/example/skills"
        skills.mkdir(parents=True)
        target = config.Target(kind="hermes", name="Example", profile="example", model="model-a")

        @asynccontextmanager
        async def capture(args, env, cwd):
            profile = Path(env["HOME"]) / ".hermes/profiles/work"
            settings = yaml.safe_load((profile / "config.yaml").read_text())
            self.assertFalse(any(settings["memory"].values()))
            policy = args[args.index("-p") + 1]
            for arg in args[:args.index("-p")]:
                name, value = arg.removeprefix("-D").split("=", 1)
                if value == str(skills.parent):
                    self.assertNotIn(f'(subpath (param "{name}"))', policy)
            yield ("skills" in settings["platform_toolsets"]["acp"], (profile / "skills").is_symlink(),
                   any(str(skills) in a for a in args))

        with (
            patch.object(mac_sandbox.discovery, "binary", return_value="/example/hermes"),
            patch.object(mac_sandbox, "guarded", capture),
            patch.object(relay, "local", return_value=nullcontext(1234)),
            patch.dict(os.environ, {}, clear=True),
        ):
            for enabled in (True, False):
                emit = Mock(managed=True, profile_skills=enabled)
                async with mac_sandbox.launch(self.job, target, "high", False, emit) as flags:
                    self.assertEqual(flags, (enabled, enabled, enabled))


class MacWorkers(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macOS process guard")
    def test_unresponsive_acp_client_releases_the_guard_and_pipe(self):
        async def exercise():
            # A local fixture ignores stdin EOF and holds stdout after cancellation.
            async with mac_sandbox.guarded(
                ["-p", "(version 1)(allow default)", "/bin/sh", "-c", "echo ready; exec /bin/sleep 15"],
                {}, self.home,
            ) as proc:
                self.assertEqual(await proc.stdout.readline(), b"ready\n")
                agent = acp.Agent(proc, None)
                agent.sid = "fixture"
                await agent.close()
            self.assertIsNotNone(proc.returncode)
            self.assertEqual(await proc.stdout.read(), b"")

        asyncio.run(asyncio.wait_for(exercise(), timeout=5))

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(config, "HOME", self.home))
        self.target = config.Target(
            name="Hermes", kind="hermes", model="selected", codex_login=True
        )

    def test_codex_worker_grant_and_levels(self):
        settings = config.defaults()
        settings.targets["glm"] = self.target
        project = str(self.home)
        settings.projects[project] = False
        args = (settings, project, "work-glm", "review", [jobs.Task(goal="check")])
        with patch.object(sys, "platform", "darwin"):
            with self.assertRaisesRegex(ValueError, "Codex is disabled"):
                jobs.plan(*args)
            settings.access[project] = ["codex"]
            self.assertEqual(jobs.plan(*args)[0]["level"], "xhigh")
        with (
            patch.object(sys, "platform", "linux"),
            self.assertRaisesRegex(ValueError, "macOS"),
        ):
            jobs.plan(*args)
        with self.assertRaises(ValueError):
            config.Target(**{**self.target.model_dump(), "deep": "max"})
        with self.assertRaises(ValueError):
            config.Target(**{**self.target.model_dump(), "kind": "agy"})

    def test_snapshot_approvals_and_domain(self):
        for edit in (True, False):
            definition, _, _ = mac_sandbox.file_tools(self.home / 'work "test"', edit)
            tools = tomllib.loads(definition)["mcp_servers"]["snapshot"]
            expected = ["list_files", "read_file"] + (["write_file"] if edit else [])
            self.assertEqual(tools["enabled_tools"], expected)
            self.assertEqual(
                tools["tools"], {k: {"approval_mode": "approve"} for k in expected}
            )
        for codex in (True, False):
            policy = mac_sandbox.profile(
                self.home, self.home, "/bin/true", False, codex_preferences=codex
            )[-1]
            self.assertEqual("com.openai.codex" in policy, codex)
            self.assertEqual("apple.cfprefs.daemonv1" in policy, codex)
            self.assertNotIn("notification_center", policy)
            self.assertNotIn("user-preference-write", policy)

    def test_brew_uses_native_binary(self):
        version = self.home / "Caskroom/antigravity-cli/1.5"
        wrapper = version / ".homebrew-command-wrappers/agy"
        wrapper.parent.mkdir(parents=True)
        client = version / "antigravity"
        client.touch(mode=0o700)
        self.assertEqual(mac_sandbox.antigravity_binary(str(wrapper)), str(client))
        client.unlink()
        client.symlink_to("/bin/bash")
        with self.assertRaises(ValueError):
            mac_sandbox.antigravity_binary(str(wrapper))
        self.assertEqual(mac_sandbox.antigravity_binary("/custom/agy"), "/custom/agy")

    def test_google_is_explicit_and_requires_signed_client(self):
        target = config.defaults().targets["neon"]
        self.assertFalse(target.google_login)
        with self.assertRaises(ValueError):
            config.Target(**{**self.target.model_dump(), "google_login": True})
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, "Google-signed"):
                mac_sandbox.verify_antigravity("/example/agy")
            self.assertIn("-R=" + mac_sandbox.GOOGLE_CLI, run.call_args.args[0])

    def test_managed_hermes_runtime_only(self):
        root = self.home / ".hermes/hermes-agent"
        root.mkdir(parents=True)
        (root / "hermes").touch()
        key = hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
        state = root.parent / "installs" / key
        venv = state / "environments/current/venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").touch()
        python = root.parent / "tools/python-3.14/bin/python3"
        python.parent.mkdir(parents=True)
        python.touch()
        (venv / "bin/python").symlink_to(python)
        config.write_json(
            state / "facts.json", {"packages": {"venv": {"environment": str(venv)}}}
        )
        exe = str(self.home / ".local/bin/hermes")
        env = {}
        worker = self.home / "temporary"
        command, args, reads, helpers = mac_sandbox.hermes_command(exe, worker, env)
        self.assertEqual(Path(command), venv / "bin/python")
        self.assertIn("-I", args)
        self.assertEqual(helpers, [python])
        self.assertTrue(Path(env["HERMES_HOME"]).is_relative_to(worker))
        self.assertFalse(
            any((root.parent / "auth.json").is_relative_to(p) for p in reads)
        )
        config.write_json(
            state / "facts.json",
            {"packages": {"venv": {"environment": str(self.home)}}},
        )
        with self.assertRaises(ValueError):
            mac_sandbox.hermes_command(exe, worker, env)

    def test_embedded_acp_checks_model_and_workspace_mode(self):
        async def connect(model, modes):
            agent = acp.Agent(None, lambda *a, **k: None)
            agent.call = AsyncMock(
                side_effect=[
                    {"protocolVersion": 1},
                    {
                        "sessionId": "a",
                        "models": {"currentModelId": model},
                        "modes": {"availableModes": modes},
                    },
                    {},
                ]
            )
            await agent.connect(self.target, "high", True)
            agent.call.assert_awaited_with(
                "session/set_mode", sessionId="a", modeId="accept_edits"
            )

        with patch.object(sys, "platform", "darwin"):
            modes = [{"id": "accept_edits"}]
            asyncio.run(connect("openai-codex:selected", modes))
            with self.assertRaisesRegex(acp.ProtocolError, "model"):
                asyncio.run(connect("openai-codex:other", modes))
            with self.assertRaisesRegex(acp.ProtocolError, "edits"):
                asyncio.run(connect("openai-codex:selected", [{"id": "dont_ask"}]))

    def test_codex_relay_constrains_path_model_key_tools_and_effort(self):
        path = self.home / "login"
        config.write_json(
            path,
            {
                "tokens": {
                    "access_token": "secret",
                    "account_id": "account",
                    "refresh_token": "unused",
                }
            },
        )
        login = relay.codex_login(path)
        self.assertNotIn("secret", repr(login))
        with (
            patch.object(http.client, "HTTPSConnection") as https,
            patch.object(relay.ssl, "create_default_context"),
        ):
            conn = https.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            response.read1.side_effect = [b"ok", b""]
            with relay.local(login, "selected", "high", "local") as port:

                def post(
                    path="/v1/responses", key="local", model="selected", tools=None
                ):
                    client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    client.request(
                        "POST",
                        path,
                        json.dumps(
                            {
                                "model": model,
                                "store": True,
                                "tools": tools or [],
                                "reasoning": {"effort": "low"},
                            }
                        ),
                        {"Authorization": "Bearer " + key},
                    )
                    result = client.getresponse()
                    result.read()
                    client.close()
                    return result.status

                self.assertEqual(post(key="wrong"), 403)
                self.assertEqual(post(path="/v1/chat/completions"), 403)
                self.assertEqual(post(model="other"), 403)
                self.assertEqual(post(tools=[{"type": "web_search"}]), 403)
                https.assert_not_called()
                self.assertEqual(post(tools=[{"type": "function"}]), 200)
                self.assertEqual(https.call_args.args[0], "chatgpt.com")
                method, endpoint, body, headers = conn.request.call_args.args
                self.assertEqual(
                    (method, endpoint), ("POST", "/backend-api/codex/responses")
                )
                self.assertEqual(headers["Authorization"], "Bearer secret")
                self.assertEqual(json.loads(body)["reasoning"]["effort"], "high")
                self.assertFalse(json.loads(body)["store"])
                self.assertNotIn("unused", str(headers))

    def test_codex_login_refuses_symlinks_and_failed_runs(self):
        path = self.home / "login"
        path.symlink_to(self.home / "missing")
        with self.assertRaises(ValueError):
            relay.codex_login(path)
        with (
            self.assertRaisesRegex(ValueError, "No successful response"),
            relay.local(relay.CodexLogin("secret", "acct"), "one", "low", "key"),
        ):
            pass

    def test_hermes_responses_api_uses_isolated_key_and_fixed_destination(self):
        with patch.object(http.client, "HTTPSConnection") as https:
            login = relay.OpenAIResponses("private", object(), ("127.0.0.1", 8080))
            conn = https.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            response.read1.side_effect = [b"ok", b""]
            with relay.local(login, "demo", "high", "local") as port:
                body = json.dumps({"model": "demo", "store": True, "reasoning": {"effort": "low"}})
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                client.request("POST", "/v1/responses", body, {"Authorization": "Bearer local"})
                self.assertEqual(client.getresponse().read(), b"ok")
                client.close()
            self.assertEqual(https.call_args.args, login.proxy)
            conn.set_tunnel.assert_called_once_with("api.openai.com", 443)
            method, endpoint, data, headers = conn.request.call_args.args
            self.assertEqual((method, endpoint), ("POST", "/v1/responses"))
            self.assertEqual(headers["Authorization"], "Bearer private")
            self.assertNotIn("ChatGPT-Account-ID", headers)
            self.assertFalse(json.loads(data)["store"])
            self.assertEqual(json.loads(data)["reasoning"]["effort"], "high")

    def test_api_denial_is_not_a_retryable_gateway_error(self):
        with patch.object(http.client, "HTTPSConnection") as https:
            https.return_value.getresponse.return_value.status = 403
            login = relay.OpenAIResponses("private", object())
            with self.assertRaisesRegex(ValueError, "OpenAI API"), relay.local(login, "demo", "high", "key") as port:
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                client.request("POST", "/v1/responses", '{"model":"demo"}', {"Authorization": "Bearer key"})
                self.assertEqual(client.getresponse().status, 403)
                client.close()
